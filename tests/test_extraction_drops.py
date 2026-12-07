"""Unchecked extraction items reach the owner instead of disappearing (ADR-105)."""

import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.ingestion.blocks import Block
from ruleledger.ingestion.extraction import ExtractionRejected, extract_proposals, extract_with_report
from test_extraction import FixtureModel

DB = os.environ.get('RULELEDGER_TEST_DATABASE_URL')
ISSUER = 'https://identity.example'
TEXT = b'AP floor notes\n\nFrom 1 May the price tolerance is 2% of line value.\nVendors are paid on Fridays.\n'
GOOD = dict(kind='rule', statement='Vendors are paid on Fridays.', locator='line:4', quote='Vendors are paid on Fridays.',
            effective_date_hint=None)
PARAPHRASED = dict(kind='proposed_change', statement='Price tolerance rises to 2% of line value from 1 May.', locator='line:3',
                   quote='price tolerance becomes 2 percent', effective_date_hint=None)  # not an exact quote: dropped


class DropReportTests(unittest.TestCase):
    blocks = (Block(0, 'paragraph', 'line:1', 'Deadline is November 30.'),)
    row = dict(kind='rule', statement='Deadline is November 30.', locator='line:1', quote='Deadline is November 30.', effective_date_hint=None)

    def test_drops_carry_reason_passage_and_reading_but_never_invented_locators(self):
        report = extract_with_report(FixtureModel([
            self.row, {**self.row, 'quote': 'Deadline is 30 Nov'}, {**self.row, 'locator': 'line:9', 'statement': '  Something\n else '},
            {**self.row, 'effective_date_hint': 'tomorrow'}, 'not an object', {**self.row, 'kind': 'order'}]), self.blocks)
        self.assertEqual(len(report.proposals), 1)
        self.assertEqual(report.rejected, 5)
        self.assertEqual([(d.reason, d.locator) for d in report.drops],
                         [('evidence', 'line:1'), ('evidence', None), ('date', 'line:1'), ('schema', None), ('evidence', 'line:1')])
        self.assertEqual(report.drops[1].statement, 'Something else')  # whitespace normalised, unknown locator dropped
        self.assertIsNone(report.drops[4].kind)  # an unknown kind is not kept

    def test_all_dropped_is_a_report_not_an_error_but_the_plain_helper_still_refuses(self):
        report = extract_with_report(FixtureModel([{**self.row, 'quote': 'nope'}]), self.blocks)
        self.assertEqual((report.proposals, report.rejected), ((), 1))
        with self.assertRaises(ExtractionRejected):
            extract_proposals(FixtureModel([{**self.row, 'quote': 'nope'}]), self.blocks)


@unittest.skipUnless(DB, 'RULELEDGER_TEST_DATABASE_URL not set')
class DropDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.ingestion.intake import process_one, register_revision
        self.db = psycopg.connect(DB, autocommit=True)
        self.addCleanup(self.db.close)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A'),('b','B')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP'),('b','ap','AP')")
        self.db.execute("INSERT INTO principals VALUES ('a','owner',true),('a','owner2',true),('a','clerk',true),('b','owner',true)")
        self.db.execute("""INSERT INTO workspace_memberships VALUES ('a','ap','owner','owner',true),('a','ap','owner2','owner',true),
            ('a','ap','clerk','employee',true),('b','ap','owner','owner',true)""")
        self.db.execute(f"""INSERT INTO identity_bindings VALUES ('a','{ISSUER}','owner','owner',true),('a','{ISSUER}','owner2','owner2',true),
            ('a','{ISSUER}','clerk','clerk',true),('b','{ISSUER}','owner','owner',true)""")
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id='manual:notes', origin_uri='manual:notes',
                          revision_id='r1', media_type='text/plain', payload=TEXT)
        self.db.execute("UPDATE ingestion_jobs SET available_at=clock_timestamp()")
        self.assertTrue(process_one(self.db, 'a'))
        self.db.execute("""INSERT INTO revision_access_grants VALUES ('a','manual:notes','r1','owner',now()+interval '1 day',NULL),
            ('a','manual:notes','r1','clerk',now()+interval '1 day',NULL)""")

    def who(self, subject, org='a'):
        from ruleledger.persistence.authorization import IdentityReference
        return dict(organization_id=org, workspace_id='ap', identity=IdentityReference(ISSUER, subject))

    def extract(self, rows, model_id='synthetic-fixture-v1'):
        from ruleledger.ingestion.proposals import extract_revision
        return extract_revision(self.db, organization_id='a', workspace_id='ap', source_id='manual:notes', revision_id='r1',
                                actor_id='owner', model=FixtureModel(rows, model_id=model_id))

    def test_a_paraphrased_change_reaches_the_owner_and_becomes_a_proposal(self):
        from ruleledger.persistence.extraction_drops import decide_drop, list_drops
        from ruleledger.persistence.extraction_jobs import pending_proposals
        self.extract([GOOD, PARAPHRASED])
        listed = list_drops(self.db, **self.who('owner'))
        [drop] = listed['drops']
        self.assertEqual((drop['locator'], drop['reason'], drop['kind']), ('line:3', 'evidence', 'proposed_change'))
        self.assertEqual(drop['passage'], 'From 1 May the price tolerance is 2% of line value.')
        self.assertEqual(drop['statement'], PARAPHRASED['statement'])
        self.assertEqual(listed['measures'] | {'days': 0}, {'days': 0, 'items_proposed': 1, 'items_dropped': 1, 'surfaced': 1,
                                                           'judged_real': 0, 'judged_not_a_change': 0})
        proposal = decide_drop(self.db, **self.who('owner'), drop_id=drop['drop_id'], decision='real_change',
                               statement='Price tolerance is 2% of line value from 1 May.')
        staged = {p['proposal_id']: p for p in pending_proposals(self.db, **self.who('owner'))}
        self.assertEqual(staged[proposal]['quote'], drop['passage'])  # the evidence is the passage itself
        self.assertEqual(staged[proposal]['statement'], 'Price tolerance is 2% of line value from 1 May.')
        self.assertEqual(list_drops(self.db, **self.who('owner'))['drops'], [])
        self.assertEqual(list_drops(self.db, **self.who('owner'))['measures']['judged_real'], 1)
        audit = self.db.execute("SELECT action,actor_id FROM governance_audit WHERE subject_type='extraction_drop'").fetchall()
        self.assertEqual(audit, [('extraction_drop_real_change', 'owner')])

    def test_not_a_change_is_one_step_and_decided_items_stay_decided(self):
        from ruleledger.persistence.extraction_drops import decide_drop, list_drops
        from ruleledger.persistence.publication import PublicationRejected
        self.extract([PARAPHRASED])  # every item dropped: the run is kept instead of failing
        self.assertEqual(self.db.execute("SELECT rejected_items FROM extraction_runs").fetchone(), (1,))
        [drop] = list_drops(self.db, **self.who('owner'))['drops']
        self.assertIsNone(decide_drop(self.db, **self.who('owner'), drop_id=drop['drop_id'], decision='not_a_change'))
        with self.assertRaises(PublicationRejected):
            decide_drop(self.db, **self.who('owner'), drop_id=drop['drop_id'], decision='real_change')
        self.assertEqual(self.db.execute("SELECT count(*) FROM extraction_proposals").fetchone(), (0,))

    def test_rerun_does_not_repeat_an_open_drop(self):
        from ruleledger.persistence.extraction_drops import list_drops
        self.extract([PARAPHRASED])
        self.extract([PARAPHRASED], model_id='synthetic-fixture-v2')
        self.assertEqual(len(list_drops(self.db, **self.who('owner'))['drops']), 1)

    def test_only_owners_who_can_read_the_document_see_or_decide(self):
        from ruleledger.persistence.extraction_drops import decide_drop, list_drops
        from ruleledger.persistence.publication import PublicationRejected
        self.extract([PARAPHRASED])
        [drop] = list_drops(self.db, **self.who('owner'))['drops']
        with self.assertRaises(PublicationRejected):
            list_drops(self.db, **self.who('clerk'))  # not an owner
        self.assertEqual(list_drops(self.db, **self.who('owner2'))['drops'], [])  # owner without a grant on the document
        for who in ('owner2', 'clerk'):
            with self.assertRaises(PublicationRejected):
                decide_drop(self.db, **self.who(who), drop_id=drop['drop_id'], decision='not_a_change')
        self.db.execute("SELECT set_config('ruleledger.organization_id','b',false)")
        self.assertEqual(list_drops(self.db, **self.who('owner', 'b'))['drops'], [])  # another organization

    def test_a_real_change_without_a_passage_is_recorded_but_not_proposed(self):
        from ruleledger.persistence.extraction_drops import decide_drop, list_drops
        self.extract([{**PARAPHRASED, 'locator': 'line:99'}])
        [drop] = list_drops(self.db, **self.who('owner'))['drops']
        self.assertIsNone(drop['locator'])
        self.assertIsNone(decide_drop(self.db, **self.who('owner'), drop_id=drop['drop_id'], decision='real_change'))
        self.assertEqual(self.db.execute("SELECT decision,proposal_id FROM extraction_drops").fetchone(), ('real_change', None))

    def test_the_least_privilege_governance_role_can_list_and_decide(self):
        from psycopg import sql
        from ruleledger.api.governance_database import INSERT, TABLES, UPDATE, check_governance_role
        from ruleledger.persistence.extraction_drops import decide_drop, list_drops
        self.extract([PARAPHRASED])
        role = sql.Identifier('ruleledger_governance_' + uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema), role))
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in TABLES), role))
            for action, grants in (('INSERT', INSERT), ('UPDATE', UPDATE)):
                for table, cols in grants.items():
                    self.db.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(action), sql.SQL(',').join(sql.Identifier(c) for c in cols),
                                                                               sql.Identifier(table), role))
            self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            check_governance_role(self.db)
            [drop] = list_drops(self.db, **self.who('owner'))['drops']
            self.assertIsNotNone(decide_drop(self.db, **self.who('owner'), drop_id=drop['drop_id'], decision='real_change'))
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))


if __name__ == '__main__':
    unittest.main()
