"""People from Microsoft Entra by directory sync (M37): Graph parsing offline, the sync against PostgreSQL, the API."""

from contextlib import contextmanager
import importlib.util
import json
import os
import unittest

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
ISSUER = f'https://login.microsoftonline.com/{TENANT}/v2.0'
APP = '11111111-2222-3333-4444-555555555555'
OWNER_OID = '0f0f0f0f-1111-2222-3333-444444444444'
GROUP = '99999999-8888-7777-6666-555555555555'


def oid(n):
    return f'00000000-0000-0000-0000-{n:012d}'


def graph_user(n, name, department=None, manager=None, enabled=True, kind='Member', upn=None):
    item = {'id': oid(n), 'displayName': name, 'givenName': name.split()[0], 'surname': name.split()[-1],
            'mail': f'{name.split()[0].lower()}@contoso.example', 'userPrincipalName': upn or f'{name.split()[0].lower()}@contoso.example',
            'department': department, 'jobTitle': 'Analyst', 'accountEnabled': enabled, 'userType': kind}
    if manager:
        item['manager'] = {'@odata.type': '#microsoft.graph.user', 'id': oid(manager)}
    return item


class FakeGraph:
    """Answers the Graph requests EntraDirectory makes, from in-memory pages; records the URLs."""

    def __init__(self, pages, groups=None, status=200):
        self.pages, self.groups, self.status, self.urls = pages, groups or {}, status, []

    def __call__(self, method, url, *, headers, body=None, max_bytes):
        from ruleledger.ingestion.microsoft_transport import HttpResult
        self.urls.append(url)
        if url.startswith('https://login.microsoftonline.com/'):
            return HttpResult(200, json.dumps({'access_token': 'synthetic.token', 'expires_in': 3600, 'token_type': 'Bearer'}).encode())
        if self.status != 200:
            return HttpResult(self.status)
        if '/v1.0/users?' in url:
            return HttpResult(200, json.dumps(self.pages[0]).encode())
        if '/v1.0/users/page2' in url:
            return HttpResult(200, json.dumps(self.pages[1]).encode())
        for group_id, (name, members) in self.groups.items():
            if f'/v1.0/groups/{group_id}/transitiveMembers' in url:
                return HttpResult(200, json.dumps({'value': [{'id': oid(m)} for m in members]}).encode())
            if f'/v1.0/groups/{group_id}?' in url:
                return HttpResult(200, json.dumps({'id': group_id, 'displayName': name}).encode())
        if '/v1.0/groups?' in url:
            return HttpResult(200, json.dumps({'value': [{'id': g, 'displayName': n} for g, (n, _) in self.groups.items()]}).encode())
        return HttpResult(404)


def directory(graph):
    from ruleledger.ingestion.entra_directory import EntraDirectory
    from ruleledger.ingestion.microsoft_transport import EntraApplicationToken
    token = EntraApplicationToken(tenant_id=TENANT, client_id=APP, secret_provider=lambda: 'synthetic-secret', enabled=True, request=graph)
    return EntraDirectory(tenant_id=TENANT, token_source=token, enabled=True, request=graph)


class GraphParsingTests(unittest.TestCase):
    def test_reads_members_with_managers_and_leaves_guests_out(self):
        page2 = 'https://graph.microsoft.com/v1.0/users/page2'
        graph = FakeGraph([{'value': [graph_user(1, 'Anita Rao', 'Finance'), graph_user(2, 'Guest Person', kind='Guest'),
                                      graph_user(3, 'Ext User', upn='ext_contoso#EXT#@x.example')], '@odata.nextLink': page2},
                           {'value': [graph_user(4, 'Ravi Kumar', 'Finance', manager=1, enabled=False), {'id': 'not-a-guid'}]}])
        # The continuation must stay on /v1.0/users: this one does not, so the read is refused.
        with self.assertRaises(Exception):
            directory(graph).users()
        graph.pages[0]['@odata.nextLink'] = 'https://graph.microsoft.com/v1.0/users?$skiptoken=x'
        graph.pages[1]['@odata.nextLink'] = None
        graph.pages = [graph.pages[0]]  # same path continuation answered by the first page again
        graph.pages[0] = {'value': graph.pages[0]['value'] + [graph_user(4, 'Ravi Kumar', 'Finance', manager=1, enabled=False)]}
        people = {p.display_name: p for p in directory(graph).users()}
        self.assertEqual(set(people), {'Anita Rao', 'Ravi Kumar'})
        self.assertEqual((people['Ravi Kumar'].manager_id, people['Ravi Kumar'].enabled, people['Ravi Kumar'].department), (oid(1), False, 'Finance'))
        self.assertIn('$expand=manager', graph.urls[1])

    def test_a_refusal_says_which_permission_is_missing(self):
        from ruleledger.ingestion.entra_directory import DirectoryUnavailable
        with self.assertRaises(DirectoryUnavailable) as raised:
            directory(FakeGraph([], status=403)).users()
        self.assertIn('User.Read.All', str(raised.exception))

    def test_group_search_escapes_the_text(self):
        graph = FakeGraph([], groups={GROUP: ('AP reviewers', [])})
        found = directory(graph).search_groups("O'Brien team")
        self.assertEqual(found[0]['name'], 'AP reviewers')
        self.assertIn("startswith(displayName,'O%27%27Brien%20team')", graph.urls[-1])


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL') and importlib.util.find_spec('fastapi') and importlib.util.find_spec('jwt'),
                     'PostgreSQL and API dependencies required')
class DirectorySyncTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # The deployment's first owner: a principal bound to their Entra object ID, no directory record yet.
        self.db.execute("INSERT INTO principals VALUES ('a','entra-owner',true)")
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap','entra-owner','owner',true)")
        self.db.execute('INSERT INTO identity_bindings VALUES (%s,%s,%s,%s,true)', ('a', ISSUER, OWNER_OID, 'entra-owner'))
        self.db.execute("INSERT INTO organization_admins (organization_id,principal_id,granted_by) VALUES ('a','entra-owner','deployment')")
        self.users = [dict(id=OWNER_OID, displayName='Akshat Jain', givenName='Akshat', surname='Jain', mail='akshat@contoso.example',
                           userPrincipalName='akshat@contoso.example', department='Finance', jobTitle='Process owner', accountEnabled=True,
                           userType='Member'),
                      graph_user(1, 'Anita Rao', 'Finance', manager=2), graph_user(2, 'Rahul Mehta', 'Finance'),
                      graph_user(3, 'Neha Kapoor', None, manager=2)]
        self.groups = {GROUP: ('AP reviewers', [1])}

    def sync(self, users=None, groups=None, trigger='admin'):
        from ruleledger.persistence.directory_sync import sync_directory
        graph = FakeGraph([{'value': users if users is not None else self.users}], groups=groups if groups is not None else self.groups)
        return sync_directory(self.db, organization_id='a', tenant_id=TENANT, directory=directory(graph), trigger=trigger, actor='entra-owner')

    def person(self, name):
        return self.db.execute('''SELECT principal_id,department,job_title,active,deleted_at IS NOT NULL,
                (SELECT m.display_name FROM scim_users m WHERE m.organization_id=u.organization_id AND m.id=u.manager_user_id)
            FROM scim_users u WHERE organization_id='a' AND display_name=%s''', (name,)).fetchone()

    def test_people_departments_and_managers_arrive_and_the_owner_keeps_their_principal(self):
        result = self.sync()
        self.assertEqual((result['seen'], result['added'], result['retired']), (4, 4, 0))
        owner = self.person('Akshat Jain')
        self.assertEqual(owner[:4], ('entra-owner', 'Finance', 'Process owner', True))
        self.assertEqual(self.person('Anita Rao')[5], 'Rahul Mehta')
        self.assertEqual(self.person('Anita Rao')[0], 'anita')
        # Sign-in works for a synced person: bound to their object ID under the Entra issuer.
        self.assertEqual(self.db.execute('SELECT principal_id FROM identity_bindings WHERE organization_id=%s AND issuer=%s AND subject=%s',
                                         ('a', ISSUER, oid(1))).fetchone()[0], 'anita')
        # A second sync with nothing changed writes nothing.
        again = self.sync()
        self.assertEqual((again['added'], again['updated'], again['retired']), (0, 0, 0))

    def test_group_roles_follow_the_directory_and_leavers_lose_access(self):
        from ruleledger.persistence.provisioning import map_group
        self.db.execute("INSERT INTO directory_groups (organization_id,entra_group_id,display_name,set_by) VALUES ('a',%s,'AP reviewers','entra-owner')",
                        (GROUP,))
        self.sync()
        map_group(self.db, organization_id='a', tenant_id=TENANT, workspace_id='ap', group_name='AP reviewers', role='reviewer', actor='entra-owner')
        role = lambda p: self.db.execute("SELECT role FROM workspace_memberships WHERE organization_id='a' AND principal_id=%s AND active", (p,)).fetchone()
        self.assertEqual(role('anita'), ('reviewer',))
        self.assertIsNone(role('rahul'))
        # Rahul joins the group, Anita leaves the company, Neha's account is disabled.
        users = [u for u in self.users if u['id'] != oid(1)]
        users[-1] = graph_user(3, 'Neha Kapoor', None, manager=2, enabled=False)
        result = self.sync(users=users, groups={GROUP: ('AP reviewers', [2])})
        self.assertEqual(result['retired'], 1)
        self.assertEqual(role('rahul'), ('reviewer',))
        self.assertIsNone(role('anita'))
        self.assertTrue(self.person('Anita Rao')[4])  # retired, not deleted
        self.assertFalse(self.db.execute("SELECT active FROM principals WHERE organization_id='a' AND id='neha'").fetchone()[0])
        # She comes back: the same person, history kept.
        self.sync(users=self.users, groups={GROUP: ('AP reviewers', [2])})
        self.assertEqual(self.person('Anita Rao')[:5], ('anita', 'Finance', 'Analyst', True, False))

    def test_a_sync_that_would_remove_most_people_stops_and_is_recorded(self):
        from ruleledger.ingestion.entra_directory import DirectoryUnavailable
        many = self.users + [graph_user(10 + n, f'Person{n} Test', 'Ops') for n in range(20)]
        self.sync(users=many)
        with self.assertRaises(DirectoryUnavailable):
            self.sync(users=self.users[:2])
        last = self.db.execute("SELECT status,error FROM directory_sync_runs WHERE organization_id='a' ORDER BY started_at DESC LIMIT 1").fetchone()
        self.assertEqual(last[0], 'failed')
        self.assertIn('would remove', last[1])
        self.assertTrue(self.person('Person5 Test')[3])  # nobody lost access

    def test_people_scim_manages_are_left_to_scim(self):
        self.db.execute("INSERT INTO principals VALUES ('a','anita-scim',true)")
        self.db.execute('''INSERT INTO scim_users (organization_id,id,principal_id,user_name,external_id,display_name,source)
            VALUES ('a','scim-1','anita-scim','anita@contoso.example',%s,'Anita (SCIM)','scim')''', (oid(1),))
        self.sync()
        row = self.db.execute("SELECT display_name,source FROM scim_users WHERE organization_id='a' AND id='scim-1'").fetchone()
        self.assertEqual(row, ('Anita (SCIM)', 'scim'))

    def api(self, graph=None):
        """The directory routes on their own app, signed in as whoever `self.caller` names."""
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from ruleledger.api.config import Settings
        from ruleledger.api.directory import directory_router
        from ruleledger.persistence.authorization import IdentityReference
        settings = Settings('a', ISSUER, 'api', '', 'x', entra_tenant_id=TENANT, entra_scope='access_as_user', scim_database_url='x',
                            administration_database_url='x', directory_client_id=APP, directory_client_secret='synthetic-secret')

        @contextmanager
        def db(_settings, *a, **k):
            yield self.db
        self.caller = IdentityReference(ISSUER, OWNER_OID)
        app = FastAPI()
        app.include_router(directory_router(settings, lambda: self.caller, db, db,
                                            lambda: directory(graph or FakeGraph([{'value': self.users}], groups=self.groups))))
        return TestClient(app)

    def test_administrators_sync_see_health_and_search_people(self):
        from ruleledger.persistence.authorization import IdentityReference
        client = self.api()
        synced = client.post('/v1/admin/directory/sync')
        self.assertEqual(synced.status_code, 200, synced.text)
        self.assertEqual(synced.json()['added'], 4)
        status = client.get('/v1/admin/directory').json()
        self.assertTrue(status['configured'])
        self.assertEqual(status['runs'][0]['status'], 'succeeded')
        self.assertEqual(status['health'], {'no_department': 1, 'no_manager': 2, 'no_email': 0})
        self.assertEqual(status['departments'], [{'name': 'Finance', 'people': 3}])
        found = client.get('/v1/admin/directory/people', params={'q': 'ani'}).json()
        self.assertEqual([p['name'] for p in found['people']], ['Anita Rao'])
        self.assertEqual(found['people'][0]['manager'], 'Rahul Mehta')
        nobody = client.get('/v1/admin/directory/people', params={'department': ''}).json()
        self.assertEqual([p['name'] for p in nobody['people']], ['Neha Kapoor'])
        groups = client.get('/v1/admin/directory/groups/search', params={'q': 'AP'}).json()['groups']
        self.assertEqual(groups[0]['id'], GROUP)
        added = client.put('/v1/admin/directory/groups', json={'entra_group_id': GROUP, 'name': 'AP reviewers'})
        self.assertEqual(added.status_code, 200, added.text)
        client.post('/v1/admin/directory/sync')
        self.assertEqual(client.get('/v1/admin/directory').json()['groups'][0]['members'], 1)
        # Someone who is not an administrator is refused.
        self.caller = IdentityReference('https://id.example', 'ravi')
        self.assertEqual(client.post('/v1/admin/directory/sync').status_code, 403)
        self.assertEqual(client.get('/v1/admin/directory').status_code, 403)

    def test_a_refused_permission_is_reported_and_recorded(self):
        client = self.api(graph=FakeGraph([], status=403))
        response = client.post('/v1/admin/directory/sync')
        self.assertEqual(response.status_code, 502)
        self.assertIn('User.Read.All', response.json()['detail'])
        self.assertEqual(client.get('/v1/admin/directory').json()['runs'][0]['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
