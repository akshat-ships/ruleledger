"""Production roles from the shared grant plan, and a verifier that catches what it should (ADR-110)."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

DB = os.environ.get('RULELEDGER_TEST_DATABASE_URL')


class PasswordsFileTests(unittest.TestCase):
    def write(self, data, mode=0o600):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name, 'passwords.json')
        path.write_text(json.dumps(data))
        os.chmod(path, mode)
        return path

    def core(self):
        return {name: uuid4().hex + uuid4().hex for name in ('rl_api_read', 'rl_api_answer', 'rl_governance', 'rl_ingestion', 'rl_answer')}

    def test_rules_for_the_passwords_file(self):
        from ruleledger.role_provisioning import ProvisioningRejected, load_passwords
        self.assertEqual(set(load_passwords(self.write(self.core()))), set(self.core()))
        bad = [(self.core(), 0o644, 'owner only'), ({**self.core(), 'rl_superuser': 'x' * 30}, 0o600, 'Unknown roles'),
               ({k: v for k, v in list(self.core().items())[1:]}, 0o600, 'Missing core'),
               ({**self.core(), 'rl_api_read': 'short'}, 0o600, '24 characters'),
               ({**self.core(), 'rl_answer': 'same-password-for-two-roles!!'}, 0o600, None)]
        bad[-1][0]['rl_ingestion'] = 'same-password-for-two-roles!!'
        for data, mode, message in bad:
            with self.subTest(message=message), self.assertRaises(ProvisioningRejected) as caught:
                load_passwords(self.write(data, mode))
            if message:
                self.assertIn(message, str(caught.exception))


def _core_passwords():
    return {name: uuid4().hex + uuid4().hex for name in ('rl_api_read', 'rl_api_answer', 'rl_governance', 'rl_ingestion', 'rl_answer')}


TENANT = {'organization_name': 'Acme', 'workspace_id': 'ap', 'workspace_name': 'Accounts payable',
          'entra_tenant_id': '11111111-2222-3333-4444-555555555555', 'owner_object_id': '66666666-7777-8888-9999-000000000000',
          'monthly_budget_usd': 25, 'calls_per_minute': 30, 'extraction_model_id': 'in.anthropic.claude-sonnet-5'}


class MigrationSecretTests(unittest.TestCase):
    def test_the_migration_task_refuses_before_connecting(self):
        from unittest import mock
        from ruleledger import aws_runtime
        secret = {'organization_id': 'org', 'database_host': 'db.example.eu-west-1.rds.amazonaws.com'}
        env = {'RULELEDGER_AWS_RUNTIME': '1', 'RULELEDGER_LANE': 'migration', 'RULELEDGER_ORGANIZATION_ID': 'org',
               'RULELEDGER_DATABASE_HOST': secret['database_host'], 'AWS_REGION': 'eu-west-1'}
        cases = [('no role passwords', {'tenant': TENANT}, 'x' * 30, 'Invalid migration secret'),
                 ('a core role missing', {'role_passwords': {'rl_api_read': 'x' * 30}, 'tenant': TENANT}, 'x' * 30, 'Missing core'),
                 ('no tenant', {'role_passwords': _core_passwords()}, 'x' * 30, 'tenant needs'),
                 ('no administrator password', {'role_passwords': _core_passwords(), 'tenant': TENANT}, '', 'administrator password')]
        for name, extra, admin, message in cases:
            run_env = {**env, 'RULELEDGER_RUNTIME_SECRET': json.dumps({**secret, **extra}), 'RULELEDGER_DATABASE_ADMIN_PASSWORD': admin}
            with self.subTest(name), mock.patch.dict(os.environ, run_env), \
                    mock.patch.object(aws_runtime, 'database_url', side_effect=AssertionError('connected')), \
                    self.assertRaisesRegex(RuntimeError, message):
                aws_runtime.migrate()

    def test_tenant_rules(self):
        from ruleledger.tenant_setup import TenantRejected, validate
        self.assertEqual(validate(dict(TENANT)), TENANT)
        for change in ({'owner_object_id': 'not-a-uuid'}, {'workspace_id': 'AP Team'}, {'monthly_budget_usd': True},
                       {'monthly_budget_usd': 0}, {'calls_per_minute': 0}, {'organization_name': ' '}):
            with self.subTest(change=change), self.assertRaises(TenantRejected):
                validate({**TENANT, **change})
        with self.assertRaises(TenantRejected):
            validate({**TENANT, 'surprise': 1})


@unittest.skipUnless(DB, 'RULELEDGER_TEST_DATABASE_URL not set')
class ProvisioningTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        self.admin = psycopg.connect(DB, autocommit=True)
        self.addCleanup(self.admin.close)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.admin.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.admin.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.admin.execute(migration.read_text())
        # Rows of another organization: the fence must hide them from every role.
        self.admin.execute("INSERT INTO organizations VALUES ('a','A'),('b','B')")
        self.admin.execute("INSERT INTO workspaces (organization_id,id,name) VALUES ('a','ap','AP'),('b','ap','AP')")
        self.admin.execute("INSERT INTO principals VALUES ('a','owner',true),('b','owner',true)")
        self.suffix = uuid4().hex[:8]

    def provision(self, kinds):
        from psycopg import sql
        from ruleledger import roles
        urls = {}
        for kind in kinds:
            name, password = f'rl_t{self.suffix}_{kind}', uuid4().hex + uuid4().hex
            roles.apply(self.admin, name, kind, password=password, schema=self.schema)
            self.addCleanup(self._drop, name)
            urls[kind] = self.url(name, password)
        return urls

    def url(self, name, password):
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
        base = {k: v for k, v in conninfo_to_dict(DB).items() if k not in ('user', 'password')}
        return make_conninfo(**base, user=name, password=password, options=f'-csearch_path={self.schema}')

    def _drop(self, name):
        from psycopg import sql
        self.admin.execute(sql.SQL('DROP OWNED BY {}').format(sql.Identifier(name)))
        self.admin.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(name)))

    def test_every_kind_provisions_and_verifies(self):
        from ruleledger import roles
        urls = self.provision(roles.KINDS)
        for kind, url in urls.items():
            with self.subTest(kind=kind):
                evidence = roles.verify(url, kind, organization_id='a')
                self.assertEqual(evidence['start_up_check'], 'passed')
                self.assertGreater(evidence['tables_fenced'], 0)

    def test_verification_needs_no_organization_rows(self):
        """The migration task verifies before the organization is set up on a fresh database."""
        from ruleledger import roles
        for kind, url in self.provision(roles.KINDS).items():
            with self.subTest(kind=kind):
                self.assertEqual(roles.verify(url, kind, organization_id='not-yet-created')['start_up_check'], 'passed')

    def test_the_first_owner_can_sign_in_and_rerunning_changes_nothing(self):
        from ruleledger import tenant_setup
        from ruleledger.api.entra_auth import entra_issuer
        created = tenant_setup.ensure(self.admin, dict(TENANT), organization_id='fresh')
        self.assertEqual({k for k, v in created.items() if not v}, {'budget_changed', 'extraction_model_changed'}, created)
        issuer, subject = entra_issuer(TENANT['entra_tenant_id']), TENANT['owner_object_id']
        row = self.admin.execute("""SELECT m.role, a.active, b.monthly_limit, p.model_id, p.enabled FROM identity_bindings i
            JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(i.organization_id,i.principal_id)
            JOIN organization_admins a ON (a.organization_id,a.principal_id)=(i.organization_id,i.principal_id)
            JOIN inference_budgets b ON b.organization_id=i.organization_id
            JOIN extraction_policies p ON (p.organization_id,p.workspace_id)=(m.organization_id,m.workspace_id)
            WHERE i.organization_id='fresh' AND i.issuer=%s AND i.subject=%s AND i.active""", (issuer, subject)).fetchone()
        self.assertEqual(row, ('owner', True, 25_000_000_000, TENANT['extraction_model_id'], True))
        same = tenant_setup.ensure(self.admin, dict(TENANT), organization_id='fresh')
        self.assertFalse(any(same.values()), same)
        # Names stay as they are; the budget follows the secret.
        again = tenant_setup.ensure(self.admin, {**TENANT, 'monthly_budget_usd': 99, 'calls_per_minute': 5, 'organization_name': 'Renamed'},
                                    organization_id='fresh')
        self.assertEqual({k for k, v in again.items() if v}, {'budget_changed'})
        self.assertEqual(self.admin.execute("SELECT o.name, b.monthly_limit, b.calls_per_minute FROM organizations o "
                                            "JOIN inference_budgets b ON b.organization_id=o.id WHERE o.id='fresh'").fetchone(),
                         ('Acme', 99_000_000_000, 5))
        # A new model provider moves the extraction model; owner, generation and on/off stay (ADR-127).
        before = self.admin.execute("SELECT owner_id, generation, enabled FROM extraction_policies WHERE organization_id='fresh'").fetchone()
        moved = tenant_setup.ensure(self.admin, {**TENANT, 'extraction_model_id': 'claude-sonnet-5-5'}, organization_id='fresh')
        self.assertEqual({k for k, v in moved.items() if v}, {'extraction_model_changed', 'budget_changed'})
        self.assertEqual(self.admin.execute("SELECT owner_id, generation, enabled, model_id FROM extraction_policies "
                                            "WHERE organization_id='fresh'").fetchone(), (*before, 'claude-sonnet-5-5'))

    def test_rerunning_removes_grants_added_by_hand(self):
        from psycopg import sql
        from ruleledger import roles
        url = self.provision(('read',))['read']
        name = f'rl_t{self.suffix}_read'
        self.admin.execute(sql.SQL('GRANT INSERT ON claims TO {}').format(sql.Identifier(name)))
        with self.assertRaisesRegex(RuntimeError, 'can write'):
            roles.verify(url, 'read', organization_id='a')
        roles.apply(self.admin, name, 'read', schema=self.schema)
        roles.verify(url, 'read', organization_id='a')

    def test_the_verifier_catches_a_table_without_a_fence(self):
        from psycopg import sql
        from ruleledger import roles
        url = self.provision(('worker',))['worker']
        self.admin.execute("CREATE TABLE leak_probe (organization_id text)")
        self.admin.execute("INSERT INTO leak_probe VALUES ('b')")
        self.admin.execute(sql.SQL('GRANT SELECT ON leak_probe TO {}').format(sql.Identifier(f'rl_t{self.suffix}_worker')))
        with self.assertRaisesRegex(RuntimeError, 'visible in leak_probe'):
            roles.verify(url, 'worker', organization_id='a')

    def test_the_verifier_refuses_a_privileged_role(self):
        from psycopg import sql
        from ruleledger import roles
        url = self.provision(('governance',))['governance']
        self.admin.execute(sql.SQL('ALTER ROLE {} BYPASSRLS').format(sql.Identifier(f'rl_t{self.suffix}_governance')))
        with self.assertRaisesRegex(RuntimeError, 'privileged role'):
            roles.verify(url, 'governance', organization_id='a')

    def test_provisioning_refuses_a_role_it_cannot_unprivilege(self):
        """RDS has no superuser to strip BYPASSRLS, so provisioning stops rather than leave a privileged role."""
        from psycopg import sql
        from ruleledger import roles
        self.provision(('read',))
        name = f'rl_t{self.suffix}_read'
        self.admin.execute(sql.SQL('ALTER ROLE {} BYPASSRLS').format(sql.Identifier(name)))
        with self.assertRaisesRegex(RuntimeError, 'SUPERUSER or BYPASSRLS'):
            roles.apply(self.admin, name, 'read', schema=self.schema)

    def test_a_failure_part_way_leaves_no_role_behind(self):
        from ruleledger import role_provisioning as rp
        exists = "SELECT 1 FROM pg_roles WHERE rolname='rl_api_read'"
        if self.admin.execute(exists).fetchone():
            self.skipTest('rl_api_read already exists on this server')
        with self.assertRaises(ValueError):  # the second role's password is too short, after the first was created
            rp.provision(self.admin, {'rl_api_read': uuid4().hex + uuid4().hex, 'rl_api_answer': 'short'})
        self.assertIsNone(self.admin.execute(exists).fetchone())

    def test_provision_reports_no_secrets(self):
        evidence_keys = {'role', 'kind', 'start_up_check', 'tables_fenced', 'server_version'}
        from ruleledger import roles
        url = self.provision(('read',))['read']
        self.assertEqual(set(roles.verify(url, 'read', organization_id='a')), evidence_keys)


if __name__ == '__main__':
    unittest.main()
