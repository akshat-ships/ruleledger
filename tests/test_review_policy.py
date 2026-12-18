"""Risk-based review policy: decision matrix and enforcement in assignment and decisions."""

import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.domain.review_policy import decide


class PolicyMatrixTests(unittest.TestCase):
    def verdict(self, **kw):
        base = dict(catalogued=True, risk='normal', owners_registered=True, submitter_is_owner=True,
                    reviewer_is_topic_owner=False, reviewer_is_workspace_owner=False, topic='Price tolerance')
        return decide(**{**base, **kw})

    def test_matrix(self):
        self.assertEqual((self.verdict().requires, self.verdict().allowed), ('any_reviewer', True))
        self.assertEqual(self.verdict(owners_registered=False).requires, 'any_reviewer')  # unchanged before setup
        self.assertEqual(self.verdict(catalogued=False).requires, 'any_reviewer')
        high_unowned = self.verdict(risk='high', owners_registered=False)
        self.assertEqual((high_unowned.requires, high_unowned.allowed), ('workspace_owner', False))
        self.assertTrue(self.verdict(risk='high', owners_registered=False, reviewer_is_workspace_owner=True).allowed)
        high = self.verdict(risk='high')
        self.assertEqual((high.requires, high.allowed, high.reasons), ('topic_owner', False, ('Price tolerance is high risk',)))
        self.assertTrue(self.verdict(risk='high', reviewer_is_topic_owner=True).allowed)
        outsider = self.verdict(submitter_is_owner=False)
        self.assertEqual((outsider.requires, outsider.allowed), ('topic_owner', False))
        self.assertIn('not a registered owner', outsider.reasons[0])
        with self.assertRaises(ValueError):
            self.verdict(risk='extreme')


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class PolicyDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.catalog import register_catalog_claim
        self.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','Accounts payable')")
        people = (('owner', 'owner'), ('head', 'owner'), ('priya', 'reviewer'), ('ravi', 'reviewer'), ('clerk', 'employee'))
        for principal, role in people:
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        self.db.execute("INSERT INTO source_resources VALUES ('a','sop','synthetic:sop')")
        self.db.execute("INSERT INTO source_revisions VALUES ('a','sop','r1',repeat('a',64),now())")
        self.db.execute("INSERT INTO workspace_sources VALUES ('a','ap','sop')")
        for principal, _ in people:
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a','sop','r1',%s,now()+interval '1 day',NULL)", (principal,))
        self.who = {p: IdentityReference('https://id.example', p) for p, _ in people}
        self.scope = dict(organization_id='a', workspace_id='ap')
        claim = dict(**self.scope, owner_id='owner')
        self.bank = register_catalog_claim(self.db, topic='Vendor bank details', label='change verification', applicability={}, **claim)
        self.price = register_catalog_claim(self.db, topic='Price tolerance', label='percent of line', applicability={}, **claim)
        self.price_cap = register_catalog_claim(self.db, topic='Price tolerance', label='cap', applicability={}, **claim)
        self.price_nw = register_catalog_claim(self.db, topic='Price tolerance', label='percent of line',
                                               applicability={'client': 'Northwind'}, **claim)

    def candidate(self, claim, submitter='owner'):
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','ap',%s,%s,'A synthetic rule statement','2026-04-01',%s,now())""", (cid, claim, submitter))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,'sop','r1','line:1')", (cid,))
        return cid

    def assign(self, cid, reviewer, by='owner'):
        from ruleledger.persistence.human_review import assign_candidate
        assign_candidate(self.db, **self.scope, identity=self.who[by], candidate_id=cid, reviewer_id=reviewer, rationale='route')

    def approve(self, cid, reviewer):
        from ruleledger.persistence.human_review import decide_candidate, preview_candidate
        preview = preview_candidate(self.db, **self.scope, identity=self.who[reviewer], candidate_id=cid)
        return decide_candidate(self.db, **self.scope, identity=self.who[reviewer], candidate_id=cid,
                                decision_digest=preview['decision_digest'], approve=True, rationale='checked')

    def grant(self, topic, principal, applicability='*'):
        from ruleledger.persistence.review_policy import grant_topic_owner
        grant_topic_owner(self.db, **self.scope, identity=self.who['owner'], topic=topic, applicability=applicability, principal_id=principal)

    def test_ap_bank_topics_default_to_high_risk_and_go_to_their_owner(self):
        from ruleledger.persistence.capabilities import enable_capability
        from ruleledger.persistence.publication import PublicationRejected
        enable_capability(self.db, **self.scope, identity=self.who['owner'], capability='ap')
        cid = self.candidate(self.bank)
        with self.assertRaisesRegex(PublicationRejected, 'workspace owner: Vendor bank details is high risk'):
            self.assign(cid, 'ravi')
        self.grant('Vendor bank details', 'priya')
        with self.assertRaisesRegex(PublicationRejected, 'topic owner'):
            self.assign(cid, 'ravi')
        self.assign(cid, 'priya')
        self.assertIsNotNone(self.approve(cid, 'priya'))

    def test_owner_submission_needs_any_reviewer_outsider_submission_needs_owner(self):
        from ruleledger.persistence.publication import PublicationRejected
        self.grant('Price tolerance', 'priya', {})
        self.grant('Price tolerance', 'owner')  # the submitter in these tests
        mine = self.candidate(self.price)
        self.assign(mine, 'ravi')  # registered owner submitted a normal-risk change
        self.assertIsNotNone(self.approve(mine, 'ravi'))
        outsider = self.candidate(self.price_cap, submitter='clerk')  # same topic, another rule
        with self.assertRaisesRegex(PublicationRejected, 'not a registered owner'):
            self.assign(outsider, 'ravi')
        self.assign(outsider, 'priya')
        self.assertIsNotNone(self.approve(outsider, 'priya'))

    def test_scope_specific_ownership_and_explicit_risk(self):
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.review_policy import set_topic_risk
        self.grant('Price tolerance', 'priya', {'client': 'Northwind'})
        self.grant('Price tolerance', 'owner', {'client': 'Northwind'})
        set_topic_risk(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', risk='high', rationale='Client money')
        nw = self.candidate(self.price_nw)
        with self.assertRaises(PublicationRejected):
            self.assign(nw, 'ravi')
        self.assign(nw, 'priya')
        general = self.candidate(self.price)  # Northwind owners do not own the general rule
        with self.assertRaisesRegex(PublicationRejected, 'workspace owner'):
            self.assign(general, 'priya')
        self.assign(general, 'head')

    def test_revoked_ownership_blocks_approval_but_not_rejection(self):
        from ruleledger.persistence.human_review import decide_candidate, preview_candidate
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.review_policy import revoke_topic_owner, set_topic_risk
        set_topic_risk(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', risk='high', rationale='Client money')
        self.grant('Price tolerance', 'priya')
        cid = self.candidate(self.price)
        self.assign(cid, 'priya')
        before = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid)
        self.assertEqual((before['policy']['requires'], before['policy']['allowed']), ('topic_owner', True))
        revoke_topic_owner(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', applicability='*', principal_id='priya')
        with self.assertRaisesRegex(PublicationRejected, 'changed'):  # the policy is part of what was reviewed
            decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid,
                             decision_digest=before['decision_digest'], approve=True, rationale='x')
        after = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid)
        with self.assertRaisesRegex(PublicationRejected, 'does not allow'):
            decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid,
                             decision_digest=after['decision_digest'], approve=True, rationale='x')
        decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid,
                         decision_digest=after['decision_digest'], approve=False, rationale='No longer my area')

    def test_only_owners_administer_policy(self):
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.review_policy import PolicyUnavailable, grant_topic_owner, set_topic_risk
        with self.assertRaises(PublicationRejected):
            set_topic_risk(self.db, **self.scope, identity=self.who['priya'], topic='Price tolerance', risk='high', rationale='x')
        with self.assertRaises(PolicyUnavailable):  # employees cannot be topic owners
            grant_topic_owner(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', applicability='*',
                              principal_id='clerk')
        for bad in (dict(topic='No such topic', applicability='*'), dict(topic='Price tolerance', applicability={'client': 5})):
            with self.subTest(bad=bad), self.assertRaises(PolicyUnavailable):
                grant_topic_owner(self.db, **self.scope, identity=self.who['owner'], principal_id='priya', **bad)
        with self.assertRaises(PolicyUnavailable):
            set_topic_risk(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', risk='extreme', rationale='x')

    def test_owners_read_settings_back_with_masked_contacts(self):
        from ruleledger.persistence.capabilities import enable_capability
        from ruleledger.persistence.delivery import set_contact
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.review_operations import set_review_targets
        from ruleledger.persistence.review_policy import revoke_topic_owner, set_topic_risk
        from ruleledger.persistence.workspace_setup import workspace_setup
        enable_capability(self.db, **self.scope, identity=self.who['owner'], capability='ap')
        set_topic_risk(self.db, **self.scope, identity=self.who['owner'], topic='Price tolerance', risk='high', rationale='Client money')
        self.grant('Price tolerance', 'priya', {'client': 'Northwind'})
        self.grant('Vendor bank details', 'ravi')
        revoke_topic_owner(self.db, **self.scope, identity=self.who['owner'], topic='Vendor bank details', applicability='*', principal_id='ravi')
        set_review_targets(self.db, **self.scope, identity=self.who['owner'], high_risk_days=1, normal_days=4)
        set_contact(self.db, **self.scope, identity=self.who['owner'], principal_id='priya', channel='email', address='priya.s@example.com')
        view = workspace_setup(self.db, **self.scope, identity=self.who['owner'])
        topics = {t['label']: t for t in view['topics']}
        self.assertEqual((topics['Price tolerance']['risk'], topics['Price tolerance']['risk_basis'], topics['Price tolerance']['rationale']),
                         ('high', 'set by an owner', 'Client money'))
        self.assertEqual(topics['Price tolerance']['owners'], [{'principal_id': 'priya', 'applicability': {'client': 'Northwind'}, 'principal_name': None}])  # not in the directory
        self.assertEqual((topics['Vendor bank details']['risk'], topics['Vendor bank details']['owners']), ('high', []))  # default; revoked owner gone
        self.assertIn('default for', topics['Vendor bank details']['risk_basis'])
        self.assertEqual(view['review_targets'], {'high_risk_days': 1, 'normal_days': 4})
        members = {m['principal_id']: m for m in view['members']}
        self.assertEqual(members['priya']['contacts'], [{'channel': 'email', 'address': 'p***@example.com'}])
        self.assertNotIn('priya.s', str(view))
        self.assertEqual(members['clerk']['role'], 'employee')
        for outsider in ('priya', 'clerk'):
            with self.subTest(outsider=outsider), self.assertRaises(PublicationRejected):
                workspace_setup(self.db, **self.scope, identity=self.who[outsider])


if __name__ == '__main__':
    unittest.main()
