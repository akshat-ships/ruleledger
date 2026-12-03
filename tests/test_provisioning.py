"""SCIM provisioning from Entra ID against PostgreSQL: the request sequence Entra sends, and the access it produces."""

from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
import unittest

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
OID = '0f0f0f0f-1111-2222-3333-444444444444'
ISSUER = f'https://login.microsoftonline.com/{TENANT}/v2.0'
TOKEN = 'synthetic-scim-secret-token-for-tests'
USER = 'urn:ietf:params:scim:schemas:core:2.0:User'
PATCH = 'urn:ietf:params:scim:api:messages:2.0:PatchOp'


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL') and importlib.util.find_spec('fastapi') and importlib.util.find_spec('jwt'),
                     'PostgreSQL and API dependencies required')
class ProvisioningTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from fastapi.testclient import TestClient
        from ruleledger.api.config import Settings
        from ruleledger.api.entra_auth import TenantKeys
        from ruleledger.api.main import create_app
        settings = Settings('a', ISSUER, 'api', '', 'x', entra_tenant_id=TENANT, entra_scope='access_as_user',
                            scim_token_sha256=hashlib.sha256(TOKEN.encode()).hexdigest(), scim_database_url='x')

        @contextmanager
        def db(_settings, *a, **k):
            yield self.db
        self.http = TestClient(create_app(settings, connection_factory=db, scim_connection_factory=db,
                                          entra_keys=TenantKeys(TENANT, request=lambda *a, **k: None)))

    def scim(self, method, path, body=None, token=TOKEN):
        return self.http.request(method, '/scim/v2' + path, content=json.dumps(body) if body is not None else None,
                                 headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/scim+json'})

    def patch(self, path, *operations):
        return self.scim('PATCH', path, {'schemas': [PATCH], 'Operations': list(operations)})

    def member(self, principal, workspace='ap'):
        row = self.db.execute('SELECT role,active FROM workspace_memberships WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s',
                              ('a', workspace, principal)).fetchone()
        return row if row is None else (row[0] if row[1] else None)

    def can_ask(self, issuer=ISSUER, subject=OID):
        from ruleledger.persistence.answer_jobs import _principal
        from ruleledger.persistence.authorization import IdentityReference
        return _principal(self.db, 'a', 'ap', IdentityReference(issuer, subject)) is not None

    def test_entra_provisioning_sequence_and_the_access_it_grants(self):
        from ruleledger.persistence.provisioning import map_group
        # Entra looks the user up first, then creates them.
        found = self.scim('GET', '/Users?filter=' + 'userName eq "anita.rao@contoso.example"').json()
        self.assertEqual(found['totalResults'], 0)
        created = self.scim('POST', '/Users', {'schemas': [USER], 'userName': 'Anita.Rao@contoso.example', 'externalId': OID, 'active': True,
                                               'displayName': 'Anita Rao', 'name': {'givenName': 'Anita', 'familyName': 'Rao'},
                                               'emails': [{'value': 'anita.rao@contoso.example', 'type': 'work', 'primary': True}],
                                               'urn:ietf:params:scim:schemas:extension:enterprise:2.0:User': {'department': 'AP'}})
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.headers['content-type'], 'application/scim+json')
        user = created.json()
        self.assertEqual((user['userName'], user['externalId'], user['active']), ('Anita.Rao@contoso.example', OID, True))
        uid = user['id']
        principal = self.db.execute('SELECT principal_id FROM scim_users WHERE id=%s', (uid,)).fetchone()[0]
        self.assertEqual(principal, 'anita.rao')  # readable, stable
        bindings = set(self.db.execute('SELECT issuer,active FROM identity_bindings WHERE subject=%s', (OID,)).fetchall())
        self.assertEqual(bindings, {(ISSUER, True), (f'urn:ruleledger:teams:{TENANT}', True)})  # web, agents and Teams
        contacts = dict(self.db.execute('SELECT channel,address FROM principal_contacts WHERE principal_id=%s AND active', (principal,)).fetchall())
        self.assertEqual(contacts, {'email': 'anita.rao@contoso.example', 'teams': OID})
        self.assertEqual(self.scim('GET', '/Users?filter=userName eq "anita.rao@contoso.example"').json()['totalResults'], 1)  # case-insensitive
        duplicate = self.scim('POST', '/Users', {'schemas': [USER], 'userName': 'ANITA.RAO@contoso.example'})
        self.assertEqual((duplicate.status_code, duplicate.json()['scimType']), (409, 'uniqueness'))
        self.assertNotIn('ANITA', duplicate.text)  # errors never echo submitted values
        self.assertFalse(self.can_ask())  # provisioned, but no workspace role yet

        # Groups decide roles; the highest mapped role wins.
        owners = self.scim('POST', '/Groups', {'schemas': ['urn:ietf:params:scim:schemas:core:2.0:Group'], 'displayName': 'AP Owners',
                                               'members': [{'value': uid}]}).json()
        team = self.scim('POST', '/Groups', {'displayName': 'AP Team', 'members': [{'value': uid}]}).json()
        map_group(self.db, organization_id='a', tenant_id=TENANT, workspace_id='ap', group_name='ap team', role='employee', actor='owner')
        self.assertEqual(self.member(principal), 'employee')
        map_group(self.db, organization_id='a', tenant_id=TENANT, workspace_id='ap', group_name='AP Owners', role='owner', actor='owner')
        self.assertEqual(self.member(principal), 'owner')
        self.assertTrue(self.can_ask())
        self.assertEqual(self.patch(f"/Groups/{owners['id']}", {'op': 'Remove', 'path': f'members[value eq "{uid}"]'}).status_code, 204)
        self.assertEqual(self.member(principal), 'employee')
        self.patch(f"/Groups/{owners['id']}", {'op': 'Add', 'path': 'members', 'value': [{'value': uid}]})
        self.assertEqual(self.member(principal), 'owner')
        self.assertEqual(self.member('priya'), 'reviewer')  # people managed by hand are untouched
        listed = self.scim('GET', '/Groups?filter=displayName eq "AP Owners"&excludedAttributes=members').json()
        self.assertEqual((listed['totalResults'], 'members' in listed['Resources'][0]), (1, False))

        # Entra disables the account: access stops at once, everywhere.
        disabled = self.patch(f'/Users/{uid}', {'op': 'Replace', 'path': 'active', 'value': 'False'})
        self.assertEqual(disabled.json()['active'], False)
        self.assertFalse(self.can_ask())
        self.assertFalse(self.can_ask(f'urn:ruleledger:teams:{TENANT}'))
        self.assertEqual(self.db.execute('SELECT active FROM principals WHERE id=%s', (principal,)).fetchone(), (False,))
        self.patch(f'/Users/{uid}', {'op': 'replace', 'value': {'active': True, 'displayName': 'Anita R.'}},
                   {'op': 'replace', 'path': 'emails[type eq "work"].value', 'value': 'anita.r@contoso.example'},
                   {'op': 'add', 'path': 'title', 'value': 'AP Lead'})  # attributes Ruleledger does not keep are ignored
        self.assertTrue(self.can_ask())
        self.assertEqual(self.db.execute("SELECT address FROM principal_contacts WHERE principal_id=%s AND channel='email'", (principal,)).fetchone(),
                         ('anita.r@contoso.example',))
        bad = self.patch(f'/Users/{uid}', {'op': 'move', 'path': 'active', 'value': True})
        self.assertEqual((bad.status_code, bad.json()['scimType']), (400, 'invalidSyntax'))

        # Deleting in Entra retires the person; re-creating revives the same principal.
        self.assertEqual(self.scim('DELETE', f'/Users/{uid}').status_code, 204)
        self.assertEqual(self.scim('GET', f'/Users/{uid}').status_code, 404)
        self.assertIsNone(self.member(principal))
        self.assertFalse(self.can_ask())
        self.assertEqual(self.db.execute('SELECT count(*) FROM principals WHERE id=%s', (principal,)).fetchone(), (1,))  # never deleted
        again = self.scim('POST', '/Users', {'schemas': [USER], 'userName': 'anita.rao@contoso.example', 'externalId': OID, 'active': True}).json()
        self.assertEqual(again['id'], uid)
        self.assertEqual(self.db.execute('SELECT principal_id FROM scim_users WHERE id=%s', (uid,)).fetchone(), (principal,))
        self.assertIsNone(self.member(principal))  # group memberships do not come back by themselves
        self.patch(f"/Groups/{team['id']}", {'op': 'add', 'path': 'members', 'value': [{'value': uid}]})
        self.assertEqual(self.member(principal), 'employee')

        # Removing a mapping or a group takes the role away.
        map_group(self.db, organization_id='a', tenant_id=TENANT, workspace_id='ap', group_name='AP Team', role='employee', actor='owner', active=False)
        self.assertIsNone(self.member(principal))
        map_group(self.db, organization_id='a', tenant_id=TENANT, workspace_id='ap', group_name='AP Team', role='reviewer', actor='owner')
        self.assertEqual(self.member(principal), 'reviewer')
        self.assertEqual(self.scim('DELETE', f"/Groups/{team['id']}").status_code, 204)
        self.assertIsNone(self.member(principal))

        actions = {r[0] for r in self.db.execute('SELECT action FROM identity_audit').fetchall()}
        self.assertTrue({'user_created', 'user_updated', 'user_deleted', 'user_restored', 'group_created', 'group_updated', 'group_deleted',
                         'group_role_mapped', 'group_role_unmapped', 'membership_granted', 'membership_removed'} <= actions)

    def test_protocol_edges(self):
        unauthorised = self.scim('GET', '/Users', token='wrong')
        self.assertEqual((unauthorised.status_code, unauthorised.json()['schemas']), (401, ['urn:ietf:params:scim:api:messages:2.0:Error']))
        self.assertEqual(self.scim('GET', '/Users?filter=emails co "x"').json()['scimType'], 'invalidFilter')
        self.assertEqual(self.scim('POST', '/Users', {'userName': 'x@contoso.example', 'externalId': 'not-a-guid'}).status_code, 400)
        self.assertEqual(self.scim('PATCH', '/Users/nobody', {'schemas': [PATCH], 'Operations': [{'op': 'replace', 'path': 'active', 'value': False}]}).status_code, 404)
        self.assertEqual(self.scim('PATCH', '/Users/nobody', {'Operations': []}).status_code, 400)  # PatchOp schema required
        for n in range(3):
            self.scim('POST', '/Users', {'userName': f'user{n}@contoso.example'})
        page = self.scim('GET', '/Users?startIndex=2&count=1').json()
        self.assertEqual((page['totalResults'], page['startIndex'], page['itemsPerPage']), (3, 2, 1))
        self.assertTrue(self.scim('GET', '/ServiceProviderConfig').json()['patch']['supported'])
        self.assertEqual(self.scim('POST', '/Groups', {'displayName': 'G', 'members': [{'value': 'not-a-user'}]}).status_code, 400)
        # Two people with the same name before the @ get distinct principals.
        self.scim('POST', '/Users', {'userName': 'user0@fabrikam.example'})
        self.assertEqual(self.db.execute("SELECT principal_id FROM scim_users WHERE user_name='user0@fabrikam.example'").fetchone(), ('user0-2',))


if __name__ == '__main__':
    unittest.main()
