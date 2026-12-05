"""Lead time per rule change (M12): pure segment arithmetic, and the owner's report from real timestamps."""

from datetime import datetime, timedelta, timezone
import os
import unittest

import test_approval_chain as base

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def at(h):
    return T0 + timedelta(hours=h)


class ClockTests(unittest.TestCase):
    def timeline(self, **overrides):
        from ruleledger.domain.lead_time import StepTiming, Timeline
        values = dict(change_id='p1', statement='x', said_at=at(0), staged_at=at(4), published_at=at(30),
                      steps=(StepTiming('Team lead', 1, at(5), at(7)), StepTiming('Client', 2, at(7), at(28))),
                      notified=tuple(at(31) for _ in range(5)), acknowledged=(at(32), at(33), at(34), at(50)))
        values.update(overrides)
        return Timeline(**values)

    def test_segments_and_where_it_waited(self):
        from ruleledger.domain.lead_time import adopted_at, lead_hours, segments, waited_longest
        t = self.timeline()
        self.assertEqual(segments(t), [('pickup', 4.0), ('step:Team lead', 2.0), ('step:Client', 21.0), ('final', 2.0), ('adoption', 20.0)])
        self.assertEqual(lead_hours(t), 30.0)
        self.assertEqual(waited_longest(t), 'step:Client')
        self.assertEqual(adopted_at(t), at(50))  # 4 of 5 is 80%

    def test_no_chain_and_not_yet_adopted(self):
        from ruleledger.domain.lead_time import adopted_at, segments
        t = self.timeline(steps=(), acknowledged=(at(32),))
        self.assertEqual(segments(t), [('pickup', 4.0), ('final', 26.0), ('adoption', None)])
        self.assertIsNone(adopted_at(t))

    def test_summary_reports_median_p90_and_share_within_a_day(self):
        from ruleledger.domain.lead_time import summary
        quick = self.timeline(published_at=at(10), steps=())
        slow = self.timeline(said_at=at(-300))
        report = summary([quick, self.timeline(), slow, self.timeline(published_at=None)])
        self.assertEqual((report['published'], report['lead_hours_median'], report['lead_hours_p90']), (3, 30.0, 330.0))
        self.assertEqual(report['within_one_day'], round(1 / 3, 4))
        self.assertEqual(report['waited_longest'], {'final': 1, 'step': 1, 'pickup': 1})


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class LeadTimeDatabaseTests(base.ApprovalChainDatabaseTests):
    test_chain_gates_publication_in_order_with_parallel_steps_and_delegation = None
    test_one_rejection_closes_the_review = None
    test_submitter_never_votes_and_chains_are_versioned = None
    test_deadlines_remind_then_escalate_never_approve = None
    test_no_chain_means_unchanged_review = None

    def publish_with_chain(self):
        from ruleledger.persistence.approval_chains import define_chain
        define_chain(self.db, **self.as_('owner'), risk='normal', name='Two steps', steps=[
            dict(position=1, name='Team lead', members=['lead']), dict(position=2, name='Manager', members=['manager'])])
        self.assign()
        self.vote('lead')
        self.vote('manager')
        self.final()
        # Move the recorded moments to a known story: said Mon 09:00, staged +6h, lead +2h, manager +40h, published +1h.
        self.db.execute('UPDATE candidates SET submitted_at=%s WHERE id=%s', (at(6), self.candidate))
        self.db.execute("UPDATE candidate_chains SET started_at=%s WHERE candidate_id=%s", (at(6), self.candidate))
        self.db.execute("UPDATE candidate_approval_votes SET recorded_at=%s WHERE principal_id='lead'", (at(8),))
        self.db.execute("UPDATE candidate_approval_votes SET recorded_at=%s WHERE principal_id='manager'", (at(48),))
        self.db.execute("UPDATE publications SET recorded_at=%s WHERE candidate_id=%s", (at(49), self.candidate))
        case = self.db.execute('SELECT id FROM change_cases WHERE candidate_id=%s', (self.candidate,)).fetchone()
        if case:
            self.db.execute('UPDATE change_cases SET first_mention_at=%s,last_mention_at=%s,opened_at=%s,staged_at=%s WHERE id=%s',
                            (at(0), at(1), at(0.1), at(6), case[0]))
        else:
            self.db.execute("""INSERT INTO change_cases (organization_id,workspace_id,id,subject,first_mention_at,last_mention_at,opened_at,status,
                candidate_id,staged_at) VALUES ('a','ap','case-x','price tolerance',%s,%s,%s,'staged',%s,%s)""", (at(0), at(1), at(0.1), self.candidate, at(6)))
        publication = self.db.execute('SELECT id FROM publications WHERE candidate_id=%s', (self.candidate,)).fetchone()[0]
        for n, person in enumerate(('lead', 'manager', 'ravi', 'owner', 'deputy')):
            self.db.execute("INSERT INTO notifications (organization_id,workspace_id,id,principal_id,kind,publication_id,created_at) VALUES ('a','ap',%s,%s,'change',%s,%s)",
                            (f'n{n}', person, publication, at(50)))
            if person != 'deputy':
                self.db.execute("INSERT INTO change_acknowledgements VALUES ('a','ap',%s,%s,%s)", (publication, person, at(50 + n)))
        return publication

    def test_the_owner_sees_lead_time_and_where_it_waited(self):
        from ruleledger.persistence.lead_time import lead_times
        publication = self.publish_with_chain()
        report = lead_times(self.db, **self.as_('owner'), days=30, now=at(100))
        change, = report['changes']
        self.assertEqual(change['change_id'], publication)
        self.assertEqual(change['lead_hours'], 49.0)
        self.assertEqual(change['waited_longest'], 'step:Manager')
        self.assertEqual([(s['name'], s['hours']) for s in change['segments']],
                         [('pickup', 6.0), ('step:Team lead', 2.0), ('step:Manager', 40.0), ('final', 1.0), ('adoption', 4.0)])  # 4 of 5 acknowledged by +53h
        self.assertEqual((change['notified'], change['acknowledged']), (5, 4))
        self.assertEqual(report['summary']['within_one_day'], 0.0)
        self.assertEqual(report['in_flight'], [])

    def test_a_change_still_waiting_shows_its_age_and_step(self):
        from ruleledger.persistence.approval_chains import define_chain
        from ruleledger.persistence.lead_time import lead_times
        define_chain(self.db, **self.as_('owner'), risk='normal', name='Two steps', steps=[
            dict(position=1, name='Team lead', members=['lead']), dict(position=2, name='Manager', members=['manager'])])
        self.assign()
        self.vote('lead')
        report = lead_times(self.db, **self.as_('owner'))
        waiting, = report['in_flight']
        self.assertEqual(waiting['waiting_on'], ['Manager'])
        self.assertEqual(report['summary']['published'], 0)

    def test_only_owners_and_sensible_periods(self):
        from ruleledger.persistence.lead_time import lead_times
        from ruleledger.persistence.publication import PublicationRejected
        with self.assertRaises(PublicationRejected):
            lead_times(self.db, **self.as_('lead'))
        with self.assertRaises(ValueError):
            lead_times(self.db, **self.as_('owner'), days=0)


if __name__ == '__main__':
    unittest.main()
