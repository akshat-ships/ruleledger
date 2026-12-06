"""Shared mailboxes and SharePoint libraries for whole teams (M24): the members of one Entra group read them,
checked with the app's own token (fake Graph, no network)."""

import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.ingestion.connector_contract import AccessRevoked, ConnectorRejected, ConnectorThrottled
from ruleledger.ingestion.group_access import GroupMembers, group_adapter
from ruleledger.ingestion.microsoft_transport import HttpResult
from ruleledger.ingestion.teams_membership import entra_issuer

TENANT, OTHER = '44444444-4444-4444-8444-444444444444', '55555555-5555-4555-8555-555555555555'
GROUP, ELSEWHERE = '66666666-6666-4666-8666-666666666666', '77777777-7777-4777-8777-777777777777'
MBX = '88888888-8888-4888-8888-888888888888'
DRIVE = 'b!AbCdEf123'
G = 'https://graph.microsoft.com/v1.0'
GR = f'{G}/groups/{GROUP}'
MAIL = f'{G}/users/{MBX}'
DR = f'{G}/drives/{DRIVE}'
PRIYA, RAVI, MEENA = (str(uuid4()) for _ in range(3))
MIME = b'From: rohan@northwind.com\r\nSubject: New tolerance\r\nAuthentication-Results: mx; dmarc=pass\r\n\r\nFrom 1 Jan the price tolerance is 3%.\r\n'
DOC = b'%PDF-1.4 synthetic\n'


class Token:
    tenant_id = TENANT

    def token(self):
        return 'app-token'


class Graph:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, url, *, headers, body=None, max_bytes):
        self.calls.append(url)
        assert headers['Authorization'] == 'Bearer app-token'
        value = self.routes.get(url)
        if isinstance(value, int):
            return HttpResult(value, b'', retry_after=7 if value == 429 else None)
        if value is None:
            return HttpResult(404)
        if isinstance(value, bytes):
            return HttpResult(200, value)
        return HttpResult(200, json.dumps(value).encode())


def user(oid):
    return {'@odata.type': '#microsoft.graph.user', 'id': oid}


def routes(**extra):
    item = {'id': 'F1', 'eTag': '"e1"', 'size': len(DOC), 'file': {'mimeType': 'application/pdf'}, 'parentReference': {'driveId': DRIVE}}
    return {
        f'{GR}?$select=id,displayName': {'id': GROUP, 'displayName': 'AP Team'},
        f'{GR}/transitiveMembers/microsoft.graph.user?$select=id': {'value': [user(PRIYA), user(RAVI), {'@odata.type': '#microsoft.graph.device', 'id': MEENA}],
                                                                   '@odata.nextLink': f'{GR}/transitiveMembers/microsoft.graph.user?$skiptoken=2'},
        f'{GR}/transitiveMembers/microsoft.graph.user?$skiptoken=2': {'value': [user(MEENA), user('not-a-guid')]},
        f'{MAIL}/mailFolders/INBOX1/messages/delta?$select=id,changeKey,parentFolderId': {'value': [{'id': 'M1'}],
                                                                                           '@odata.deltaLink': f'{MAIL}/mailFolders/INBOX1/messages/delta?$deltatoken=x'},
        f'{MAIL}/messages/M1?$select=id,changeKey,parentFolderId': {'id': 'M1', 'changeKey': 'ck1', 'parentFolderId': 'INBOX1'},
        f'{MAIL}/messages/M1/$value': MIME,
        f'{DR}?$select=id,driveType,owner': {'id': DRIVE, 'driveType': 'documentLibrary', 'owner': {'group': {'id': GROUP, 'displayName': 'AP Team'}}},
        f'{DR}/root/delta?$top=5': {'value': [{'id': 'F1'}], '@odata.deltaLink': f'{DR}/root/delta?token=x'},
        f'{DR}/items/F1': item,
        f'{DR}/items/F1/content': DOC,
        f'{DR}/items/F1/permissions': {'value': [{'id': 'p1', 'roles': ['write'], 'inheritedFrom': {'driveId': DRIVE, 'id': 'root'},
                                                  'grantedToV2': {'siteGroup': {'displayName': 'AP Team Members'}}}]},
        **extra,
    }


def mailbox(graph):
    return group_adapter('microsoft-mailbox', f'{MBX}!!INBOX1', tenant_id=TENANT, group_id=GROUP, token_source=Token(), request=graph)


def library(graph):
    return group_adapter('microsoft-drive', DRIVE, tenant_id=TENANT, group_id=GROUP, token_source=Token(), request=graph,
                         download_hosts=frozenset({'contoso.sharepoint.com'}))


class GroupAccessTests(unittest.TestCase):
    def test_group_members_across_pages_users_only(self):
        members = GroupMembers(tenant_id=TENANT, group_id=GROUP, token_source=Token(), enabled=True, request=Graph(routes()))
        self.assertEqual(members.members(), tuple(sorted((PRIYA, RAVI, MEENA))))
        self.assertEqual(members.identity_issuer, entra_issuer(TENANT))

    def test_membership_errors_escapes_and_tenant(self):
        def members(graph):
            return GroupMembers(tenant_id=TENANT, group_id=GROUP, token_source=Token(), enabled=True, request=graph).members()
        with self.assertRaises(AccessRevoked):
            members(Graph(routes(**{f'{GR}/transitiveMembers/microsoft.graph.user?$select=id': 403})))
        with self.assertRaises(ConnectorThrottled):
            members(Graph(routes(**{f'{GR}/transitiveMembers/microsoft.graph.user?$select=id': 429})))
        escape = {f'{GR}/transitiveMembers/microsoft.graph.user?$select=id': {'value': [user(PRIYA)],
                                                                            '@odata.nextLink': f'{G}/groups/{ELSEWHERE}/transitiveMembers/microsoft.graph.user'}}
        with self.assertRaises(ConnectorRejected):
            members(Graph(routes(**escape)))

        class Elsewhere(Token):
            tenant_id = OTHER
        with self.assertRaises(ConnectorRejected):
            GroupMembers(tenant_id=TENANT, group_id=GROUP, token_source=Elsewhere(), enabled=True)

    def test_mailbox_messages_go_to_every_group_member(self):
        adapter = mailbox(Graph(routes()))
        (message,) = adapter.fetch_page(None).resources
        self.assertEqual((message.status, message.subjects), ('active', tuple(sorted((PRIYA, RAVI, MEENA)))))
        self.assertIn(b'dmarc=pass', message.payload)
        empty = mailbox(Graph(routes(**{f'{GR}/transitiveMembers/microsoft.graph.user?$select=id': {'value': []}})))
        self.assertEqual(empty.fetch_page(None).resources[0].status, 'access_revoked')

    def test_library_files_that_inherit_go_to_group_members(self):
        (doc,) = library(Graph(routes())).fetch_page(None).resources
        self.assertEqual((doc.status, doc.subjects, doc.payload), ('active', tuple(sorted((PRIYA, RAVI, MEENA))), DOC))

    def test_files_with_unique_permissions_are_withheld(self):
        unique = {f'{DR}/items/F1/permissions': {'value': [{'id': 'p2', 'roles': ['read'], 'grantedToV2': {'user': {'id': PRIYA}}}]}}
        self.assertEqual(library(Graph(routes(**unique))).fetch_page(None).resources[0].status, 'access_revoked')
        paged = {f'{DR}/items/F1/permissions': {'value': [{'id': 'p1', 'inheritedFrom': {'id': 'root'}}], '@odata.nextLink': f'{DR}/x'}}
        self.assertEqual(library(Graph(routes(**paged))).fetch_page(None).resources[0].status, 'access_revoked')

    def test_a_library_must_be_owned_by_the_readers_group(self):
        other = {f'{DR}?$select=id,driveType,owner': {'id': DRIVE, 'driveType': 'documentLibrary', 'owner': {'group': {'id': ELSEWHERE}}}}
        with self.assertRaisesRegex(ConnectorRejected, 'not owned by the readers group'):
            library(Graph(routes(**other))).fetch_page(None)
        personal = {f'{DR}?$select=id,driveType,owner': {'id': DRIVE, 'driveType': 'business', 'owner': {'user': {'id': PRIYA}}}}
        with self.assertRaisesRegex(ConnectorRejected, 'document library'):
            library(Graph(routes(**personal))).fetch_page(None)

    def test_only_mailboxes_and_libraries(self):
        with self.assertRaises(ConnectorRejected):
            group_adapter('microsoft-teams-transcripts', MBX, tenant_id=TENANT, group_id=GROUP, token_source=Token())


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class GroupActivationTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        from ruleledger.persistence.authorization import IdentityReference
        self.db = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'], autocommit=True)
        self.schema = 'ruleledger_test_' + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((Path(__file__).resolve().parents[1] / 'backend/migrations').glob('*.sql')):
            self.db.execute(migration.read_text())
        self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
        self.db.execute("INSERT INTO organizations VALUES ('a','A')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','ap','AP')")
        issuer = entra_issuer(TENANT)
        for principal, role, subject in (('owner', 'owner', str(uuid4())), ('admin', 'owner', str(uuid4())),
                                         ('priya', 'employee', PRIYA), ('ravi', 'employee', RAVI)):
            self.db.execute("INSERT INTO principals VALUES ('a',%s,true)", (principal,))
            self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,%s,true)", (principal, role))
            self.db.execute("INSERT INTO identity_bindings VALUES ('a',%s,%s,%s,true)", (issuer, subject, principal))
        self.owner = dict(organization_id='a', workspace_id='ap', identity=IdentityReference(issuer, self.db.execute(
            "SELECT subject FROM identity_bindings WHERE principal_id='owner'").fetchone()[0]))
        from ruleledger.admin import grant_admin
        grant_admin(self.db, organization_id='a', principal_id='admin', actor='operator')

    def requested(self, provider, collection):
        from ruleledger.persistence.connections import request_connection
        request = request_connection(self.db, **self.owner, provider=provider, label='AP changes', collection_id=collection, authorized=True)['request_id']
        self.db.execute("INSERT INTO connector_admin_reviews (organization_id,workspace_id,request_id,reviewed_by,approved) VALUES ('a','ap',%s,'admin',true)",
                        (request,))
        return request

    def activate(self, request, graph, group=GROUP, statement='AP Team has Full Access to ap-changes@', actor='admin'):
        from unittest.mock import patch
        from ruleledger.persistence import group_activation
        real = group_activation.group_adapter
        with patch.object(group_activation, 'group_adapter', lambda p, c, **kw: real(p, c, **{**kw, 'request': graph})):
            return group_activation.activate_group_connection(self.db, organization_id='a', workspace_id='ap', request_id=request, tenant_id=TENANT,
                                                              group_id=group, token_source=Token(), actor=actor, statement=statement,
                                                              download_hosts=frozenset({'contoso.sharepoint.com'}))

    def test_mailbox_activation_sync_and_leavers(self):
        from contextlib import nullcontext
        from ruleledger.persistence.connector_scheduler import tick
        from ruleledger.persistence.group_activation import GroupAccessFactory
        graph = Graph(routes())
        request = self.requested('microsoft-mailbox', f'{MBX}!!INBOX1')
        with self.assertRaisesRegex(ConnectorRejected, 'State why'):
            self.activate(request, graph, statement='ok')
        with self.assertRaisesRegex(ConnectorRejected, 'organization administrator'):
            self.activate(request, graph, actor='owner')  # a workspace owner is not enough
        result = self.activate(request, graph)
        self.assertEqual((result['group_name'], result['members']), ('AP Team', 3))
        self.assertEqual(self.activate(request, graph)['connection_id'], result['connection_id'])  # idempotent
        with self.assertRaises(ConnectorRejected):
            self.activate(request, graph, group=ELSEWHERE)  # an existing activation keeps its group
        self.assertEqual(self.db.execute('SELECT readers_group_id::text,broker_registration_id FROM connector_activations').fetchone(), (GROUP, None))
        audit = self.db.execute("SELECT actor_id,details->>'statement' FROM governance_audit WHERE action='connection_activated_for_group'").fetchone()
        self.assertEqual(audit, ('admin', 'AP Team has Full Access to ap-changes@'))
        from ruleledger.persistence.connections import list_connections
        (listed,) = list_connections(self.db, **self.owner)
        self.assertEqual(listed['readers'], 'Members of AP Team')
        factory = GroupAccessFactory(organization_id='a', connection_factory=lambda: nullcontext(self.db), app_token_for_tenant=lambda t: Token(),
                                     enabled=True, request=graph)
        self.db.execute("UPDATE connector_schedules SET next_refresh_at=now()+interval '1 hour'")
        self.assertTrue(tick(self.db, 'a', adapter_factory=factory))
        grants = {r[0] for r in self.db.execute('SELECT principal_id FROM revision_access_grants WHERE revoked_at IS NULL')}
        self.assertEqual(grants, {'priya', 'ravi'})  # Meena is in the group but not a Ruleledger person
        graph.routes[f'{GR}/transitiveMembers/microsoft.graph.user?$select=id'] = {'value': [user(PRIYA)]}
        self.db.execute("UPDATE connector_resources SET observed_at=now()-interval '10 minutes'")
        self.db.execute("UPDATE connector_schedules SET next_refresh_at=now()-interval '1 minute',next_sync_at=now()+interval '1 hour'")
        self.assertTrue(tick(self.db, 'a', adapter_factory=factory))
        grants = {r[0] for r in self.db.execute('SELECT principal_id FROM revision_access_grants WHERE revoked_at IS NULL')}
        self.assertEqual(grants, {'priya'})

    def test_library_activation_checks_ownership_and_nothing_is_created_on_failure(self):
        request = self.requested('microsoft-drive', DRIVE)
        with self.assertRaisesRegex(ConnectorRejected, 'not owned'):
            self.activate(request, Graph(routes(**{f'{DR}?$select=id,driveType,owner': {'id': DRIVE, 'driveType': 'documentLibrary',
                                                                                         'owner': {'group': {'id': ELSEWHERE}}}})))
        with self.assertRaisesRegex(ConnectorRejected, 'no members'):
            self.activate(request, Graph(routes(**{f'{GR}/transitiveMembers/microsoft.graph.user?$select=id': {'value': []}})))
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_connections').fetchone()[0], 0)
        self.assertEqual(self.activate(request, Graph(routes()))['members'], 3)

    def test_the_schema_requires_exactly_one_way_of_proving_access(self):
        import psycopg
        request = self.requested('microsoft-mailbox', f'{MBX}!!INBOX1')
        for group in (None,):
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,tenant_id,
                    readers_group_id,verified_at) VALUES ('a','ap',%s,'c','microsoft-mailbox','x',%s,%s,now())""", (request, TENANT, group))
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.db.execute("""INSERT INTO connector_activations (organization_id,workspace_id,request_id,connection_id,provider,collection_id,tenant_id,
                readers_group_id,verified_at) VALUES ('a','ap',%s,'c','microsoft-teams-transcripts','x',%s,%s,now())""", (request, TENANT, GROUP))


if __name__ == '__main__':
    unittest.main()
