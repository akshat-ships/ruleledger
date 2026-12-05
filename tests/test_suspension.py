"""Immediate suspension of one person (M9d): everything off at once, SCIM cannot undo it, lifting restores exactly."""

import os
import unittest

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
OID = '0f0f0f0f-1111-2222-3333-444444444444'


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class SuspensionTests(ChangeFixture, unittest.TestCase):
    def state(self, person):
        db = self.db
        return (db.execute("SELECT active FROM principals WHERE organization_id='a' AND id=%s", (person,)).fetchone()[0],
                db.execute("SELECT count(*) FROM identity_bindings WHERE organization_id='a' AND principal_id=%s AND active", (person,)).fetchone()[0],
                db.execute("SELECT count(*) FROM workspace_memberships WHERE organization_id='a' AND principal_id=%s AND active", (person,)).fetchone()[0])

    def test_suspension_turns_everything_off_and_lifting_restores_exactly_what_was_on(self):
        from ruleledger.persistence.suspension import SuspensionRejected, lift_suspension, suspend_person
        self.db.execute("INSERT INTO workspaces VALUES ('a','hr','HR') ON CONFLICT DO NOTHING")
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','hr','ravi','employee',false)")  # already ended before
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://teams.example','ravi-teams','ravi',true)")
        before = self.state('ravi')
        self.assertEqual(before, (True, 2, 1))
        with self.assertRaises(SuspensionRejected):
            suspend_person(self.db, organization_id='a', principal_id='ravi', actor='admin', reason='')
        result = suspend_person(self.db, organization_id='a', principal_id='ravi', actor='admin', reason='Lost laptop', reference='INC-7')
        self.assertEqual((result['bindings'], result['memberships']), (2, 1))
        self.assertEqual(self.state('ravi'), (False, 0, 0))
        with self.assertRaises(SuspensionRejected):
            suspend_person(self.db, organization_id='a', principal_id='ravi', actor='admin', reason='Again')
        self.assertTrue(lift_suspension(self.db, organization_id='a', principal_id='ravi', actor='admin', reason='Laptop recovered')['restored'])
        self.assertEqual(self.state('ravi'), before)
        self.assertEqual(self.db.execute("SELECT active FROM workspace_memberships WHERE workspace_id='hr' AND principal_id='ravi'").fetchone(), (False,))
        with self.assertRaises(SuspensionRejected):
            lift_suspension(self.db, organization_id='a', principal_id='ravi', actor='admin', reason='Twice')
        actions = [r[0] for r in self.db.execute("SELECT action FROM identity_audit WHERE subject_id='ravi' ORDER BY recorded_at").fetchall()]
        self.assertEqual(actions[-2:], ['person_suspended', 'suspension_lifted'])

    def test_a_sync_from_entra_cannot_reenable_a_suspended_person(self):
        from ruleledger.persistence import provisioning as prov
        from ruleledger.persistence.suspension import lift_suspension, suspend_person
        user = prov.create_user(self.db, organization_id='a', tenant_id=TENANT, body={'userName': 'kiran@contoso.example', 'externalId': OID})
        kiran = self.db.execute('SELECT principal_id FROM scim_users WHERE id=%s', (user['id'],)).fetchone()[0]
        self.assertEqual(self.state(kiran)[:2], (True, 2))  # signed-in identity under both Entra issuers
        suspend_person(self.db, organization_id='a', principal_id=kiran, actor='admin', reason='Account takeover suspected')
        prov.update_user(self.db, organization_id='a', tenant_id=TENANT, user_id=user['id'],
                         operations=[{'op': 'replace', 'path': 'displayName', 'value': 'Kiran D'}])
        prov.update_user(self.db, organization_id='a', tenant_id=TENANT, user_id=user['id'], operations=[{'op': 'replace', 'path': 'active', 'value': True}])
        self.assertEqual(self.state(kiran)[:2], (False, 0))  # Entra still says active; the suspension wins
        self.assertTrue(lift_suspension(self.db, organization_id='a', principal_id=kiran, actor='admin', reason='Cleared')['restored'])
        self.assertEqual(self.state(kiran)[:2], (True, 2))

    def test_lifting_does_not_reenable_someone_entra_has_since_deactivated(self):
        from ruleledger.persistence import provisioning as prov
        from ruleledger.persistence.suspension import lift_suspension, suspend_person
        user = prov.create_user(self.db, organization_id='a', tenant_id=TENANT, body={'userName': 'leaver@contoso.example', 'externalId': OID})
        person = self.db.execute('SELECT principal_id FROM scim_users WHERE id=%s', (user['id'],)).fetchone()[0]
        suspend_person(self.db, organization_id='a', principal_id=person, actor='admin', reason='Leaving today')
        prov.update_user(self.db, organization_id='a', tenant_id=TENANT, user_id=user['id'], operations=[{'op': 'replace', 'path': 'active', 'value': False}])
        self.assertFalse(lift_suspension(self.db, organization_id='a', principal_id=person, actor='admin', reason='Paperwork done')['restored'])
        self.assertEqual(self.state(person), (False, 0, 0))

    def test_the_scim_role_check_refuses_a_role_missing_the_suspensions_grant(self):
        # An existing deployment that upgrades without the new grant must fail clearly, not on every SCIM sync.
        from uuid import uuid4
        from psycopg import sql
        from ruleledger.api.scim_database import DELETE, INSERT, TABLES, UPDATE, check_scim_role
        role = sql.Identifier('ruleledger_scim_' + uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema), role))
            self.db.execute(sql.SQL('GRANT ruleledger_provisioning TO {}').format(role))
            older = [t for t in TABLES if t != 'principal_suspensions']
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in older), role))
            for action, grants in (('INSERT', INSERT), ('UPDATE', UPDATE)):
                for table, columns in grants.items():
                    self.db.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(action), sql.SQL(',').join(sql.Identifier(c) for c in columns),
                                                                                 sql.Identifier(table), role))
            self.db.execute(sql.SQL('GRANT DELETE ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in DELETE), role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            with self.assertRaisesRegex(RuntimeError, 'cannot read a required table'):
                check_scim_role(self.db)
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('GRANT SELECT ON principal_suspensions TO {}').format(role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            check_scim_role(self.db)  # with the grant it is accepted
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))


if __name__ == '__main__':
    unittest.main()
