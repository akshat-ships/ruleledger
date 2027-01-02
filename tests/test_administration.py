"""Administration in the app (M23): only organization administrators, granted from the command line, can manage
people, groups, chat-account links, retention and operations; every action is audited like its command-line twin."""

import os
import unittest
from uuid import uuid4

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

from ruleledger.persistence.authorization import IdentityReference

TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
OID = '0f0f0f0f-1111-2222-3333-444444444444'


class EndpointTests(unittest.TestCase):
    def setUp(self):
        try:
            import jwt  # noqa: F401
            from fastapi.testclient import TestClient
        except ImportError:
            self.skipTest('API dependencies not installed')
        from contextlib import contextmanager
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from ruleledger.api.config import Settings
        from ruleledger.api.main import create_app
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        self.settings = Settings('a', 'https://identity.example', 'ruleledger-api', public, 'not-used', administration_database_url='postgresql://unused')

        @contextmanager
        def connection(_settings):
            yield object()
        self.client = TestClient(create_app(self.settings, administration_connection_factory=connection))

    def headers(self):
        from datetime import UTC, datetime, timedelta
        import jwt
        now = datetime.now(UTC)
        claims = dict(iss=self.settings.issuer, aud=self.settings.audience, sub='priya', iat=now, exp=now + timedelta(minutes=5))
        return {'Authorization': 'Bearer ' + jwt.encode(claims, self.key, algorithm='RS256', headers={'typ': 'at+jwt'})}

    def test_routes_need_sign_in_map_refusals_and_never_take_the_actor_from_the_body(self):
        from unittest.mock import patch
        from ruleledger.persistence import administration as admin
        self.assertEqual(self.client.get('/v1/admin/people').status_code, 401)
        with patch.object(admin, 'people', side_effect=admin.AdminDenied('x')):
            self.assertEqual(self.client.get('/v1/admin/people', headers=self.headers()).status_code, 403)
        with patch.object(admin, 'suspend', return_value={'suspension_id': 's', 'bindings': 1, 'memberships': 1}) as suspend:
            ok = self.client.post('/v1/admin/people/ravi/suspension', headers=self.headers(), json={'reason': 'Lost laptop'})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(suspend.call_args.kwargs['identity'].subject, 'priya')
            extra = self.client.post('/v1/admin/people/ravi/suspension', headers=self.headers(), json={'reason': 'Lost laptop', 'actor': 'owner'})
            self.assertEqual(extra.status_code, 422)
        with patch.object(admin, 'set_retention', side_effect=admin.AdminRequestRejected('Keep answers 30 to 3650 days')):
            bad = self.client.put('/v1/admin/retention', headers=self.headers(), json=dict(answer_days=1, notification_days=30, rejected_upload_days=7))
            self.assertEqual((bad.status_code, bad.json()['detail']), (409, 'Keep answers 30 to 3650 days'))
        with patch.object(admin, 'operations', side_effect=RuntimeError('secret detail')):
            down = self.client.get('/v1/admin/operations', headers=self.headers())
            self.assertEqual((down.status_code, down.json()['detail']), (503, 'Administration service unavailable'))
        self.assertEqual(self.client.post('/v1/admin/accounts', headers=self.headers(),
                                          json={'kind': 'teams', 'workspace_id': 'ap', 'account': OID}).status_code, 409)  # Teams not configured


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class AdministrationTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from ruleledger.admin import grant_admin
        grant_admin(self.db, organization_id='a', principal_id='priya', actor='operator')
        self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")

    def me(self, who='priya'):
        return IdentityReference('https://id.example', who)

    def test_only_granted_administrators_get_in_and_workspace_owners_are_not_enough(self):
        from ruleledger.admin import AdminRejected, grant_admin
        from ruleledger.persistence import administration as admin
        self.assertEqual(admin.whoami(self.db, organization_id='a', identity=self.me())['principal_id'], 'priya')
        for who in ('owner', 'ravi', 'nobody'):
            with self.assertRaises(admin.AdminDenied):
                admin.people(self.db, organization_id='a', identity=self.me(who))
        grant_admin(self.db, organization_id='a', principal_id='priya', actor='operator', active=False)
        with self.assertRaises(admin.AdminDenied):
            admin.people(self.db, organization_id='a', identity=self.me())
        with self.assertRaises(AdminRejected):
            grant_admin(self.db, organization_id='a', principal_id='ghost', actor='operator')
        actions = [r[0] for r in self.db.execute("SELECT action FROM identity_audit WHERE subject_id='priya' ORDER BY recorded_at").fetchall()]
        self.assertEqual(actions, ['admin_granted', 'admin_revoked'])

    def test_suspend_and_lift_from_the_app_match_the_command_line(self):
        from ruleledger.persistence import administration as admin
        result = admin.suspend(self.db, organization_id='a', identity=self.me(), principal_id='ravi', reason='Lost laptop', reference='INC-9')
        self.assertEqual((result['bindings'], result['memberships']), (1, 1))
        ravi = next(p for p in admin.people(self.db, organization_id='a', identity=self.me()) if p['principal_id'] == 'ravi')
        self.assertTrue(ravi['suspended'])
        self.assertEqual(ravi['suspension_reason'], 'Lost laptop')
        self.assertFalse(ravi['active'])
        for target, text in (('priya', 'yourself'), ('ravi', 'already suspended')):
            with self.assertRaisesRegex(admin.AdminRequestRejected, text):
                admin.suspend(self.db, organization_id='a', identity=self.me(), principal_id=target, reason='Again')
        self.assertTrue(admin.lift(self.db, organization_id='a', identity=self.me(), principal_id='ravi', reason='Found it')['restored'])
        actor = self.db.execute("SELECT actor FROM identity_audit WHERE action='suspension_lifted'").fetchone()[0]
        self.assertEqual(actor, 'priya')  # the administrator, resolved from the sign-in, not from the request

    def test_other_administrators_cannot_be_suspended_in_the_app(self):
        from ruleledger.admin import grant_admin
        from ruleledger.persistence import administration as admin
        grant_admin(self.db, organization_id='a', principal_id='owner', actor='operator')
        with self.assertRaisesRegex(admin.AdminRequestRejected, 'command line'):
            admin.suspend(self.db, organization_id='a', identity=self.me(), principal_id='owner', reason='Takeover attempt')

    def test_chat_accounts_link_and_unlink(self):
        from ruleledger.persistence import administration as admin
        admin.link_account(self.db, organization_id='a', identity=self.me(), kind='teams', workspace_id='ap', principal_id='ravi',
                           tenant_id=TENANT, object_id=OID)
        with self.assertRaisesRegex(admin.AdminRequestRejected, 'choose to move it'):
            admin.link_account(self.db, organization_id='a', identity=self.me(), kind='teams', workspace_id='ap', principal_id='meena',
                               tenant_id=TENANT, object_id=OID)
        admin.link_account(self.db, organization_id='a', identity=self.me(), kind='slack', workspace_id='ap', principal_id='meena',
                           team='T0123ABCD', user='U0123ABCD')
        meena = next(p for p in admin.people(self.db, organization_id='a', identity=self.me()) if p['principal_id'] == 'meena')
        self.assertIn('slack', {a['kind'] for a in meena['accounts'] if a['active']})
        admin.link_account(self.db, organization_id='a', identity=self.me(), kind='teams', workspace_id='ap', tenant_id=TENANT, object_id=OID,
                           active=False)
        with self.assertRaisesRegex(admin.AdminRequestRejected, 'No active link'):
            admin.link_account(self.db, organization_id='a', identity=self.me(), kind='teams', workspace_id='ap', tenant_id=TENANT,
                               object_id=OID, active=False)
        actions = {r[0] for r in self.db.execute("SELECT action FROM governance_audit WHERE actor_id='priya'").fetchall()}
        self.assertEqual(actions, {'teams_account_linked', 'teams_account_unlinked', 'slack_account_linked'})

    def test_group_roles_resync_members(self):
        from ruleledger.persistence import administration as admin
        from ruleledger.persistence import provisioning as prov
        user = prov.create_user(self.db, organization_id='a', tenant_id=TENANT, body={'userName': 'kiran@contoso.example', 'externalId': OID})
        prov.create_group(self.db, organization_id='a', tenant_id=TENANT, body={'displayName': 'AP Reviewers', 'members': [{'value': user['id']}]})
        kiran = self.db.execute('SELECT principal_id FROM scim_users WHERE id=%s', (user['id'],)).fetchone()[0]
        admin.set_group_role(self.db, organization_id='a', identity=self.me(), tenant_id=TENANT, workspace_id='ap', group_name='ap reviewers',
                             role='reviewer')
        role = lambda: self.db.execute("SELECT role,active FROM workspace_memberships WHERE workspace_id='ap' AND principal_id=%s",  # noqa: E731
                                       (kiran,)).fetchone()
        self.assertEqual(role(), ('reviewer', True))
        listed = admin.groups(self.db, organization_id='a', identity=self.me())
        self.assertEqual(listed['groups'][0]['mappings'], [{'workspace_id': 'ap', 'role': 'reviewer'}])
        name = self.db.execute("SELECT name FROM workspaces WHERE organization_id='a' AND id='ap'").fetchone()[0]
        self.assertEqual(listed['workspace_names']['ap'], name)  # Admin shows workspace names, not IDs
        person = next(p for p in admin.people(self.db, organization_id='a', identity=self.me()) if p['principal_id'] == kiran)
        self.assertEqual(person['workspaces'][0]['workspace_name'], name)
        admin.set_group_role(self.db, organization_id='a', identity=self.me(), tenant_id=TENANT, workspace_id='ap', group_name='AP Reviewers',
                             role=None)
        self.assertEqual(role()[1], False)
        with self.assertRaisesRegex(admin.AdminRequestRejected, 'not mapped'):
            admin.set_group_role(self.db, organization_id='a', identity=self.me(), tenant_id=TENANT, workspace_id='ap',
                                 group_name='AP Reviewers', role=None)

    def test_retention_bounds_and_operations_counts(self):
        from ruleledger.persistence import administration as admin
        self.assertIsNone(admin.retention(self.db, organization_id='a', identity=self.me()))
        for bad in (dict(answer_days=29, notification_days=60, rejected_upload_days=7), dict(answer_days=90, notification_days=60, rejected_upload_days=True)):
            with self.assertRaises(admin.AdminRequestRejected):
                admin.set_retention(self.db, organization_id='a', identity=self.me(), **bad)
        saved = admin.set_retention(self.db, organization_id='a', identity=self.me(), answer_days=365, notification_days=90, rejected_upload_days=30)
        self.assertEqual((saved['answer_days'], saved['set_by']), (365, 'priya'))
        ops = admin.operations(self.db, organization_id='a', identity=self.me())
        self.assertEqual(ops['answers_queued'], 0)

    def test_ai_processing_says_which_model_ran_where(self):
        """From metered calls only: stage, model, provider and location; old calls and unknown IDs are not guessed (ADR-127)."""
        from ruleledger.persistence import administration as admin
        self.db.execute("INSERT INTO inference_budgets(organization_id,monthly_limit,calls_per_minute) VALUES ('a',1000000000,30) ON CONFLICT DO NOTHING")
        calls = [('extract', 'claude-sonnet-5-5', 'completed', 1), ('extract', 'claude-sonnet-5-5', 'uncertain', 2),
                 ('verify', 'claude-haiku-5-5', 'completed', 1), ('generate', 'in.anthropic.claude-sonnet-5', 'completed', 3),
                 ('embedding', 'amazon.titan-embed-text-v2:0', 'completed', 4), ('rerank', 'mystery-model', 'completed', 5),
                 ('generate', 'apac.anthropic.claude-sonnet-5', 'completed', 45)]
        for stage, model, status, days_ago in calls:
            self.db.execute('''INSERT INTO inference_usage(organization_id,id,created_at,stage,model_id,reserved,charged,status)
                VALUES ('a',%s,clock_timestamp()-make_interval(days=>%s),%s,%s,10,5,%s)''', (uuid4().hex, days_ago, stage, model, status))
        seen = admin.ai_processing(self.db, organization_id='a', identity=self.me())
        rows = {(m['stage'], m['model_id']): m for m in seen['models']}
        self.assertEqual(seen['days'], 30)
        self.assertNotIn(('generate', 'apac.anthropic.claude-sonnet-5'), rows)  # older than 30 days
        extract = rows[('extract', 'claude-sonnet-5-5')]
        self.assertEqual((extract['calls'], extract['failed'], extract['provider'], extract['location']),
                         (2, 1, 'Microsoft Foundry', 'United States (US Data Zone)'))
        self.assertEqual(rows[('generate', 'in.anthropic.claude-sonnet-5')]['location'], 'India')
        self.assertEqual(rows[('embedding', 'amazon.titan-embed-text-v2:0')]['provider'], 'Amazon Bedrock')
        self.assertEqual((rows[('rerank', 'mystery-model')]['provider'], rows[('rerank', 'mystery-model')]['location']), (None, None))
        with self.assertRaises(admin.AdminDenied):
            admin.ai_processing(self.db, organization_id='a', identity=self.who['owner'])

    def connection(self):
        from ruleledger.persistence.connectors import create_connection
        return create_connection(self.db, organization_id='a', workspace_id='ap', identity=self.who['owner'], provider='microsoft-mailbox',
                                 collection_id='box', identity_issuer=self.who['owner'].issuer)

    def test_retention_per_source_lists_connections_and_addresses_and_checks_bounds(self):
        from ruleledger.persistence import administration as admin
        from ruleledger.persistence.inbound_email import create_address
        kw = dict(organization_id='a', identity=self.me())
        connection = self.connection()
        address = create_address(self.db, **self.scope, identity=self.who['owner'], label='Client notices', allowed_domains=['northwind.example'],
                                 audience='workspace')['address_id']
        listed = {(s['kind'], s['target_id']): s for s in admin.source_retention(self.db, **kw)}
        self.assertEqual(listed[('connection', connection)]['source_kind'], 'Shared mailbox folder')
        self.assertEqual((listed[('forwarding_address', address)]['label'], listed[('forwarding_address', address)]['unused_days']), ('Client notices', None))
        for bad in (29, 3651, True, '90'):
            with self.assertRaises(admin.AdminRequestRejected):
                admin.set_source_retention(self.db, **kw, kind='connection', target_id=connection, unused_days=bad)
        with self.assertRaises(admin.AdminRequestRejected):
            admin.set_source_retention(self.db, **kw, kind='connection', target_id='nope', unused_days=90)
        saved = {(s['kind'], s['target_id']): s for s in admin.set_source_retention(self.db, **kw, kind='connection', target_id=connection, unused_days=90)}
        self.assertEqual((saved[('connection', connection)]['unused_days'], saved[('connection', connection)]['set_by']), (90, 'priya'))
        admin.set_source_retention(self.db, **kw, kind='connection', target_id=connection, unused_days=None)  # back to keep everything
        self.assertEqual(self.db.execute("SELECT count(*) FROM identity_audit WHERE action='source_retention_set'").fetchone()[0], 2)
        with self.assertRaises(admin.AdminDenied):
            admin.source_retention(self.db, organization_id='a', identity=self.who['owner'])  # owners aren't administrators

    def test_the_administration_role_needs_only_its_contract(self):
        from psycopg import sql
        from ruleledger.api.administration import INSERT, READ, SELECT_ONLY, UPDATE, check_administration_role
        from ruleledger.persistence import administration as admin
        from ruleledger.persistence import provisioning as prov
        user = prov.create_user(self.db, organization_id='a', tenant_id=TENANT, body={'userName': 'kiran@contoso.example', 'externalId': OID})
        prov.create_group(self.db, organization_id='a', tenant_id=TENANT, body={'displayName': 'AP Team', 'members': [{'value': user['id']}]})
        role = sql.Identifier('ruleledger_administration_' + uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema), role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            with self.assertRaisesRegex(RuntimeError, 'ruleledger_provisioning'):
                check_administration_role(self.db)
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('GRANT ruleledger_provisioning TO {}').format(role))
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in READ), role))
            for action, grants in (('SELECT', SELECT_ONLY), ('INSERT', INSERT), ('UPDATE', UPDATE)):
                for table, cols in grants.items():
                    self.db.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(action), sql.SQL(',').join(sql.Identifier(c) for c in cols),
                                                                               sql.Identifier(table), role))
            connection = self.connection()
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            check_administration_role(self.db)
            kw = dict(organization_id='a', identity=self.me())
            admin.source_retention(self.db, **kw)
            admin.set_source_retention(self.db, **kw, kind='connection', target_id=connection, unused_days=90)
            admin.people(self.db, **kw)
            admin.suspend(self.db, **kw, principal_id='ravi', reason='Lost laptop')
            admin.lift(self.db, **kw, principal_id='ravi', reason='Found')
            admin.set_group_role(self.db, **kw, tenant_id=TENANT, workspace_id='ap', group_name='AP Team', role='employee')
            admin.set_group_role(self.db, **kw, tenant_id=TENANT, workspace_id='ap', group_name='AP Team', role='reviewer')
            admin.link_account(self.db, **kw, kind='slack', workspace_id='ap', principal_id='meena', team='T0123ABCD', user='U0123ABCD')
            admin.set_retention(self.db, **kw, answer_days=365, notification_days=90, rejected_upload_days=30)
            admin.set_retention(self.db, **kw, answer_days=400, notification_days=90, rejected_upload_days=30)
            admin.operations(self.db, **kw)
            admin.ai_processing(self.db, **kw)
            admin.groups(self.db, **kw)
            for forbidden in ('SELECT count(*) FROM canonical_blocks', 'SELECT question FROM answer_jobs', 'SELECT collection_id FROM connector_connections',
                              'SELECT allowed_domains FROM inbound_addresses',
                              "UPDATE organization_admins SET active=true", "DELETE FROM principals"):
                with self.assertRaises(Exception), self.db.transaction():
                    self.db.execute(forbidden)
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))


if __name__ == '__main__':
    unittest.main()
