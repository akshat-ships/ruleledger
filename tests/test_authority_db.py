"""Authority recommendations and conflict records against an isolated PostgreSQL schema.

Synthetic AP-style tolerance rule. Opt-in: set RULELEDGER_TEST_DATABASE_URL to a
dedicated, disposable database (never an application database).
"""

import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.persistence.authorization import IdentityReference

ISSUER = 'https://identity.example'
PCT = {'type': 'percentage', 'unit': '%'}


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class AuthorityDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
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
        for principal, role in (('owner', 'owner'), ('reviewer', 'reviewer'), ('clerk', 'employee')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute('INSERT INTO identity_bindings VALUES (%s,%s,%s,%s,true)', ('a', ISSUER, principal, principal))
        for source in ('sop4', 'sop31', 'faq', 'memo', 'chat'):
            self.db.execute("INSERT INTO source_resources VALUES ('a',%s,%s)", (source, f'synthetic:{source}'))
            self.db.execute("INSERT INTO source_revisions VALUES ('a',%s,'v1',repeat('a',64),now())", (source,))
            self.db.execute("INSERT INTO workspace_sources VALUES ('a','ap',%s)", (source,))
            for principal in ('owner', 'reviewer', 'clerk'):
                self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'v1',%s,now()+interval '1 day',NULL)", (source, principal))
        from ruleledger.persistence.catalog import register_catalog_claim, set_source_authority
        for source, rank, status in (('sop4', 2, 'current'), ('sop31', 2, 'superseded'), ('faq', 6, 'current'), ('memo', 1, 'current')):
            set_source_authority(self.db, organization_id='a', workspace_id='ap', owner_id='owner', source_id=source,
                                 revision_id='v1', rank=rank, rationale='owner-approved hierarchy', status=status)
        catalog = dict(organization_id='a', workspace_id='ap', owner_id='owner', topic='Price tolerance', label='percent of line')
        self.general = register_catalog_claim(self.db, applicability={}, **catalog)
        self.northwind = register_catalog_claim(self.db, applicability={'client': 'Northwind'}, **catalog)
        self.owner, self.reviewer, self.clerk = (IdentityReference(ISSUER, p) for p in ('owner', 'reviewer', 'clerk'))

    def _candidate(self, source, number, *, claim=None, start='2026-04-01T00:00:00Z', end=None, kind='rule',
                   replaces=None, statement=None):
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,valid_to,
            submitted_by,submitted_at,replaces_version_id,kind,typed_value) VALUES ('a','ap',%s,%s,%s,%s,%s,'owner',now(),%s,%s,%s)""",
            (cid, claim or self.general, statement or f'Price tolerance is {number}% of line value', start, end, replaces, kind,
             json.dumps({**PCT, 'number': number})))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,%s,'v1','section 4')", (cid, source))
        return cid

    def _publish(self, candidate_id):
        from ruleledger.persistence.publication import publish_candidate, review_candidate
        _, _, digest, _ = review_candidate(self.db, organization_id='a', workspace_id='ap', candidate_id=candidate_id, reviewer_id='reviewer')
        publish_candidate(self.db, organization_id='a', workspace_id='ap', candidate_id=candidate_id,
                          reviewer_id='reviewer', reviewed_digest=digest)
        return self.db.execute("""SELECT v.id FROM claim_versions v JOIN publications p ON (p.organization_id,p.workspace_id,p.id)=
            (v.organization_id,v.workspace_id,v.publication_id) WHERE p.candidate_id=%s AND v.retracted_at IS NULL""",
            (candidate_id,)).fetchone()[0]

    def _recommend(self, candidate_id):
        from ruleledger.persistence.catalog import inspect_candidate_conflicts
        return inspect_candidate_conflicts(self.db, organization_id='a', workspace_id='ap', candidate_id=candidate_id,
                                           reviewer_id='reviewer')['recommendation']

    def test_higher_authority_replaces_and_decision_closes_conflict(self):
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        base = self._publish(self._candidate('faq', 2))
        sop = self._candidate('sop4', 1, replaces=base)
        rec = self._recommend(sop)
        self.assertEqual((rec['action'], rec['replaces_version_id']), ('replace', base))
        self.assertEqual([(c['kind'], c['authoritative'], c['version_id']) for c in rec['conflicts']], [('value', 'candidate', base)])
        self.assertEqual(rec['candidate_source'], {'source_id': 'sop4', 'rank': 2, 'status': 'current'})
        scope = dict(organization_id='a', workspace_id='ap')
        assign_candidate(self.db, **scope, identity=self.owner, candidate_id=sop, reviewer_id='reviewer', rationale='route')
        preview = preview_candidate(self.db, **scope, identity=self.reviewer, candidate_id=sop)
        self.assertEqual(preview['recommendation']['action'], 'replace')
        decide_candidate(self.db, **scope, identity=self.reviewer, candidate_id=sop, decision_digest=preview['decision_digest'],
                         approve=True, rationale='SOP v4 is the approved policy')
        row = self.db.execute("SELECT status,decided_by,rationale FROM knowledge_conflicts WHERE candidate_id=%s", (sop,)).fetchone()
        self.assertEqual(row[:2], ('resolved', 'reviewer'))
        self.assertIn('approved', row[2])
        current = self.db.execute("""SELECT typed_value,kind FROM claim_versions WHERE claim_id=%s AND retracted_at IS NULL""",
                                  (self.general,)).fetchall()
        self.assertEqual(current, [({**PCT, 'number': 1}, 'rule')])

    def test_authority_beats_recency(self):
        self._publish(self._candidate('sop4', 1))
        rec = self._recommend(self._candidate('faq', 2, start='2027-01-01T00:00:00Z'))
        self.assertEqual(rec['action'], 'reject')
        self.assertIn('takes precedence', rec['reason'])
        self.assertEqual(rec['conflicts'][0]['authoritative'], 'version')

    def test_same_value_corroborates_and_unranked_goes_to_owner(self):
        self._publish(self._candidate('sop4', 1))
        self.assertEqual(self._recommend(self._candidate('faq', 1))['action'], 'corroborate')
        from ruleledger.persistence.catalog import register_catalog_claim
        register = register_catalog_claim(self.db, organization_id='a', workspace_id='ap', owner_id='owner',
                                          topic='Payment run', label='weekday', applicability={})
        other = self._candidate('chat', 3, claim=register)
        rec = self._recommend(other)
        self.assertEqual(rec['action'], 'owner_decision')
        self.assertEqual(rec['candidate_source']['status'], 'unknown')

    def test_scoped_exception_does_not_touch_general_rule(self):
        general = self._publish(self._candidate('sop4', 1))
        rec = self._recommend(self._candidate('memo', 5, claim=self.northwind))
        self.assertEqual((rec['action'], rec['conflicts']), ('publish', []))
        self.assertEqual(rec['assessments'], [{'version_id': general, 'status': 'current',
                                               'reason': 'highest-authority current source'}])

    def test_practice_never_replaces_a_rule(self):
        self._publish(self._candidate('sop4', 1))
        rec = self._recommend(self._candidate('faq', 2, kind='practice'))
        self.assertEqual(rec['action'], 'practice_tip')
        self.assertEqual([c['kind'] for c in rec['conflicts']], ['practice_vs_rule'])

    def test_flagged_conflicts_are_listed_to_authorized_owner_and_decided(self):
        from ruleledger.persistence.authority import (
            ConflictUnavailable, decide_conflict, flag_candidate_conflicts, list_conflicts,
        )
        from ruleledger.persistence.publication import PublicationRejected
        self._publish(self._candidate('sop4', 1))
        faq = self._candidate('faq', 2)
        scope = dict(organization_id='a', workspace_id='ap')
        # The submitter (owner) may not adjudicate its own candidate; the independent reviewer flags it.
        with self.assertRaises(PublicationRejected):
            flag_candidate_conflicts(self.db, **scope, identity=self.owner, candidate_id=faq)
        self.assertEqual(flag_candidate_conflicts(self.db, **scope, identity=self.reviewer, candidate_id=faq), 1)
        flag_candidate_conflicts(self.db, **scope, identity=self.reviewer, candidate_id=faq)  # idempotent
        listed = list_conflicts(self.db, **scope, identity=self.owner)
        self.assertEqual([(c['candidate_id'], c['kind']) for c in listed], [(faq, 'value')])
        with self.assertRaises(PublicationRejected):
            list_conflicts(self.db, **scope, identity=self.clerk)
        with self.assertRaises(PublicationRejected):  # reviewers may see but not decide
            decide_conflict(self.db, **scope, identity=self.reviewer, conflict_id=listed[0]['id'], dismiss=True, rationale='x')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='owner' AND source_id='faq'")
        self.assertEqual(list_conflicts(self.db, **scope, identity=self.owner), [])
        with self.assertRaises(ConflictUnavailable):
            decide_conflict(self.db, **scope, identity=self.owner, conflict_id=listed[0]['id'], dismiss=True, rationale='FAQ is outdated')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=NULL WHERE principal_id='owner' AND source_id='faq'")
        decide_conflict(self.db, **scope, identity=self.owner, conflict_id=listed[0]['id'], dismiss=True, rationale='FAQ is outdated')
        self.assertEqual(list_conflicts(self.db, **scope, identity=self.owner, status='dismissed')[0]['rationale'], 'FAQ is outdated')

    def test_typed_value_is_bound_into_review_digest_and_split_versions_keep_values(self):
        from ruleledger.persistence.publication import review_candidate
        base = self._publish(self._candidate('sop4', 1))
        narrow = self._candidate('memo', 3, replaces=base, start='2026-06-01T00:00:00Z', end='2026-07-01T00:00:00Z')
        args = dict(organization_id='a', workspace_id='ap', candidate_id=narrow, reviewer_id='reviewer')
        before = review_candidate(self.db, **args)[2]
        self.db.execute("UPDATE candidates SET typed_value=%s WHERE id=%s", (json.dumps({**PCT, 'number': 4}), narrow))
        self.assertNotEqual(before, review_candidate(self.db, **args)[2])
        self._publish(narrow)
        values = self.db.execute("""SELECT valid_from::date::text,(typed_value->>'number')::numeric FROM claim_versions
            WHERE claim_id=%s AND retracted_at IS NULL ORDER BY valid_from""", (self.general,)).fetchall()
        self.assertEqual([(d, float(n)) for d, n in values], [('2026-04-01', 1.0), ('2026-06-01', 4.0), ('2026-07-01', 1.0)])

    def test_same_rule_from_another_source_corroborates_instead_of_duplicating(self):
        from ruleledger.persistence.human_review import assign_candidate, corroborate_candidate, preview_candidate
        from ruleledger.persistence.publication import PublicationRejected
        scope = dict(organization_id='a', workspace_id='ap')
        version = self._publish(self._candidate('sop4', 1))
        faq = self._candidate('faq', 1, statement='Price excess up to 1% of line value is allowed')
        assign_candidate(self.db, **scope, identity=self.owner, candidate_id=faq, reviewer_id='reviewer', rationale='route')
        preview = preview_candidate(self.db, **scope, identity=self.reviewer, candidate_id=faq)
        self.assertEqual(preview['recommendation']['action'], 'corroborate')
        with self.assertRaises(PublicationRejected):  # only a version the reviewer saw as current
            corroborate_candidate(self.db, **scope, identity=self.reviewer, candidate_id=faq,
                                  decision_digest=preview['decision_digest'], version_id='other', rationale='x')
        with self.assertRaises(PublicationRejected):  # digest binds the decision to what was reviewed
            corroborate_candidate(self.db, **scope, identity=self.reviewer, candidate_id=faq,
                                  decision_digest='0' * 64, version_id=version, rationale='x')
        corroborate_candidate(self.db, **scope, identity=self.reviewer, candidate_id=faq,
                              decision_digest=preview['decision_digest'], version_id=version, rationale='FAQ restates SOP')
        self.assertEqual(self.db.execute("SELECT source_id FROM version_evidence WHERE version_id=%s ORDER BY 1", (version,)).fetchall(),
                         [('faq',), ('sop4',)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM claim_versions WHERE claim_id=%s", (self.general,)).fetchone(), (1,))
        self.assertEqual(self.db.execute("SELECT status,corroborated_version_id FROM candidate_reviews WHERE candidate_id=%s",
                                         (faq,)).fetchone(), ('corroborated', version))
        self.assertEqual(self.db.execute("SELECT action FROM candidate_review_events WHERE candidate_id=%s ORDER BY recorded_at",
                                         (faq,)).fetchall(), [('assigned',), ('corroborated',)])
        # Whoever put it forward hears that it backs the rule already in force, and "What you sent" says so (M58).
        self.assertEqual(self.db.execute("SELECT event,subject_type,actor_id FROM proposal_updates WHERE principal_id='owner' AND subject_id=%s",
                                         (faq,)).fetchall(), [('corroborated', 'change', 'reviewer')])
        from ruleledger.persistence.my_proposals import my_proposals
        mine = {c['candidate_id']: c for c in my_proposals(self.db, **scope, identity=self.owner)['changes']}
        self.assertEqual(mine[faq]['stage'], 'corroborated')
        self.assertIsNotNone(mine[faq]['at'])
        from ruleledger.persistence.proposal_updates import message
        with self.db.cursor() as cur:
            content = message(cur, ('a', 'ap'), 'owner', 'corroborated', 'change', faq, 'reviewer', 'Rhea Reviewer')
        self.assertTrue(content['subject'].startswith('Backs an existing rule: '))
        self.assertEqual(content['lines'][1], 'Rhea Reviewer added what you sent to that rule as evidence; the rule is unchanged.')
        self.assertNotIn('1%', json.dumps(content))  # never the rule text

    def test_corroboration_refused_when_values_differ(self):
        from ruleledger.persistence.human_review import assign_candidate, corroborate_candidate, preview_candidate
        from ruleledger.persistence.publication import PublicationRejected
        scope = dict(organization_id='a', workspace_id='ap')
        version = self._publish(self._candidate('sop4', 1))
        faq = self._candidate('faq', 2)
        assign_candidate(self.db, **scope, identity=self.owner, candidate_id=faq, reviewer_id='reviewer', rationale='route')
        preview = preview_candidate(self.db, **scope, identity=self.reviewer, candidate_id=faq)
        self.assertEqual(preview['recommendation']['action'], 'reject')
        with self.assertRaises(PublicationRejected):
            corroborate_candidate(self.db, **scope, identity=self.reviewer, candidate_id=faq,
                                  decision_digest=preview['decision_digest'], version_id=version, rationale='x')

    def test_invalid_source_status_and_typed_value_are_rejected(self):
        from ruleledger.persistence.catalog import set_source_authority
        from ruleledger.domain.values import InvalidTypedValue, validate_typed_value
        with self.assertRaises(ValueError):
            set_source_authority(self.db, organization_id='a', workspace_id='ap', owner_id='owner', source_id='faq',
                                 revision_id='v1', rank=1, rationale='x', status='retired')
        with self.assertRaises(InvalidTypedValue):
            validate_typed_value({'type': 'percentage'})


if __name__ == '__main__':
    unittest.main()
