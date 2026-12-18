"""M52: people are shown by the name the directory gives them; the principal ID stays the identity and the fallback."""

import os
import unittest

try:
    from test_changes import ChangeFixture
except ImportError:  # pragma: no cover
    from tests.test_changes import ChangeFixture


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class NameTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        for uid, principal, name in (('u1', 'priya', 'Priya Shah'), ('u2', 'ravi', 'Ravi Kumar')):
            self.db.execute('''INSERT INTO scim_users (organization_id,id,principal_id,user_name,display_name,department,source)
                VALUES ('a',%s,%s,%s,%s,'Finance','directory')''', (uid, principal, f'{principal}@contoso.example', name))

    def test_name_fields_adds_names_and_leaves_unknown_people_as_none(self):
        from ruleledger.persistence.people import name_fields
        rows = [{'author_id': 'ravi', 'requested_by': 'priya'}, {'author_id': 'meena', 'requested_by': None}]
        with self.db.cursor() as cur:
            name_fields(cur, 'a', 'ap', rows, 'author_id', 'requested_by')
        self.assertEqual(rows[0]['author_name'], 'Ravi Kumar')
        self.assertEqual(rows[0]['requested_by_name'], 'Priya Shah')
        self.assertIsNone(rows[1]['author_name'])  # not in the directory: the app shows the ID
        self.assertIsNone(rows[1]['requested_by_name'])
        self.assertEqual(rows[1]['author_id'], 'meena')  # the identity itself is untouched

    def test_a_retired_directory_record_still_names_the_person_in_history(self):
        from ruleledger.persistence.people import names
        self.db.execute("UPDATE scim_users SET deleted_at=now(),active=false WHERE principal_id='ravi'")
        with self.db.cursor() as cur:
            self.assertEqual(names(cur, 'a', 'ap', {'ravi'}), {'ravi': 'Ravi Kumar'})

    def test_change_feed_names_the_approver(self):
        from ruleledger.persistence.changes import change_feed
        self.publish('Price tolerance is 1% of line value.', 'r1', '2026-01-01')
        feed = change_feed(self.db, **self.scope, identity=self.who['ravi'])
        item = feed[0] if isinstance(feed, list) else feed['items'][0]
        self.assertEqual(item['approved_by'], 'priya')
        self.assertEqual(item['approved_by_name'], 'Priya Shah')

    def test_setup_names_members_and_topic_owners(self):
        from ruleledger.persistence.workspace_setup import workspace_setup
        self.db.execute("""INSERT INTO topic_owners (organization_id,workspace_id,topic_id,scope_key,principal_id,granted_by)
            SELECT 'a','ap',id,'*','priya','owner' FROM knowledge_topics WHERE organization_id='a' LIMIT 1""")
        setup = workspace_setup(self.db, **self.scope, identity=self.who['owner'])
        members = {m['principal_id']: m for m in setup['members']}
        self.assertEqual(members['priya']['principal_name'], 'Priya Shah')
        self.assertIsNone(members['owner']['principal_name'])
        owners = [o for t in setup['topics'] for o in t['owners']]
        self.assertEqual([(o['principal_id'], o['principal_name']) for o in owners], [('priya', 'Priya Shah')])

    def test_submissions_name_their_author(self):
        from ruleledger.persistence.capture import capture_know_how, list_submissions, questions
        answers = {q['key']: 'Ask the vendor for a credit note before paying the rest.' for q in questions()}
        capture_know_how(self.db, **self.scope, identity=self.who['ravi'], answers=answers)
        items = list_submissions(self.db, **self.scope, identity=self.who['owner'])
        self.assertEqual([(i['author_id'], i['author_name']) for i in items], [('ravi', 'Ravi Kumar')])

    def test_overdue_queue_names_the_reviewer_and_the_rule_but_not_its_text(self):
        from uuid import uuid4
        from ruleledger.persistence.human_review import assign_candidate
        from ruleledger.persistence.review_operations import review_queue
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','ap',%s,%s,'Price tolerance is 2%% of line value.','2026-02-01','owner',now())""", (cid, self.claim))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,'sop','r1','line:1')", (cid,))
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=cid, reviewer_id='priya', rationale='route')
        [item] = review_queue(self.db, **self.scope, identity=self.who['owner'])
        self.assertEqual((item['topic'], item['rule'], item['reviewer_name']), ('Price tolerance', 'percent of line value', 'Priya Shah'))
        self.assertNotIn('2%', str(item))


class TeamsExpertChoiceTests(unittest.TestCase):
    def test_experts_are_offered_by_name_and_department(self):
        from ruleledger.domain.teams_cards import not_covered_activity
        card = not_covered_activity({}, job_id='j', app_url='https://app.example',
                                    reviewers=[{'reviewer_id': 'priya', 'role': 'reviewer', 'name': 'Priya Shah', 'department': 'Finance'},
                                               {'reviewer_id': 'owner', 'role': 'owner', 'name': None, 'department': None}])
        text = str(card)
        self.assertIn("'title': 'Priya Shah · Finance', 'value': 'priya'", text)
        self.assertIn("'title': 'owner · Process owner', 'value': 'owner'", text)


if __name__ == '__main__':
    unittest.main()
