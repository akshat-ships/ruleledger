"""AP capability against published rules: enablement, bindings, scope, history and access.

Synthetic AP corpus ingested through the real parser so citations carry section labels.
Opt-in: RULELEDGER_TEST_DATABASE_URL must point to a dedicated, disposable database.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.persistence.authorization import IdentityReference

SOP = b"""# AP Standard Operating Procedure

## 5.2 Price tolerance

Excess over the PO price is allowed up to the lower of 1% of line value and Rs 500.

## 6 Quantity tolerance

No quantity excess over the GRN is allowed.
"""
MEMO = b"""# Client memo CM-NW-02

For Northwind, bulk materials (cement, reinforcement steel, sand) may exceed GRN by 5%, up to Rs 25,000.
"""
PCT, MONEY = {'type': 'percentage', 'unit': '%'}, {'type': 'money', 'unit': 'INR'}


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class CapabilityDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.ingestion.intake import process_one, register_revision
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
        for principal, role in (('owner', 'owner'), ('reviewer', 'reviewer'), ('clerk', 'employee')):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://id.example',%s,%s,true)", (principal, principal))
        for source, payload in (('sop', SOP), ('memo', MEMO)):
            register_revision(self.db, organization_id='a', workspace_id='ap', source_id=source, origin_uri=f'upload:{source}.md',
                              revision_id='r1', media_type='text/markdown', payload=payload)
            process_one(self.db, 'a')
            for principal in ('owner', 'reviewer', 'clerk'):
                self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,'r1',%s,now()+interval '1 day',NULL)", (source, principal))
        self.scope = dict(organization_id='a', workspace_id='ap')
        catalog = dict(**self.scope, owner_id='owner')
        self.claims = {
            'pct': register_catalog_claim(self.db, topic='Price tolerance', label='percent of line', applicability={}, **catalog),
            'cap': register_catalog_claim(self.db, topic='Price tolerance', label='cap', applicability={}, **catalog),
            'qty': register_catalog_claim(self.db, topic='Quantity tolerance', label='percent', applicability={}, **catalog),
            'qty_nw': register_catalog_claim(self.db, topic='Quantity tolerance', label='percent', applicability={'client': 'Northwind'}, **catalog),
            'qcap_nw': register_catalog_claim(self.db, topic='Quantity tolerance', label='cap value', applicability={'client': 'Northwind'}, **catalog),
            'mat_nw': register_catalog_claim(self.db, topic='Quantity tolerance', label='materials', applicability={'client': 'Northwind'}, **catalog),
        }
        self.owner, self.reviewer, self.clerk = (IdentityReference('https://id.example', p) for p in ('owner', 'reviewer', 'clerk'))

    def publish(self, claim, statement, value, source='sop', locator='line:5', start='2026-04-01T00:00:00Z', end=None, replaces=None):
        from ruleledger.persistence.publication import publish_candidate, review_candidate
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,valid_to,submitted_by,
            submitted_at,replaces_version_id,typed_value) VALUES ('a','ap',%s,%s,%s,%s,%s,'owner',now(),%s,%s)""",
            (cid, self.claims[claim], statement, start, end, replaces, json.dumps(value)))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,%s,'r1',%s)", (cid, source, locator))
        digest = review_candidate(self.db, **self.scope, candidate_id=cid, reviewer_id='reviewer')[2]
        publish_candidate(self.db, **self.scope, candidate_id=cid, reviewer_id='reviewer', reviewed_digest=digest)
        return self.db.execute("""SELECT v.id FROM claim_versions v JOIN publications p ON p.id=v.publication_id
            WHERE p.candidate_id=%s AND v.retracted_at IS NULL""", (cid,)).fetchone()[0]

    def setup_ap(self, bind=True):
        from ruleledger.persistence.capabilities import bind_parameter, enable_capability
        enable_capability(self.db, **self.scope, identity=self.owner, capability='ap')
        if bind:
            for parameter, topic, label in (('price_tolerance.pct_of_line', 'Price tolerance', 'percent of line'),
                                            ('price_tolerance.cap_inr', 'Price tolerance', 'cap'),
                                            ('quantity_tolerance.pct', 'Quantity tolerance', 'percent'),
                                            ('quantity_tolerance.cap_value_inr', 'Quantity tolerance', 'cap value'),
                                            ('quantity_tolerance.materials', 'Quantity tolerance', 'materials')):
                bind_parameter(self.db, **self.scope, identity=self.owner, capability='ap', parameter=parameter, topic=topic, label=label)

    def calc(self, calculator, identity=None, **kw):
        from ruleledger.persistence.capabilities import calculate
        inputs = kw.pop('inputs')
        return calculate(self.db, **self.scope, identity=identity or self.clerk, capability='ap', calculator=calculator,
                         inputs=inputs, **kw)

    PRICE = dict(po_unit_price=395, invoice_unit_price=400, quantity=500)

    def test_disabled_by_default_owner_enables_and_unbound_is_reported(self):
        from ruleledger.persistence.capabilities import CapabilityUnavailable, binding_status, enable_capability
        from ruleledger.persistence.publication import PublicationRejected
        with self.assertRaises(CapabilityUnavailable):
            self.calc('price', inputs=self.PRICE)
        with self.assertRaises(PublicationRejected):
            enable_capability(self.db, **self.scope, identity=self.reviewer, capability='ap')
        self.setup_ap(bind=False)
        self.assertEqual(self.calc('price', inputs=self.PRICE),
                         {'status': 'rule_missing', 'detail': 'price_tolerance.pct_of_line is not bound to a rule in this workspace'})
        status = binding_status(self.db, **self.scope, identity=self.owner, capability='ap')
        self.assertIsNone(status['price_tolerance.pct_of_line']['binding'])

    def test_calculation_cites_sections_and_logs_versions(self):
        pct = self.publish('pct', 'Price excess up to 1% of line value', {**PCT, 'number': 1})
        cap = self.publish('cap', 'Price excess capped at Rs 500', {**MONEY, 'number': 500})
        self.setup_ap()
        out = self.calc('price', inputs=self.PRICE)
        self.assertEqual((out['status'], out['passed'], out['exception_code'], out['result']['limit']), ('calculated', False, 'PRICE_VAR', 500))
        self.assertEqual({c['version_id'] for c in out['citations']}, {pct, cap})
        self.assertEqual(out['citations'][0]['evidence'][0]['citation'], '§5.2 Price tolerance')
        self.assertEqual(out['citations'][0]['evidence'][0]['title'], 'AP Standard Operating Procedure')
        logged = self.db.execute('SELECT version_ids,principal_id FROM capability_calculations WHERE id=%s', (out['calculation_id'],)).fetchone()
        self.assertEqual((set(logged[0]), logged[1]), ({pct, cap}, 'clerk'))

    def test_as_of_history_and_as_known_at(self):
        old = self.publish('pct', 'Price excess up to 2% of line value', {**PCT, 'number': 2}, start='2023-07-01T00:00:00Z')
        self.publish('cap', 'Price excess capped at Rs 500', {**MONEY, 'number': 500}, start='2023-07-01T00:00:00Z')
        before_change = self.db.execute('SELECT clock_timestamp()').fetchone()[0]
        self.publish('pct', 'Price excess up to 1% of line value', {**PCT, 'number': 1}, replaces=old)
        self.setup_ap()
        line = dict(po_line_value=30_000, excess=400)  # 2% = 600 -> cap 500 passes; 1% = 300 fails
        self.assertTrue(self.calc('price', inputs=line, valid_at=datetime(2026, 3, 15, tzinfo=UTC))['passed'])
        self.assertFalse(self.calc('price', inputs=line)['passed'])
        self.assertTrue(self.calc('price', inputs={**line, 'as_of': '2026-03-15'})['passed'])  # per-calculation date
        # What we believed before the change was recorded: the old 2% rule, even for today.
        self.assertTrue(self.calc('price', inputs=line, known_at=before_change)['passed'])

    def test_client_rule_overrides_general_until_it_expires(self):
        self.publish('qty', 'No quantity excess over the GRN', {'type': 'percentage', 'number': 0, 'unit': '%'}, locator='line:9')
        memo = dict(source='memo', locator='line:3', end='2027-04-01T00:00:00Z')
        self.publish('qty_nw', 'Northwind bulk materials may exceed GRN by 5%', {**PCT, 'number': 5}, **memo)
        self.publish('qcap_nw', 'Northwind quantity excess capped at Rs 25,000', {**MONEY, 'number': 25_000}, **memo)
        self.publish('mat_nw', 'Northwind bulk materials', {'type': 'list', 'items': ['cement', 'reinforcement steel', 'sand']}, **memo)
        self.setup_ap()
        base = dict(grn_quantity=1000, invoice_quantity=1040, unit_price=500, material='cement', client='Northwind')
        nw = self.calc('quantity', inputs={**base, 'invoice_date': '2026-11-07'})
        self.assertEqual((nw['passed'], nw['citations'][0]['scope']), (True, {'client': 'Northwind'}))
        self.assertFalse(self.calc('quantity', inputs={**base, 'invoice_date': '2027-04-02'})['passed'])  # memo expired
        self.assertFalse(self.calc('quantity', inputs={**base, 'client': 'Retail', 'invoice_date': '2026-11-07'})['passed'])

    def test_inaccessible_client_rule_never_falls_back_to_general(self):
        self.publish('qty', 'No quantity excess over the GRN', {'type': 'percentage', 'number': 0, 'unit': '%'}, locator='line:9')
        self.publish('qty_nw', 'Northwind bulk materials may exceed GRN by 5%', {**PCT, 'number': 5}, source='memo', locator='line:3')
        self.setup_ap()
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='clerk' AND source_id='memo'")
        out = self.calc('quantity', inputs=dict(grn_quantity=1000, invoice_quantity=1040, unit_price=1, material='cement', client='Northwind'))
        self.assertEqual(out['status'], 'rule_missing')
        self.assertIn('not available to you', out['detail'])

    def test_binding_and_input_validation(self):
        from ruleledger.persistence.capabilities import CapabilityUnavailable, bind_parameter
        self.setup_ap(bind=False)
        for parameter, label in (('price_tolerance.unknown', 'cap'), ('price_tolerance.cap_inr', 'no such label')):
            with self.subTest(parameter=parameter), self.assertRaises(CapabilityUnavailable):
                bind_parameter(self.db, **self.scope, identity=self.owner, capability='ap', parameter=parameter,
                               topic='Price tolerance', label=label)
        with self.assertRaises(CapabilityUnavailable):
            bind_parameter(self.db, **self.scope, identity=self.owner, capability='payroll', parameter='x', topic='y', label='z')
        self.assertEqual(self.calc('price', inputs={'po_line_value': 100})['status'], 'invalid_input')


    def test_answer_job_calculates_and_builds_the_card(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_hybrid import FixtureEmbedding
        from test_verified_answers import Stage
        from ruleledger.persistence.answer_jobs import get_result, process_one, submit
        old = self.publish('pct', 'Price excess up to 2% of line value', {**PCT, 'number': 2}, start='2023-07-01T00:00:00Z')
        self.publish('cap', 'Price excess capped at Rs 500', {**MONEY, 'number': 500}, start='2023-07-01T00:00:00Z')
        new = self.publish('pct', 'Price excess up to 1% of line value', {**PCT, 'number': 1}, replaces=old)
        self.setup_ap()
        now = self.db.execute('SELECT clock_timestamp()').fetchone()[0]
        ask = dict(**self.scope, identity=self.clerk, valid_at=now, known_at=now, context={})

        def rank(payload):
            if 'calculators' in payload:  # routing call
                q = payload['question']
                if 'PO line' in q:
                    return {'capability': 'ap', 'calculator': 'price', 'inputs': {'po_line_value': 12000, 'excess': 340}}
                return {'capability': None, 'calculator': None, 'inputs': {}}
            return []
        models = dict(embedding=FixtureEmbedding(), reranker=Stage('rank', rank),
                      generator=Stage('gen', []), verifier=Stage('verify', {'sentences': [], 'complete': False}))
        calc_job = submit(self.db, **ask, request_key='calc', question='PO line 12,000 and the invoice is 340 more. OK?')
        self.assertTrue(process_one(self.db, 'a', **models))
        answer = get_result(self.db, **self.scope, identity=self.clerk, job_id=calc_job)
        card = answer['answer']['card']
        self.assertEqual((answer['status'], card['kind'], card['calculation']['exception_code']), ('answered', 'calculation', 'PRICE_VAR'))
        self.assertEqual(card['rule_text'], 'Hold the line — price variance above tolerance [1][2]')
        self.assertEqual(card['citations'][0]['citation'], '§5.2 Price tolerance')
        self.assertEqual([(o['version_id'], o['superseded_by']) for o in card['older_sources']],
                         [(self.db.execute("SELECT id FROM claim_versions WHERE claim_id=%s AND valid_to='2026-04-01'",
                                           (self.claims['pct'],)).fetchone()[0], new)])
        self.assertEqual(card['route']['role'], 'PO buyer (amend the PO or obtain a credit note)')

        tds_job = submit(self.db, **ask, request_key='tds', question='Which TDS section applies to a CCTV AMC?')
        self.assertTrue(process_one(self.db, 'a', **models))
        self.assertEqual(get_result(self.db, **self.scope, identity=self.clerk, job_id=tds_job)['not_covered']['route']['role'], 'Tax Desk')

        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='clerk' AND source_id='sop'")
        self.assertEqual(get_result(self.db, **self.scope, identity=self.clerk, job_id=calc_job), {'status': 'unavailable'})


    def test_client_aliases_resolve_to_the_client_rule_and_unknown_clients_fail(self):
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.entities import (
            EntityUnavailable, add_alias, create_entity, list_entities, merge_entities, remove_alias,
        )
        from ruleledger.persistence.publication import PublicationRejected
        self.publish('qty', 'No quantity excess over the GRN', {'type': 'percentage', 'number': 0, 'unit': '%'}, locator='line:9')
        memo = dict(source='memo', locator='line:3')
        self.publish('qty_nw', 'Northwind bulk materials may exceed GRN by 5%', {**PCT, 'number': 5}, **memo)
        self.publish('qcap_nw', 'Northwind quantity excess capped at Rs 25,000', {**MONEY, 'number': 25_000}, **memo)
        self.publish('mat_nw', 'Northwind bulk materials', {'type': 'list', 'items': ['cement', 'reinforcement steel', 'sand']}, **memo)
        self.setup_ap()
        owner = dict(**self.scope, identity=self.owner)
        with self.assertRaises(PublicationRejected):
            create_entity(self.db, **self.scope, identity=self.clerk, kind='client', canonical_name='Northwind')
        nw, similar = create_entity(self.db, **owner, kind='client', canonical_name='Northwind', aliases=['Northwind Infra Pvt Ltd'])
        self.assertEqual(similar, [])
        add_alias(self.db, **owner, entity_id=nw, alias='NW')
        base = dict(grn_quantity=1000, invoice_quantity=1040, unit_price=500, material='cement', invoice_date='2026-11-07')
        for name in ('NW', 'northwind infra private limited', 'Northwind'):
            with self.subTest(name=name):
                self.assertTrue(self.calc('quantity', inputs={**base, 'client': name})['passed'])
        unknown = self.calc('quantity', inputs={**base, 'client': 'Acme Retail'})
        self.assertEqual(unknown['status'], 'rule_missing')
        self.assertIn('Unknown client "Acme Retail"', unknown['detail'])
        # A duplicate entity is suggested, never merged automatically; the owner merges it.
        dup, similar = create_entity(self.db, **owner, kind='client', canonical_name='Northwind Infrastructure', aliases=['NWI'])
        self.assertEqual([s['entity_id'] for s in similar], [nw])
        self.assertFalse(self.calc('quantity', inputs={**base, 'client': 'NWI'})['passed'])  # known client, no rule of its own: general rule
        merge_entities(self.db, **owner, keep_id=nw, merge_id=dup, rationale='Same client')
        self.assertTrue(self.calc('quantity', inputs={**base, 'client': 'NWI'})['passed'])
        self.assertEqual([e['canonical_name'] for e in list_entities(self.db, **self.scope, identity=self.clerk, kind='client')], ['Northwind'])
        with self.assertRaises(EntityUnavailable):  # a name belongs to one entity
            create_entity(self.db, **owner, kind='client', canonical_name='Other', aliases=['NW'])
        remove_alias(self.db, **owner, entity_id=nw, alias='NW')
        self.assertEqual(self.calc('quantity', inputs={**base, 'client': 'NW'})['status'], 'rule_missing')
        # Scoped rules registered under an alias land on the canonical client.
        claim = register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Payments', label='run days',
                                       applicability={'client': 'Northwind Infra Pvt. Ltd.'})
        self.assertEqual(self.db.execute('SELECT applicability FROM claims WHERE id=%s', (claim,)).fetchone()[0], {'client': 'Northwind'})
        with self.assertRaises(ValueError):
            register_catalog_claim(self.db, **self.scope, owner_id='owner', topic='Payments', label='run days',
                                   applicability={'client': 'Unknown Co'})


if __name__ == '__main__':
    unittest.main()
