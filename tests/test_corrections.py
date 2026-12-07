"""Owner corrections become a private evaluation set; sealed sets label every run (ADR-106)."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'evaluation'))

from ruleledger_eval.sealing import SealError, record_run, seal  # noqa: E402

from test_extraction import FixtureModel  # noqa: E402

DB = os.environ.get('RULELEDGER_TEST_DATABASE_URL')
TEXT = (b'AP floor notes\n\nFrom 1 May the price tolerance for Northwind is 2% of line value.\n'
        b'Vendor ABCDE1234F is paid on Fridays.\nCN for northwind to be signed off by controller only\nlunch at 1?\n')
STAGED = dict(kind='proposed_change', statement='Northwind price tolerance is 2%.', locator='line:3',
              quote='From 1 May the price tolerance for Northwind is 2% of line value.', effective_date_hint='2026-05-01',
              typed_value={'type': 'percentage', 'number': 2, 'unit': '%', 'text': '2%'}, scope={'client': 'Northwind'})
FRIDAY = dict(kind='rule', statement='Vendors are paid on Fridays.', locator='line:4', quote='Vendor ABCDE1234F is paid on Fridays.',
              effective_date_hint=None)
MISSED = dict(kind='proposed_change', statement='Credit notes need the controller.', locator='line:5', quote='controller sign-off',
              effective_date_hint=None)
NOISE = dict(kind='rule', statement='Lunch is at 1.', locator='line:6', quote='lunch at one', effective_date_hint=None)


class SealingTests(unittest.TestCase):
    def test_first_run_is_quotable_repeats_and_changed_files_are_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, ledger = Path(tmp, 'heldout.json'), Path(tmp, 'ledger.json')
            data.write_text('{"messages": []}')
            self.assertFalse(record_run(data, ledger, models='m', prompt_version='p', metrics={})['sealed'])
            seal(data, ledger, note='AP team, December')
            with self.assertRaises(SealError):
                seal(data, ledger, note='again')  # a sealed set cannot be quietly reset
            first = record_run(data, ledger, models='model-a', prompt_version='proposal-v4', metrics={'recall': 0.8})
            self.assertTrue(first['first_run'])
            second = record_run(data, ledger, models='model-a', prompt_version='proposal-v5', metrics={'recall': 0.9})
            self.assertEqual((second['first_run'], second['run']), (False, 2))
            self.assertIn('not a held-out number', second['note'])
            data.write_text('{"messages": [1]}')  # edited after sealing: a different set
            self.assertFalse(record_run(data, ledger, models='m', prompt_version='p', metrics={})['sealed'])
            self.assertEqual(len(json.loads(ledger.read_text())['sets']), 1)


@unittest.skipUnless(DB, 'RULELEDGER_TEST_DATABASE_URL not set')
class CorrectionsExportTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.ingestion.intake import process_one, register_revision
        self.db = psycopg.connect(DB, autocommit=True)
        self.addCleanup(self.db.close)
        schema = 'ruleledger_test_' + uuid4().hex
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces (organization_id,id,name) VALUES ('a','ap','AP')")
        self.db.execute("INSERT INTO principals VALUES ('a','owner',true),('a','clerk',true)")
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap','owner','owner',true),('a','ap','clerk','employee',true)")
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id='manual:notes', origin_uri='manual:notes',
                          revision_id='r1', media_type='text/plain', payload=TEXT)
        self.db.execute("UPDATE ingestion_jobs SET available_at=clock_timestamp()")
        self.assertTrue(process_one(self.db, 'a'))
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','manual:notes','r1','owner',now()+interval '1 day',NULL)")

    def build(self):
        """The model finds the tolerance (with the wrong date) and Fridays; it cannot quote two items. The owner stages the
        tolerance with the right date, confirms one unchecked item and dismisses the other."""
        from ruleledger.ingestion.proposals import extract_revision, stage_candidate
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.extraction_drops import decide_drop, list_drops
        extract_revision(self.db, organization_id='a', workspace_id='ap', source_id='manual:notes', revision_id='r1', actor_id='owner',
                         model=FixtureModel([STAGED, FRIDAY, MISSED, NOISE]))
        who = dict(organization_id='a', workspace_id='ap', identity=IdentityReference('https://identity.example', 'owner'))
        proposal = self.db.execute("SELECT id FROM extraction_proposals WHERE locator='line:3'").fetchone()[0]
        claim = register_catalog_claim(self.db, organization_id='a', workspace_id='ap', owner_id='owner', topic='Price tolerance',
                                       label='Northwind price tolerance', applicability={'client': 'Northwind'})
        stage_candidate(self.db, organization_id='a', workspace_id='ap', proposal_id=proposal, owner_id='owner', claim_id=claim,
                        confirmed_statement='Northwind price tolerance is 2% of line value.', valid_from=datetime(2026, 4, 30, 18, 30, tzinfo=UTC),
                        typed_value={'type': 'percentage', 'number': 2, 'unit': '%', 'text': '2%'})
        drops = {d['locator']: d['drop_id'] for d in list_drops(self.db, **who)['drops']}
        decide_drop(self.db, **who, drop_id=drops['line:5'], decision='real_change', statement='Northwind credit notes need the controller.')
        decide_drop(self.db, **who, drop_id=drops['line:6'], decision='not_a_change')

    def export(self, actor='owner'):
        from ruleledger.persistence.corrections import export_corrections
        return export_corrections(self.db, organization_id='a', workspace_id='ap', actor=actor,
                                  since=datetime(2026, 1, 1, tzinfo=UTC), until=datetime(2030, 1, 1, tzinfo=UTC))

    def test_export_is_a_capture_suite_of_real_corrections_with_identifiers_redacted(self):
        from ruleledger_eval.capture import OracleModel, load_capture, run_capture
        from ruleledger.persistence.corrections import write
        self.build()
        suite = self.export()
        by_origin = {m['origin']: m for m in suite['messages']}
        self.assertEqual(sorted(by_origin), ['flagged_not_a_change', 'missed_then_confirmed', 'staged'])
        staged = by_origin['staged']
        self.assertEqual((staged['label'], staged['client'], staged['value'], staged['effective']),
                         ('change', 'Northwind', {'type': 'percentage', 'number': 2, 'unit': '%'}, {'date': '2026-05-01'}))
        self.assertEqual(staged['subject'], 'Northwind price tolerance')
        self.assertEqual(staged['corrected'], [])  # the model had value, client and date right
        self.assertEqual(by_origin['flagged_not_a_change']['label'], 'chatter')
        pan = TEXT.split(b'Vendor ')[1].split(b' ')[0].decode()  # the fictional PAN in the test document
        self.assertNotIn(pan, json.dumps(suite))  # identifiers never leave in clear
        self.assertEqual(suite['summary']['staged'], 1)
        self.assertEqual(self.db.execute("SELECT action,actor_id FROM governance_audit WHERE action='export_corrections'").fetchall(),
                         [('export_corrections', 'owner')])
        with tempfile.TemporaryDirectory() as tmp:
            info = write(suite, Path(tmp, 'corrections.json'))
            self.assertEqual(info['examples'], 3)
            loaded = load_capture(Path(tmp, 'corrections.json'))
        report = run_capture(loaded, model=OracleModel(loaded), models_label='oracle')
        self.assertEqual(report['extraction']['by_origin']['missed_then_confirmed']['examples'], 1)
        self.assertEqual(report['extraction']['recall'], 1.0)
        with self.assertRaises(ValueError):
            run_capture(loaded)  # extraction-only sets need a model

    def test_the_date_the_owner_fixed_is_counted(self):
        self.build()
        self.db.execute("UPDATE extraction_proposals SET effective_date_hint='2026-06-01',effective_basis='stated' WHERE locator='line:3'")
        suite = self.export()
        self.assertEqual(suite['summary']['owner_changed']['date'], {'count': 1, 'share': 1.0})
        self.assertEqual(next(m for m in suite['messages'] if m['origin'] == 'staged')['corrected'], ['date'])

    def test_only_an_owner_exports_and_never_into_the_repository(self):
        from ruleledger.persistence.corrections import REPOSITORY, CorrectionsRejected, write
        self.build()
        with self.assertRaises(CorrectionsRejected):
            self.export(actor='clerk')
        with self.assertRaises(CorrectionsRejected):
            write(self.export(), REPOSITORY / 'evaluation' / 'suites' / 'corrections.json')
        self.assertFalse((REPOSITORY / 'evaluation' / 'suites' / 'corrections.json').exists())


if __name__ == '__main__':
    unittest.main()
