"""Catalog suggestions from extracted parameters (advisory; nothing is created)."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.domain.schema_suggestions import split_parameter

SOP = b"""# AP SOP

## 5.2 Price tolerance

Excess over the PO price is allowed up to 1% of line value.

The excess is capped at Rs 500 per line.

## 8 Payments

Northwind invoices are paid in the Friday run.
"""


class SplitTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(split_parameter('price tolerance - percent of line value'), ('Price tolerance', 'percent of line value'))
        self.assertEqual(split_parameter('TDS: rate for professional services'), ('TDS', 'rate for professional services'))
        self.assertEqual(split_parameter('payment run days'), ('Payment run days', 'rule'))


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class SuggestionDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.ingestion.intake import process_one, register_revision
        from ruleledger.persistence.authorization import IdentityReference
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
        for principal, role in (('owner', 'owner'), ('head', 'owner'), ('ravi', 'reviewer')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        register_revision(self.db, organization_id='a', workspace_id='ap', source_id='sop', origin_uri='upload:sop.md', revision_id='r1',
                          media_type='text/markdown', payload=SOP)
        process_one(self.db, 'a')
        for principal in ('owner', 'head', 'ravi'):
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a','sop','r1',%s,now()+interval '1 day',NULL)", (principal,))
        self.who = {p: IdentityReference('https://id.example', p) for p in ('owner', 'head', 'ravi')}
        self.scope = dict(organization_id='a', workspace_id='ap')

    def extract(self, rows):
        from ruleledger.ai.gateway import ModelReply
        from ruleledger.ingestion.proposals import extract_revision

        class Model:
            model_id = 'stub'

            def complete(self, system, document):
                return ModelReply(json.dumps(rows), 1, 1)
        extract_revision(self.db, **self.scope, source_id='sop', revision_id='r1', actor_id='owner', model=Model())

    def row(self, locator, quote, parameter, scope=None):
        return dict(kind='rule', statement=quote, locator=locator, quote=quote, effective_date_hint=None, parameter=parameter, scope=scope or {})

    def test_unmapped_parameters_are_suggested_to_owners(self):
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.publication import PublicationRejected
        from ruleledger.persistence.schema_suggestions import catalog_suggestions
        self.extract([
            self.row('line:5', 'Excess over the PO price is allowed up to 1% of line value.', 'price tolerance - percent of line value'),
            self.row('line:7', 'The excess is capped at Rs 500 per line.', 'price tolerance - cap per line'),
            self.row('line:11', 'Northwind invoices are paid in the Friday run.', 'payments - run days', {'client': 'Northwind'}),
        ])
        found = {s['label']: s for s in catalog_suggestions(self.db, **self.scope, identity=self.who['owner'])}
        self.assertEqual(set(found), {'percent of line value', 'cap per line', 'run days'})
        self.assertEqual((found['run days']['topic'], found['run days']['suggested_scope']), ('Payments', {'client': 'Northwind'}))
        self.assertEqual(found['cap per line']['existing'], [])
        # Registered catalog rules are reported as existing so the owner maps instead of duplicating.
        claim = register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Price tolerance', label='cap per line', applicability={})
        again = {s['label']: s for s in catalog_suggestions(self.db, **self.scope, identity=self.who['owner'])}
        self.assertEqual(again['cap per line']['existing'], [{'claim_id': claim, 'scope': '{}'}])
        # A proposal staged as a candidate is no longer unmapped.
        from ruleledger.ingestion.proposals import stage_candidate
        proposal = self.db.execute("SELECT id FROM extraction_proposals WHERE locator='line:7'").fetchone()[0]
        stage_candidate(self.db, **self.scope, proposal_id=proposal, owner_id='owner', claim_id=claim,
                        confirmed_statement='The excess is capped at Rs 500 per line.', valid_from=datetime(2026, 4, 1, tzinfo=UTC))
        self.assertNotIn('cap per line', {s['label'] for s in catalog_suggestions(self.db, **self.scope, identity=self.who['owner'])})
        with self.assertRaises(PublicationRejected):
            catalog_suggestions(self.db, **self.scope, identity=self.who['ravi'])
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='head'")
        self.assertEqual(catalog_suggestions(self.db, **self.scope, identity=self.who['head']), [])


if __name__ == '__main__':
    unittest.main()
