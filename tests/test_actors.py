"""Who is asking, and may they act here: the one lookup every workspace action goes through before anything else."""

import os
import unittest

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.authorization import IdentityReference
from ruleledger.persistence.publication import PublicationRejected

ANYONE = ('employee', 'reviewer', 'owner')


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class WorkspaceActorTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.issuer = self.db.execute("SELECT issuer FROM identity_bindings WHERE principal_id='priya'").fetchone()[0]
        self.subject = self.db.execute("SELECT subject FROM identity_bindings WHERE principal_id='priya'").fetchone()[0]
        self.role = self.db.execute("SELECT role FROM workspace_memberships WHERE principal_id='priya'").fetchone()[0]

    def find(self, *, roles=ANYONE, workspace='ap', organization='a', issuer=None, subject=None):
        with self.db.transaction(), self.db.cursor() as cur:
            return workspace_actor(cur, (organization, workspace), IdentityReference(issuer or self.issuer, subject or self.subject), roles)

    def refused(self, **kwargs):
        with self.assertRaisesRegex(PublicationRejected, '^Review unavailable$'):
            self.find(**kwargs)

    def test_finds_the_person_only_with_a_listed_role_in_this_workspace(self):
        self.assertEqual(self.find(), 'priya')
        self.assertEqual(self.find(roles=(self.role,)), 'priya')
        self.refused(roles=tuple(r for r in ANYONE if r != self.role))
        self.refused(roles=())
        self.refused(workspace='elsewhere')
        self.refused(organization='b')
        self.refused(issuer='https://other.example')
        self.refused(subject='nobody')

    def test_any_inactive_link_refuses(self):
        for table, column in (('identity_bindings', 'principal_id'), ('principals', 'id'), ('workspace_memberships', 'principal_id')):
            with self.subTest(table):
                self.db.execute(f"UPDATE {table} SET active=false WHERE {column}='priya'")
                self.refused()
                self.db.execute(f"UPDATE {table} SET active=true WHERE {column}='priya'")
                self.assertEqual(self.find(), 'priya')

    def test_membership_cannot_change_until_the_action_commits(self):
        import psycopg
        other = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.addCleanup(other.close)
        path = self.db.execute('SHOW search_path').fetchone()[0]
        other.execute("SELECT set_config('search_path',%s,false),set_config('lock_timeout','200ms',false),set_config('ruleledger.organization_id','a',false)", (path,))
        revoke = "UPDATE workspace_memberships SET active=false WHERE principal_id='priya'"
        with self.db.transaction(), self.db.cursor() as cur:
            workspace_actor(cur, ('a', 'ap'), IdentityReference(self.issuer, self.subject), ANYONE)
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                other.execute(revoke)
        other.execute(revoke)
        self.refused()


if __name__ == '__main__':
    unittest.main()
