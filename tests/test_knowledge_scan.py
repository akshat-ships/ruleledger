"""Background scan for outdated and disagreeing published rules (synthetic AP data)."""

import json
import os
from pathlib import Path
import unittest
from unittest import mock
from uuid import uuid4

from ruleledger.persistence.authorization import IdentityReference

PCT = {'type': 'percentage', 'unit': '%'}


class ScanWorkerTests(unittest.TestCase):
    def test_scan_lane_is_throttled(self):
        from contextlib import contextmanager
        from ruleledger import worker as w

        class Conn:
            autocommit = True
            info = type('I', (), {'transaction_status': type('S', (), {'name': 'IDLE'})()})()

        @contextmanager
        def factory():
            yield Conn()
        now = [0.0]
        runner = w.Worker(w.WorkerConfig('a', factory), lane='governance', clock=lambda: now[0])
        with mock.patch.object(w.knowledge_scan, 'scan_organization') as scan:
            runner.pass_once()
            runner.pass_once()
            self.assertEqual(scan.call_count, 1)
            now[0] += w.SCAN_INTERVAL_SECONDS
            runner.pass_once()
            self.assertEqual(scan.call_count, 2)
        self.assertIn('scan', w.LANES['all'])


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class KnowledgeScanTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.catalog import register_catalog_claim, set_source_authority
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
        for principal, role in (('owner', 'owner'), ('reviewer', 'reviewer')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        for source in ('sop31', 'sop40', 'faq'):
            self.db.execute("INSERT INTO source_resources VALUES ('a',%s,%s)", (source, f'upload:{source}.docx'))
            self.db.execute("INSERT INTO source_revisions VALUES ('a',%s,'r1',repeat('a',64),now())", (source,))
            self.db.execute("INSERT INTO workspace_sources VALUES ('a','ap',%s)", (source,))
            for principal in ('owner', 'reviewer'):
                self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'r1',%s,now()+interval '1 day',NULL)", (source, principal))
            set_source_authority(self.db, organization_id='a', workspace_id='ap', owner_id='owner', source_id=source,
                                 revision_id='r1', rank=2, rationale='hierarchy')
        claim = dict(organization_id='a', workspace_id='ap', owner_id='owner', applicability={})
        self.price = register_catalog_claim(self.db, topic='Price tolerance', label='percent of line', **claim)
        self.price_faq = register_catalog_claim(self.db, topic='Invoices', label='allowed price excess', **claim)
        self.scope = dict(organization_id='a', workspace_id='ap')
        self.owner = IdentityReference('https://id.example', 'owner')
        self.reviewer = IdentityReference('https://id.example', 'reviewer')

    def publish(self, source, claim, number, replaces=None):
        from ruleledger.persistence.publication import publish_candidate, review_candidate
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,
            submitted_at,replaces_version_id,typed_value) VALUES ('a','ap',%s,%s,%s,'2026-04-01','owner',now(),%s,%s)""",
            (cid, claim, f'Price excess is allowed up to {number}% of line value', replaces, json.dumps({**PCT, 'number': number})))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,%s,'r1','section 5.2')", (cid, source))
        digest = review_candidate(self.db, **self.scope, candidate_id=cid, reviewer_id='reviewer')[2]
        publish_candidate(self.db, **self.scope, candidate_id=cid, reviewer_id='reviewer', reviewed_digest=digest)
        return self.db.execute("""SELECT v.id FROM claim_versions v JOIN publications p ON p.id=v.publication_id
            WHERE p.candidate_id=%s AND v.retracted_at IS NULL""", (cid,)).fetchone()[0]

    def scan(self):
        from ruleledger.persistence.knowledge_scan import scan_organization
        return scan_organization(self.db, organization_id='a')['ap']

    def embed(self, version_id, direction):
        vector = [0.0] * 1024
        vector[direction] = 1.0
        self.db.execute("""INSERT INTO claim_embeddings (organization_id,workspace_id,version_id,model_id,statement_digest,embedding)
            VALUES ('a','ap',%s,'titan',repeat('b',64),%s::vector)""", (version_id, json.dumps(vector)))

    def test_rule_left_on_a_superseded_source_is_flagged_until_reconfirmed(self):
        from ruleledger.persistence.catalog import set_source_authority
        from ruleledger.persistence.knowledge_scan import list_findings
        old = self.publish('sop31', self.price, 2)
        self.assertEqual(self.scan(), {'findings': 0, 'new': 0, 'cleared': 0})
        set_source_authority(self.db, **self.scope, owner_id='owner', source_id='sop31', revision_id='r1', rank=2,
                             rationale='v4.0 accepted', status='superseded')
        self.assertEqual(self.scan(), {'findings': 1, 'new': 1, 'cleared': 0})
        self.assertEqual(self.scan()['new'], 0)  # idempotent
        found = list_findings(self.db, **self.scope, identity=self.reviewer)
        self.assertEqual([(f['kind'], f['version_id']) for f in found], [('outdated_source', old)])
        self.assertIn('upload:sop31.docx', found[0]['reason'])
        self.publish('sop40', self.price, 1, replaces=old)  # re-confirmed from the current SOP
        self.assertEqual(self.scan(), {'findings': 0, 'new': 0, 'cleared': 1})
        self.assertEqual(len(list_findings(self.db, **self.scope, identity=self.owner, status='cleared')), 1)

    def test_near_duplicate_rules_with_different_values(self):
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.knowledge_scan import list_findings
        sop = self.publish('sop40', self.price, 1)
        faq = self.publish('faq', self.price_faq, 2)
        self.embed(sop, 0)
        self.embed(faq, 0)  # same meaning, different label
        self.assertEqual(self.scan()['findings'], 1)
        f = list_findings(self.db, **self.scope, identity=self.owner)[0]
        self.assertEqual((f['kind'], {f['version_id'], f['other_version_id']}), ('value_disagreement', {sop, faq}))
        # A scoped exception, a far-away rule and an agreeing rule add no finding with the SOP;
        # the agreeing training note does disagree with the FAQ (1% vs 2%), so that pair is flagged.
        scoped = register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Price tolerance', label='percent of line',
                                        applicability={'client': 'Northwind'})
        memo = self.publish('faq', scoped, 5)
        self.embed(memo, 0)
        agreeing = register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Training', label='price excess', applicability={})
        training = self.publish('faq', agreeing, 1)
        self.embed(training, 0)
        distant = register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Payments', label='late fee', applicability={})
        self.embed(self.publish('faq', distant, 3), 7)
        self.scan()
        pairs = {frozenset((x['version_id'], x['other_version_id'])) for x in list_findings(self.db, **self.scope, identity=self.owner)}
        self.assertEqual(pairs, {frozenset({sop, faq}), frozenset({faq, training})})

    def test_access_and_owner_decisions(self):
        from ruleledger.persistence.catalog import set_source_authority
        from ruleledger.persistence.knowledge_scan import FindingUnavailable, decide_finding, list_findings
        from ruleledger.persistence.publication import PublicationRejected
        self.publish('sop31', self.price, 2)
        set_source_authority(self.db, **self.scope, owner_id='owner', source_id='sop31', revision_id='r1', rank=2,
                             rationale='old', status='superseded')
        self.scan()
        finding = list_findings(self.db, **self.scope, identity=self.owner)[0]
        with self.assertRaises(PublicationRejected):
            decide_finding(self.db, **self.scope, identity=self.reviewer, finding_id=finding['id'], dismiss=True, rationale='x')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='owner'")
        self.assertEqual(list_findings(self.db, **self.scope, identity=self.owner), [])
        with self.assertRaises(FindingUnavailable):
            decide_finding(self.db, **self.scope, identity=self.owner, finding_id=finding['id'], dismiss=True, rationale='x')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=NULL")
        decide_finding(self.db, **self.scope, identity=self.owner, finding_id=finding['id'], dismiss=False,
                       rationale='Retirement candidate raised for the old tolerance')
        self.assertEqual(list_findings(self.db, **self.scope, identity=self.owner), [])
        self.scan()  # a decided finding is not reopened by later scans
        self.assertEqual(list_findings(self.db, **self.scope, identity=self.owner, status='resolved')[0]['rationale'],
                         'Retirement candidate raised for the old tolerance')


    def test_retiring_an_outdated_rule_from_the_finding(self):
        from datetime import datetime, timedelta, timezone
        from ruleledger.persistence.catalog import set_source_authority
        from ruleledger.persistence.changes import change_feed
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        from ruleledger.persistence.knowledge_read import read_claim
        from ruleledger.persistence.knowledge_scan import FindingUnavailable, list_findings, propose_retirement
        from ruleledger.persistence.publication import PublicationRejected
        old = self.publish('sop31', self.price, 2)
        set_source_authority(self.db, **self.scope, owner_id='owner', source_id='sop31', revision_id='r1', rank=2,
                             rationale='v4.0 accepted; this rule was dropped', status='superseded')
        self.scan()
        (finding,) = list_findings(self.db, **self.scope, identity=self.owner)
        self.assertEqual((finding['statement'], finding['current'], finding['other_statement'], finding['label']),
                         ('Price excess is allowed up to 2% of line value', True, None, 'percent of line'))
        end = datetime.now(timezone.utc) - timedelta(minutes=1)  # ends now: answers for today stop, history stays
        with self.assertRaises(PublicationRejected):
            propose_retirement(self.db, **self.scope, identity=self.reviewer, finding_id=finding['id'], version_id=old,
                               retire_at=end, rationale='Dropped in v4.0')  # owners only
        with self.assertRaisesRegex(FindingUnavailable, 'while the rule is in force'):
            propose_retirement(self.db, **self.scope, identity=self.owner, finding_id=finding['id'], version_id=old,
                               retire_at=datetime(2026, 1, 1, tzinfo=timezone.utc), rationale='Dropped in v4.0')
        with self.assertRaises(FindingUnavailable):
            propose_retirement(self.db, **self.scope, identity=self.owner, finding_id=finding['id'], version_id='another-rule',
                               retire_at=end, rationale='Dropped in v4.0')
        candidate = propose_retirement(self.db, **self.scope, identity=self.owner, finding_id=finding['id'], version_id=old,
                                       retire_at=end, rationale='Dropped in v4.0')['candidate_id']
        self.assertEqual(list_findings(self.db, **self.scope, identity=self.owner), [])  # handled: resolved with the candidate named
        (resolved,) = list_findings(self.db, **self.scope, identity=self.owner, status='resolved')
        self.assertIn(candidate, resolved['rationale'])
        # Nothing changes until the retirement passes review.
        when = dict(valid_at=datetime.now(timezone.utc), known_at=datetime.now(timezone.utc), context={})
        self.assertIsNotNone(read_claim(self.db, **self.scope, identity=self.owner, claim_id=self.price, **when))
        assign_candidate(self.db, **self.scope, identity=self.owner, candidate_id=candidate, reviewer_id='reviewer', rationale='route')
        preview = preview_candidate(self.db, **self.scope, identity=self.reviewer, candidate_id=candidate)
        self.assertEqual(preview['recommendation']['action'], 'retire')
        decide_candidate(self.db, **self.scope, identity=self.reviewer, candidate_id=candidate,
                         decision_digest=preview['decision_digest'], approve=True, rationale='Confirmed dropped in v4.0')
        now = dict(valid_at=datetime.now(timezone.utc), known_at=datetime.now(timezone.utc), context={})
        self.assertIsNone(read_claim(self.db, **self.scope, identity=self.owner, claim_id=self.price, **now))  # no longer answered today
        earlier = dict(valid_at=datetime(2026, 5, 1, tzinfo=timezone.utc), known_at=datetime.now(timezone.utc), context={})
        self.assertEqual(read_claim(self.db, **self.scope, identity=self.owner, claim_id=self.price, **earlier)['statement'],
                         'Price excess is allowed up to 2% of line value')  # still the answer for earlier dates
        change = change_feed(self.db, **self.scope, identity=self.owner)[0]
        self.assertEqual((change['kind'], change['previous_version_id']), ('retired', old))
        self.assertEqual(self.scan()['new'], 0)  # the ending is decided: no fresh finding for the re-recorded version
        self.assertEqual(self.db.execute("SELECT count(*) FROM claim_versions WHERE claim_id=%s", (self.price,)).fetchone()[0], 2)  # nothing deleted


    def test_an_owner_can_retire_a_rule_directly_once(self):
        from datetime import datetime, timedelta, timezone
        from ruleledger.persistence.human_review import assign_candidate
        from ruleledger.persistence.knowledge_scan import FindingUnavailable, propose_retirement
        from ruleledger.persistence.publication import PublicationRejected
        old = self.publish('sop31', self.price, 2)
        end = datetime.now(timezone.utc) + timedelta(days=30)
        with self.assertRaises(PublicationRejected):
            propose_retirement(self.db, **self.scope, identity=self.reviewer, finding_id=None, version_id=old, retire_at=end, rationale='Dropped')
        with self.assertRaises(FindingUnavailable):
            propose_retirement(self.db, **self.scope, identity=self.owner, finding_id=None, version_id='no-such-rule', retire_at=end,
                               rationale='Dropped')
        candidate = propose_retirement(self.db, **self.scope, identity=self.owner, finding_id=None, version_id=old, retire_at=end,
                                       rationale='Dropped in v4.0')['candidate_id']
        self.assertEqual(self.db.execute('SELECT kind,replaces_version_id FROM candidates WHERE id=%s', (candidate,)).fetchone(), ('retirement', old))
        assign_candidate(self.db, **self.scope, identity=self.owner, candidate_id=candidate, reviewer_id='reviewer', rationale='route')
        with self.assertRaisesRegex(FindingUnavailable, 'already waiting'):
            propose_retirement(self.db, **self.scope, identity=self.owner, finding_id=None, version_id=old, retire_at=end, rationale='Again')
        audit = self.db.execute("SELECT subject_type,subject_id FROM governance_audit WHERE action='propose_retirement'").fetchone()
        self.assertEqual(audit, ('version', old))

    def test_the_least_privilege_governance_role_can_handle_findings(self):
        from datetime import datetime, timedelta, timezone
        from psycopg import sql
        from ruleledger.api.governance_database import INSERT, TABLES, UPDATE, check_governance_role
        from ruleledger.persistence.catalog import set_source_authority
        from ruleledger.persistence.knowledge_scan import list_findings, propose_retirement
        old = self.publish('sop31', self.price, 2)
        set_source_authority(self.db, **self.scope, owner_id='owner', source_id='sop31', revision_id='r1', rank=2, rationale='v4', status='superseded')
        self.scan()
        role = sql.Identifier('ruleledger_governance_' + uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema), role))
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in TABLES), role))
            for action, grants in (('INSERT', INSERT), ('UPDATE', UPDATE)):
                for table, cols in grants.items():
                    self.db.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(action), sql.SQL(',').join(sql.Identifier(c) for c in cols),
                                                                               sql.Identifier(table), role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
            check_governance_role(self.db)
            (finding,) = list_findings(self.db, **self.scope, identity=self.owner)
            from ruleledger.api.governance import _retire_and_assign
            _retire_and_assign(self.db, **self.scope, identity=self.owner, finding_id=finding['id'], version_id=old,
                               retire_on=(datetime.now(timezone.utc) + timedelta(days=30)).date(), reviewer_id='reviewer',
                               rationale='Dropped in v4.0')
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))
        self.assertEqual(self.db.execute("SELECT kind FROM candidates WHERE replaces_version_id=%s", (old,)).fetchone(), ('retirement',))
        self.assertEqual(self.db.execute("SELECT reviewer_id,status FROM candidate_reviews").fetchone(), ('reviewer', 'pending'))


if __name__ == '__main__':
    unittest.main()
