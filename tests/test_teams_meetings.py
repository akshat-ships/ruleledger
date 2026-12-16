"""Meetings the Teams app was added to (M45, ADR-118): one meeting's transcript, with that meeting's consent, as a
submission the process owner decides. Fake Teams and Graph; no Microsoft endpoints are called."""

from datetime import datetime, timedelta, timezone
import json
import os
import unittest

from ruleledger.ingestion.microsoft_drive import GraphError
from ruleledger.ingestion.microsoft_transport import HttpResult

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

SERVICE = 'https://smba.trafficmanager.net/in/'
ORGANIZER = '0f0f0f0f-1111-2222-3333-444444444444'
GRAPH_ID = 'MSoxMjM0NTY3OC1hYmNkLWVmMDEtMjM0NS02Nzg5MGFiY2RlZjA'
VTT = (b'WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Rohan Mehta>For Northwind the price tolerance is 3% from Monday.</v>\n\n'
       b'00:00:05.000 --> 00:00:07.000\n<v Priya Nair>Agreed, I will update the SOP.</v>\n')


class Bot:
    def __init__(self, details=None):
        self.details = details or {'details': {'msGraphResourceId': GRAPH_ID, 'title': 'Northwind weekly'}, 'organizer': {'aadObjectId': ORGANIZER}}
        self.paths = []

    def get_json(self, service_url, path):
        self.paths.append(path)
        return self.details


class Tokens:
    tenant_id = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'

    def token(self):
        return 'graph-token'


def graph(listing, content=VTT):
    calls = []

    def request(method, url, *, headers, body=None, max_bytes):
        calls.append(url)
        if url.endswith('/transcripts'):
            if isinstance(listing, int):
                return HttpResult(listing)
            return HttpResult(200, json.dumps(listing).encode())
        if '/content' in url:
            return HttpResult(200, content)
        return HttpResult(404)
    return request, calls


class ReaderTests(unittest.TestCase):
    def reader(self, request, bot=None):
        from ruleledger.ingestion.teams_meetings import MeetingTranscriptReader
        return MeetingTranscriptReader(bot_client=bot or Bot(), graph_token_source=Tokens(), request=request, enabled=True)

    def test_reads_the_newest_transcript_of_that_meeting_only(self):
        request, calls = graph({'value': [{'id': 'MSMjMCMjVFIx', 'createdDateTime': '2026-12-16T10:00:00Z'},
                                          {'id': 'MSMjMCMjVFIy', 'createdDateTime': '2026-12-16T11:00:00Z'}]})
        bot = Bot()
        title, vtt = self.reader(request, bot).transcript(SERVICE, 'MCMxOTptZWV0aW5n')
        self.assertEqual((title, vtt), ('Northwind weekly', VTT))
        self.assertEqual(bot.paths, ['v1/meetings/MCMxOTptZWV0aW5n'])
        base = f'https://graph.microsoft.com/v1.0/users/{ORGANIZER}/onlineMeetings/{GRAPH_ID}/transcripts'
        self.assertEqual(calls, [base, f'{base}/MSMjMCMjVFIy/content?$format=text/vtt'])

    def test_no_transcript_yet_is_none_and_bad_details_fail(self):
        from ruleledger.ingestion.teams_meetings import MeetingUnavailable
        self.assertIsNone(self.reader(graph({'value': []})[0]).transcript(SERVICE, 'm'))
        self.assertIsNone(self.reader(graph(404)[0]).transcript(SERVICE, 'm'))
        with self.assertRaises(MeetingUnavailable):
            self.reader(graph(403)[0]).transcript(SERVICE, 'm')
        for details in ({'details': {'msGraphResourceId': GRAPH_ID}, 'organizer': {'aadObjectId': 'not-a-guid'}},
                        {'details': {'msGraphResourceId': '../../me'}, 'organizer': {'aadObjectId': ORGANIZER}}):
            with self.subTest(details=details), self.assertRaises(MeetingUnavailable):
                self.reader(graph({'value': []})[0], Bot(details)).transcript(SERVICE, 'm')

    def test_disabled_unless_switched_on(self):
        from ruleledger.ingestion.teams_meetings import MeetingTranscriptReader, MeetingUnavailable
        with self.assertRaises(MeetingUnavailable):
            MeetingTranscriptReader(bot_client=Bot(), graph_token_source=Tokens())


class FakeReader:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def transcript(self, service_url, meeting_id):
        self.calls.append(meeting_id)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class MeetingDatabaseTests(ChangeFixture, unittest.TestCase):
    def install(self, chat='19:meeting_abc@thread.v2', who='ravi'):
        from ruleledger.persistence.teams_meetings import record_install
        return record_install(self.db, **self.scope, identity=self.who[who], chat_id=chat, meeting_id='MCMxOTptZWV0aW5n', service_url=SERVICE)

    def test_a_meeting_transcript_waits_for_the_owner(self):
        from ruleledger.persistence.capture import decide_submission, list_submissions
        from ruleledger.persistence.teams_meetings import capture_due, record_end
        self.install()
        self.install()  # added twice: one meeting
        ended = datetime.now(timezone.utc)
        self.assertTrue(record_end(self.db, organization_id='a', chat_id='19:meeting_abc@thread.v2', title='Northwind weekly', now=ended))
        self.assertFalse(record_end(self.db, organization_id='a', chat_id='19:unknown@thread.v2', now=ended))
        reader = FakeReader(None, ('Northwind weekly', VTT))
        self.assertEqual(capture_due(self.db, reader, organization_id='a', now=ended)['captured'], 0)  # not due for ten minutes
        self.assertEqual(capture_due(self.db, reader, organization_id='a', now=ended + timedelta(minutes=11)), dict(captured=0, retry=1, no_transcript=0, failed=0))
        wait = self.db.execute("SELECT next_try_at FROM teams_meetings").fetchone()[0] - (ended + timedelta(minutes=11))
        self.assertEqual(wait, timedelta(minutes=10))
        self.assertEqual(capture_due(self.db, reader, organization_id='a', now=ended + timedelta(minutes=30))['captured'], 1)
        status, submission = self.db.execute('SELECT status,submission_id FROM teams_meetings').fetchone()
        self.assertEqual(status, 'captured')
        (item,) = [s for s in list_submissions(self.db, **self.scope, identity=self.who['owner']) if s['submission_id'] == submission]
        self.assertEqual((item['kind'], item['author_id'], item['title']), ('meeting_transcript', 'ravi', 'Meeting: Northwind weekly'))
        self.assertEqual(item['messages'][0], 'Transcript, 2 turns.')
        self.assertIn('Rohan Mehta: For Northwind the price tolerance is 3% from Monday.', item['messages'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0], 0)  # nothing became knowledge
        result = decide_submission(self.db, **self.scope, identity=self.who['owner'], submission_id=submission, accept=True, rationale='Has the decision')
        media = self.db.execute('SELECT media_type FROM quarantined_uploads WHERE id=%s', (result['upload_id'],)).fetchone()[0]
        self.assertEqual(media, 'text/vtt')  # taken in as a transcript, so its cues are parsed as such

    def test_no_transcript_after_six_hours_stops_and_failures_retry(self):
        from ruleledger.persistence.teams_meetings import capture_due, record_end
        self.install()
        ended = datetime.now(timezone.utc) - timedelta(hours=7)
        record_end(self.db, organization_id='a', chat_id='19:meeting_abc@thread.v2', now=ended)
        self.assertEqual(capture_due(self.db, FakeReader(RuntimeError('graph down')), organization_id='a')['failed'], 1)
        self.install(chat='19:meeting_two@thread.v2')
        recent = datetime.now(timezone.utc) - timedelta(minutes=20)
        record_end(self.db, organization_id='a', chat_id='19:meeting_two@thread.v2', now=recent)
        self.assertEqual(capture_due(self.db, FakeReader(RuntimeError('graph down')), organization_id='a')['retry'], 1)

    def test_only_linked_members_and_removal_stops_reading(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.teams_meetings import capture_due, record_end, record_install, record_removed
        with self.assertRaises(PublicationRejected):
            record_install(self.db, **self.scope, identity=IdentityReference('https://id.example', 'stranger'), chat_id='19:x@thread.v2',
                           meeting_id='m', service_url=SERVICE)
        self.install()
        self.assertTrue(record_removed(self.db, organization_id='a', chat_id='19:meeting_abc@thread.v2'))
        self.assertFalse(record_end(self.db, organization_id='a', chat_id='19:meeting_abc@thread.v2'))
        reader = FakeReader()
        self.assertEqual(capture_due(self.db, reader, organization_id='a', now=datetime.now(timezone.utc) + timedelta(days=1))['captured'], 0)
        self.assertEqual(reader.calls, [])


if __name__ == '__main__':
    unittest.main()
