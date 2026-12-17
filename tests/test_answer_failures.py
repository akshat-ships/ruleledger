"""Honest AI-unavailable states (M51): why an answer wasn't prepared is recorded and told, never shown as
"the rules don't cover this", and a per-minute limit waits instead of failing."""

from datetime import UTC, datetime
import os
import unittest

from ruleledger.ai.governance import BudgetDenied, ProviderFailure, QuotaReached, RateLimited

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture


class Failing:
    def __init__(self, exc, model_id):
        self.exc, self.model_id = exc, model_id

    def embed(self, text):
        raise self.exc

    def complete(self, system, document):
        raise self.exc


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class AnswerFailureTests(ChangeFixture, unittest.TestCase):
    def ask(self, key='k'):
        from ruleledger.persistence.answer_jobs import submit
        now = datetime.now(UTC)
        return submit(self.db, **self.scope, identity=self.who['ravi'], request_key=key, question='What is the Northwind tolerance?',
                      valid_at=now, known_at=now, context={})

    def run_with(self, exc):
        from ruleledger.persistence.answer_jobs import process_one
        self.db.execute('UPDATE answer_jobs SET available_at=clock_timestamp() WHERE status=%s', ('queued',))
        return process_one(self.db, 'a', embedding=Failing(exc, 'embed'), reranker=Failing(exc, 'rerank'),
                           generator=Failing(exc, 'gen'), verifier=Failing(exc, 'verify'))

    def result(self, job):
        from ruleledger.persistence.answer_jobs import get_result
        return get_result(self.db, **self.scope, identity=self.who['ravi'], job_id=job)

    def status(self):
        from ruleledger.persistence.answer_jobs import service_status
        return service_status(self.db, **self.scope, identity=self.who['ravi'])

    def row(self, job):
        return self.db.execute('SELECT status,failure,attempts,available_at>clock_timestamp()+interval \'50 seconds\' FROM answer_jobs WHERE id=%s',
                               (job,)).fetchone()

    def test_a_provider_outage_is_retried_then_told_and_never_shown_as_not_covered(self):
        job = self.ask()
        self.assertEqual(self.status(), {'state': 'ok'})
        self.run_with(ProviderFailure('Inference failed'))
        self.assertEqual(self.result(job), {'status': 'queued', 'retrying': 'ai_unavailable', 'attempts': 1})
        self.assertEqual(self.status()['state'], 'unavailable')
        self.run_with(ProviderFailure('Inference failed'))
        self.run_with(ProviderFailure('Inference failed'))
        self.assertEqual(self.result(job), {'status': 'failed', 'reason': 'ai_unavailable'})
        self.assertIsNone(self.db.execute('SELECT not_covered FROM answer_jobs WHERE id=%s', (job,)).fetchone()[0])  # no "ask an expert" card

    def test_the_per_minute_limit_waits_a_minute(self):
        job = self.ask()
        self.run_with(RateLimited('AI calls per minute limit reached'))
        self.assertEqual(self.row(job), ('queued', 'ai_busy', 1, True))
        self.assertEqual(self.status()['state'], 'unavailable')

    def test_the_monthly_limit_and_ai_off_stop_at_once_and_say_which(self):
        for exc, reason, state in ((QuotaReached('Monthly AI limit reached'), 'ai_limit', 'limit'), (BudgetDenied('Bedrock disabled'), 'ai_off', 'off')):
            with self.subTest(reason=reason):
                job = self.ask(key=reason)
                self.run_with(exc)
                self.assertEqual(self.result(job), {'status': 'failed', 'reason': reason})
                self.assertEqual(self.status()['state'], state)
                self.db.execute("UPDATE answer_jobs SET created_at=created_at-interval '1 hour' WHERE id=%s", (job,))  # out of the window

    def test_a_later_answer_clears_the_warning_and_a_stalled_queue_is_reported(self):
        job = self.ask()
        self.run_with(ProviderFailure('Inference failed'))
        self.db.execute("UPDATE answer_jobs SET status='answered',result='{}',manifest='{}',failure=NULL,created_at=clock_timestamp() WHERE id=%s", (job,))
        self.assertEqual(self.status(), {'state': 'ok'})
        waiting = self.ask(key='later')
        self.db.execute("UPDATE answer_jobs SET available_at=clock_timestamp()-interval '5 minutes' WHERE id=%s", (waiting,))
        self.assertEqual(self.status()['state'], 'delayed')

    def test_strangers_get_nothing(self):
        from ruleledger.persistence.answer_jobs import service_status
        from ruleledger.persistence.authorization import IdentityReference
        self.assertIsNone(service_status(self.db, **self.scope, identity=IdentityReference('https://id.example', 'stranger')))


if __name__ == '__main__':
    unittest.main()
