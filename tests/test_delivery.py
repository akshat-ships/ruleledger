"""Delivery of change notifications: rendering without rule text, e-mail and Teams senders, digests."""

import json
import os
import unittest
from uuid import uuid4

from ruleledger.persistence.delivery import DeliveryRejected, EmailSender, TeamsActivitySender, render

MESSAGE = {'change_id': 'pub-1', 'topic': 'Price tolerance', 'label': 'percent of line value', 'kind': 'changed', 'risk': 'high',
           'effective_from': '2026-05-01T00:00:00+00:00', 'statement': 'SECRET new wording 2%', 'previous_statement': 'SECRET old wording 1%'}


class RenderAndSenderTests(unittest.TestCase):
    def test_messages_never_carry_rule_text(self):
        content = render('recall', MESSAGE, 'https://ruleledger.example.com/app')
        self.assertNotIn('SECRET', json.dumps(content))
        self.assertEqual(content['link'], 'https://ruleledger.example.com/app/changes/pub-1')
        self.assertIn('effective 1 May 2026', content['text'])
        self.assertIn('relied on the earlier rule', content['text'])
        self.assertIn('acknowledge', content['text'])
        self.assertLessEqual(len(content['preview']), 150)
        self.assertNotIn('\n', render('change', dict(MESSAGE, topic='A\r\nBcc: x@evil.example'), 'https://r.example')['subject'])
        for bad in ('http://r.example', 'https://r.example/?x=1', 'javascript:alert(1)'):
            with self.assertRaises(DeliveryRejected):
                render('change', MESSAGE, bad)

    def test_email_sender(self):
        calls = []
        client = type('SES', (), {'send_email': lambda self, **kw: calls.append(kw)})()
        with self.assertRaises(DeliveryRejected):
            EmailSender(client=client, from_address='ruleledger@example.com')  # disabled by default
        sender = EmailSender(client=client, from_address='ruleledger@example.com', enabled=True)
        sender.send('ravi@example.com', **render('change', MESSAGE, 'https://r.example'))
        self.assertEqual(calls[0]['Destination'], {'ToAddresses': ['ravi@example.com']})
        self.assertEqual(calls[0]['Content']['Simple']['Subject']['Data'], 'Rule changed - Price tolerance: percent of line value')
        html = calls[0]['Content']['Simple']['Body']['Html']['Data']
        self.assertIn('href="https://r.example/changes/', html)
        self.assertIn('Open in Ruleledger</a>', html)
        self.assertNotIn('<script', html)
        from ruleledger.persistence.delivery import email_html
        hostile = email_html('<b>x</b>', 'Rule <script>alert(1)</script>\nOpen: https://r.example/x', 'https://r.example/x')
        self.assertNotIn('<script>', hostile)
        self.assertIn('&lt;b&gt;x&lt;/b&gt;', hostile)
        self.assertEqual(hostile.count('href='), 1)  # the one app link, nothing from the message text
        for bad in ('not-an-address', 'a@b', 'x@example.com\nBcc: y@example.com'):
            with self.assertRaises(DeliveryRejected):
                sender.send(bad, **render('change', MESSAGE, 'https://r.example'))

    def test_teams_activity_sender(self):
        from ruleledger.ingestion.microsoft_drive import GraphError
        from ruleledger.ingestion.microsoft_transport import HttpResult
        seen, status = [], [204]

        def request(method, url, *, headers, body=None, max_bytes):
            seen.append((method, url, json.loads(body)))
            return HttpResult(status[0])
        token = type('T', (), {'token': lambda self: 'app-token'})()
        user = str(uuid4())
        sender = TeamsActivitySender(token_source=token, request=request, enabled=True)
        sender.send(user, **render('change', MESSAGE, 'https://r.example'))
        method, url, body = seen[0]
        self.assertEqual((method, url), ('POST', f'https://graph.microsoft.com/v1.0/users/{user}/teamwork/sendActivityNotification'))
        self.assertEqual((body['activityType'], body['topic']['webUrl']), ('ruleChanged', 'https://r.example/changes/pub-1'))
        self.assertNotIn('SECRET', json.dumps(body))
        status[0] = 403
        with self.assertRaises(GraphError):
            sender.send(user, **render('change', MESSAGE, 'https://r.example'))
        with self.assertRaises(DeliveryRejected):
            sender.send('ravi@example.com', **render('change', MESSAGE, 'https://r.example'))
        with self.assertRaises(DeliveryRejected):
            TeamsActivitySender(token_source=token)


class Recorder:
    def __init__(self, name):
        self.name, self.sent = name, []

    def send(self, address, **content):
        self.sent.append((address, content))


try:
    from test_changes import ChangeFixture
except ImportError:  # run as tests.test_delivery
    from tests.test_changes import ChangeFixture


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class DeliveryDatabaseTests(ChangeFixture, unittest.TestCase):
    APP = 'https://ruleledger.example.com'

    def test_channels_preferences_and_digest(self):
        from ruleledger.persistence.changes import fan_out, subscribe
        from ruleledger.persistence.delivery import deliver_notifications, send_digests, set_contact, set_preference
        from ruleledger.persistence.publication import PublicationRejected
        owner = dict(**self.scope, identity=self.who['owner'])
        set_contact(self.db, **owner, principal_id='ravi', channel='email', address='ravi@example.com')
        set_contact(self.db, **owner, principal_id='priya', channel='teams', address=str(uuid4()))
        set_contact(self.db, **owner, principal_id='meena', channel='email', address='meena@example.com')
        with self.assertRaises(DeliveryRejected):
            set_contact(self.db, **owner, principal_id='ravi', channel='email', address='not an address')
        with self.assertRaises(Exception):
            set_contact(self.db, **self.scope, identity=self.who['ravi'], principal_id='ravi', channel='email', address='x@example.com')
        self.assertEqual(self.db.execute("SELECT count(*) FROM governance_audit WHERE action='set_contact'").fetchone()[0], 3)
        set_preference(self.db, **self.scope, identity=self.who['priya'], mode='immediate', channel='teams')
        set_preference(self.db, **self.scope, identity=self.who['meena'], mode='daily_digest')
        set_preference(self.db, **self.scope, identity=self.who['owner'], mode='in_app')
        from ruleledger.persistence.delivery import my_settings
        for person in ('ravi', 'priya', 'meena', 'owner'):
            subscribe(self.db, **self.scope, identity=self.who[person])
        self.publish('Price tolerance is 1% of line value.', 'r1', '2026-01-01')
        first_version = self.db.execute('SELECT id FROM claim_versions').fetchone()[0]
        self.publish('Price tolerance is 2% of line value.', 'r2', '2026-05-01', replaces=first_version)
        self.assertEqual(my_settings(self.db, **self.scope, identity=self.who['priya']),
                         dict(mode='immediate', channel='teams', following=['*'], contacts=['teams']))
        subscribe(self.db, **self.scope, identity=self.who['ravi'], topic='Price tolerance')
        self.assertEqual(my_settings(self.db, **self.scope, identity=self.who['ravi'])['following'], ['*', 'Price tolerance'])
        fan_out(self.db, 'a')
        email, teams = Recorder('email'), Recorder('teams')
        senders = {'email': email, 'teams': teams}
        result = deliver_notifications(self.db, 'a', senders=senders, app_url=self.APP)
        self.assertEqual(result, {'sent': 6, 'suppressed': 0})  # ravi, priya, owner x 2 changes; meena waits for her digest
        self.assertEqual({a for a, _ in email.sent}, {'ravi@example.com'})
        self.assertEqual(len(teams.sent), 2)
        self.assertEqual(dict(self.db.execute("SELECT principal_id,min(channel) FROM notifications WHERE status='sent' GROUP BY principal_id").fetchall()),
                         {'ravi': 'email', 'priya': 'teams', 'owner': 'in-app'})
        everything = json.dumps(email.sent + teams.sent)
        self.assertNotIn('2% of line value', everything)
        self.assertNotIn('1% of line value', everything)
        # Digest: one message for both changes, once per day; a revoked change is dropped from it.
        self.assertEqual(send_digests(self.db, 'a', senders=senders, app_url=self.APP), 1)
        digest = [c for a, c in email.sent if a == 'meena@example.com']
        self.assertEqual((len(digest), digest[0]['subject']), (1, 'Ruleledger: 2 rule change(s) for you'))
        self.assertEqual(send_digests(self.db, 'a', senders=senders, app_url=self.APP), 0)
        self.assertEqual(set(self.db.execute("SELECT channel FROM notifications WHERE principal_id='meena'").fetchall()), {('email-digest',)})

    def test_digest_rechecks_permission(self):
        from ruleledger.persistence.changes import fan_out, subscribe
        from ruleledger.persistence.delivery import send_digests, set_contact, set_preference
        set_contact(self.db, **self.scope, identity=self.who['owner'], principal_id='meena', channel='email', address='meena@example.com')
        set_preference(self.db, **self.scope, identity=self.who['meena'], mode='daily_digest')
        subscribe(self.db, **self.scope, identity=self.who['meena'])
        self.publish('Price tolerance is 1% of line value.', 'r1', '2026-01-01')
        fan_out(self.db, 'a')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='meena'")
        email = Recorder('email')
        send_digests(self.db, 'a', senders={'email': email}, app_url=self.APP)
        self.assertEqual(email.sent, [])
        self.assertEqual(self.db.execute("SELECT status FROM notifications WHERE principal_id='meena'").fetchone()[0], 'suppressed')


if __name__ == '__main__':
    unittest.main()
