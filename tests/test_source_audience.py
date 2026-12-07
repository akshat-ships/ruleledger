"""Who may read an uploaded document (M21): owner-chosen audience, kept in step with membership by the worker."""

import os
from pathlib import Path
import unittest
from unittest import mock
from uuid import uuid4

from ruleledger.persistence.authorization import IdentityReference

ISSUER = 'https://id.example'


class AudienceWorkerTests(unittest.TestCase):
    def test_audience_lane_is_throttled(self):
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
        with mock.patch.object(w.source_audience, 'refresh') as refresh, mock.patch.object(w.knowledge_scan, 'scan_organization'):
            runner.pass_once()
            runner.pass_once()
            self.assertEqual(refresh.call_count, 1)
            now[0] += w.AUDIENCE_INTERVAL_SECONDS
            runner.pass_once()
            self.assertEqual(refresh.call_count, 2)


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class AudienceDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.catalog import register_catalog_claim
        self.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP')")
        for principal, role in (('owner', 'owner'), ('priya', 'reviewer'), ('ravi', 'employee'), ('meena', 'employee')):
            self.add(principal, role)
        self.source = 'manual:sop-v4'
        self.db.execute("INSERT INTO source_resources VALUES ('a',%s,%s)", (self.source, self.source))
        self.db.execute("INSERT INTO source_revisions VALUES ('a',%s,'r1',repeat('a',64),now())", (self.source,))
        self.db.execute("INSERT INTO workspace_sources VALUES ('a','ap',%s)", (self.source,))
        # As released today: the owner and the reviewer for 24 hours, nobody else.
        for principal in ('owner', 'priya'):
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'r1',%s,now()+interval '24 hours',NULL)", (self.source, principal))
        self.scope = dict(organization_id='a', workspace_id='ap')
        self.claim = register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Payments', label='MSME terms', applicability={})
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','ap',%s,%s,'MSME vendors are paid within 45 days.','2026-01-01','owner',now())""", (cid, self.claim))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,%s,'r1','section 4')", (cid, self.source))
        from ruleledger.persistence.publication import publish_candidate, review_candidate
        digest = review_candidate(self.db, **self.scope, candidate_id=cid, reviewer_id='priya')[2]
        publish_candidate(self.db, **self.scope, candidate_id=cid, reviewer_id='priya', reviewed_digest=digest)

    def add(self, principal, role):
        self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
        self.db.execute("INSERT INTO identity_bindings VALUES ('a',%s,%s,%s,true)", (ISSUER, principal, principal))

    def who(self, principal):
        return dict(**self.scope, identity=IdentityReference(ISSUER, principal))

    def answers(self, principal):
        from datetime import datetime, timezone
        from ruleledger.persistence.knowledge_read import read_claim
        now = datetime.now(timezone.utc)
        return read_claim(self.db, **self.who(principal), claim_id=self.claim, valid_at=now, known_at=now, context={}) is not None

    def refresh(self):
        from ruleledger.persistence.source_audience import refresh
        return refresh(self.db, 'a')

    def test_undecided_uploads_stay_with_owners_without_lapsing(self):
        self.db.execute("UPDATE revision_access_grants SET expires_at=now()+interval '1 hour' WHERE principal_id='owner'")
        self.refresh()
        self.assertTrue(self.db.execute("""SELECT expires_at>now()+interval '1 day' FROM revision_access_grants
            WHERE principal_id='owner'""").fetchone()[0])  # renewed, not lapsing after a day
        self.assertTrue(self.answers('owner'))
        self.assertFalse(self.answers('ravi'))  # nobody else until an owner decides
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM revision_access_grants WHERE principal_id='priya' AND revoked_at IS NULL").fetchone())

    def test_workspace_audience_follows_membership(self):
        from ruleledger.persistence.source_audience import set_audience
        set_audience(self.db, **self.who('owner'), source_id=self.source, audience='workspace', reason='AP SOP for all processors')
        self.refresh()
        self.assertTrue(self.answers('ravi') and self.answers('meena'))
        self.add('arjun', 'employee')  # joins later
        self.assertFalse(self.answers('arjun'))
        self.db.execute("UPDATE workspace_memberships SET active=false WHERE principal_id='meena'")  # leaves
        self.refresh()
        self.assertTrue(self.answers('arjun'))
        self.assertIsNotNone(self.db.execute("SELECT 1 FROM revision_access_grants WHERE principal_id='meena' AND revoked_at IS NOT NULL").fetchone())
        self.assertEqual(self.refresh(), 0)  # nothing to do until something changes
        set_audience(self.db, **self.who('owner'), source_id=self.source, audience='reviewers', reason='Draft; not for processors yet')
        self.refresh()
        self.assertFalse(self.answers('ravi'))
        self.assertTrue(self.answers('priya'))
        actions = self.db.execute("SELECT details->>'audience',details->>'previous' FROM governance_audit WHERE action='set_source_audience' ORDER BY recorded_at").fetchall()
        self.assertEqual(actions, [('workspace', None), ('reviewers', 'workspace')])

    def test_only_owners_decide_and_connected_sources_are_left_alone(self):
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.source_audience import AudienceRejected, set_audience
        with self.assertRaises(PublicationRejected):
            set_audience(self.db, **self.who('priya'), source_id=self.source, audience='workspace', reason='please')
        with self.assertRaisesRegex(AudienceRejected, 'Connected sources'):
            set_audience(self.db, **self.who('owner'), source_id='connector:abc', audience='workspace', reason='all of them')
        with self.assertRaises(AudienceRejected):
            set_audience(self.db, **self.who('owner'), source_id='manual:not-here', audience='workspace', reason='all of them')
        with self.assertRaises(AudienceRejected):
            set_audience(self.db, **self.who('owner'), source_id=self.source, audience='workspace', reason='')

    def test_the_source_list_shows_who_can_read_each_document(self):
        from ruleledger.persistence.source_audience import set_audience
        from ruleledger.persistence.source_inventory import list_revisions
        self.assertEqual(list_revisions(self.db, **self.who('owner'))['revisions'][0]['audience'], 'undecided')
        set_audience(self.db, **self.who('owner'), source_id=self.source, audience='workspace', reason='AP SOP for all processors')
        self.assertEqual(list_revisions(self.db, **self.who('owner'))['revisions'][0]['audience'], 'workspace')

    def test_sources_carry_a_name_people_recognise(self):
        from ruleledger.persistence.source_inventory import _kind, _title, list_revisions
        row = list_revisions(self.db, **self.who('owner'))['revisions'][0]
        self.assertEqual(row['kind'], 'Upload')
        from ruleledger.persistence.source_inventory import source_names
        with self.db.cursor() as cur:
            names = source_names(cur, self.who('owner')['organization_id'], self.who('owner')['workspace_id'], [row['source_id'], None])
        self.assertEqual(names, {row['source_id']: row['title']})
        self.assertEqual(_title('manual:email-x', 'Forwarding address: Northwind'), 'Email sent to Northwind')
        self.assertEqual(_title('manual:email-x-a1', 'Attachment, forwarding address: Northwind'), 'Attachment to an email sent to Northwind')
        self.assertEqual((_kind('manual:email-x', None), _kind('connector:x', 'slack-channel')), ('Email', 'Slack channel'))
        self.assertEqual((_title('connector:x', None), _kind('connector:x', 'synthetic')), ('An item from a connected source', 'Connected source'))

    def test_the_least_privilege_governance_role_can_set_an_audience(self):
        from psycopg import sql
        from ruleledger.api.governance_database import INSERT, TABLES, UPDATE, check_governance_role
        from ruleledger.persistence.source_audience import set_audience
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
            check_governance_role(self.db)
            set_audience(self.db, **self.who('owner'), source_id=self.source, audience='workspace', reason='AP SOP for all processors')
            set_audience(self.db, **self.who('owner'), source_id=self.source, audience='owners', reason='Withdrawn for rework')
            with self.assertRaises(Exception):
                with self.db.transaction():
                    self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'r1','ravi',now()+interval '1 day',NULL)", (self.source,))
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))


if __name__ == '__main__':
    unittest.main()
