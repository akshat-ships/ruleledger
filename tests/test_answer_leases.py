"""Answer job leases (M9b crash drill): short, renewed while the job progresses, never revived once lost."""

from datetime import UTC, datetime
import os
import unittest

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class AnswerLeaseTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        from ruleledger.persistence.answer_jobs import submit
        super().setUp()
        now = datetime.now(UTC)
        self.job = submit(self.db, **self.scope, identity=self.who['ravi'], request_key='k', question='What is the tolerance?',
                          valid_at=now, known_at=now, context={})

    def seconds_left(self):
        return self.db.execute('SELECT extract(epoch FROM lease_until-clock_timestamp()) FROM answer_jobs WHERE id=%s', (self.job,)).fetchone()[0]

    def test_lease_is_short_and_renewed_by_each_check(self):
        from ruleledger.persistence.answer_jobs import _live, claim
        lease = claim(self.db, 'a')
        self.assertTrue(80 < self.seconds_left() <= 90)
        self.db.execute("UPDATE answer_jobs SET lease_until=clock_timestamp()+interval '5 seconds' WHERE id=%s", (self.job,))
        self.assertIsNotNone(_live(self.db, lease))
        self.assertTrue(80 < self.seconds_left() <= 90)

    def test_a_lost_lease_is_not_revived_and_another_worker_takes_the_job(self):
        from ruleledger.persistence.answer_jobs import _live, claim
        first = claim(self.db, 'a')
        self.db.execute("UPDATE answer_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s", (self.job,))
        self.assertIsNone(_live(self.db, first))  # the crashed worker's token cannot extend an expired lease
        second = claim(self.db, 'a')
        self.assertEqual(second.job_id, self.job)
        self.assertIsNone(_live(self.db, first))
        self.assertIsNotNone(_live(self.db, second))
        self.assertEqual(self.db.execute('SELECT attempts FROM answer_jobs WHERE id=%s', (self.job,)).fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
