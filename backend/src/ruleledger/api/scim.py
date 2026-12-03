"""SCIM 2.0 endpoint (RFC 7643/7644) for Microsoft Entra ID provisioning: /scim/v2/Users and /Groups.

Authenticated with the long-lived secret token configured in the Entra enterprise app; only its SHA-256
is stored and it is compared in constant time. Responses use application/scim+json and SCIM error
messages that never echo submitted values. Filtering supports `attribute eq "value"` for the attributes
Entra queries (userName, externalId, id; displayName for groups).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from ruleledger.persistence import provisioning as p
from ruleledger.persistence.provisioning import ScimError

USER_SCHEMA = 'urn:ietf:params:scim:schemas:core:2.0:User'
GROUP_SCHEMA = 'urn:ietf:params:scim:schemas:core:2.0:Group'
LIST_SCHEMA = 'urn:ietf:params:scim:api:messages:2.0:ListResponse'
ERROR_SCHEMA = 'urn:ietf:params:scim:api:messages:2.0:Error'
PATCH_SCHEMA = 'urn:ietf:params:scim:api:messages:2.0:PatchOp'
MEDIA = 'application/scim+json'
MAX_BODY = 512_000
FILTER = re.compile(r'^\s*([A-Za-z.]+)\s+eq\s+"((?:[^"\\]|\\.){0,512})"\s*$')


def _iso(value):
    return value.isoformat() if hasattr(value, 'isoformat') else value


def scim_router(settings, connection_factory) -> APIRouter:
    router = APIRouter(prefix='/scim/v2')
    expected = bytes.fromhex(settings.scim_token_sha256)
    org = settings.organization_id
    tenant = settings.entra_tenant_id or settings.teams_tenant_id
    base = (settings.public_url or '').rstrip('/') + '/scim/v2'

    def respond(body, status=200):
        return JSONResponse(body, status_code=status, media_type=MEDIA, headers={'Cache-Control': 'no-store'})

    def error(status, detail, scim_type=None):
        body = {'schemas': [ERROR_SCHEMA], 'status': str(status), 'detail': detail}
        if scim_type:
            body['scimType'] = scim_type
        return respond(body, status)

    def user(u):
        out = {'schemas': [USER_SCHEMA], 'id': u['id'], 'userName': u['user_name'], 'active': u['active'],
               'meta': {'resourceType': 'User', 'created': _iso(u['created_at']), 'lastModified': _iso(u['updated_at']),
                        'version': f'W/"{u["version"]}"', 'location': f"{base}/Users/{u['id']}"}}
        if u['external_id']:
            out['externalId'] = u['external_id']
        if u['display_name']:
            out['displayName'] = u['display_name']
        if u['given_name'] or u['family_name']:
            out['name'] = {k: v for k, v in (('givenName', u['given_name']), ('familyName', u['family_name'])) if v}
        if u['email']:
            out['emails'] = [{'value': u['email'], 'type': 'work', 'primary': True}]
        return out

    def group(g):
        out = {'schemas': [GROUP_SCHEMA], 'id': g['id'], 'displayName': g['display_name'],
               'meta': {'resourceType': 'Group', 'created': _iso(g['created_at']), 'lastModified': _iso(g['updated_at']),
                        'version': f'W/"{g["version"]}"', 'location': f"{base}/Groups/{g['id']}"}}
        if g['external_id']:
            out['externalId'] = g['external_id']
        if 'members' in g:
            out['members'] = g['members']
        return out

    async def guarded(request: Request, action):
        auth = request.headers.get('authorization', '')
        presented = auth[7:].strip().encode() if auth.startswith('Bearer ') else b''
        if not presented or not hmac.compare_digest(hashlib.sha256(presented).digest(), expected):
            return error(401, 'Authentication required')
        body = None
        if request.method in ('POST', 'PUT', 'PATCH'):
            raw = await request.body()
            if len(raw) > MAX_BODY:
                return error(413, 'Request too large')
            try:
                body = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                return error(400, 'The body is not valid JSON', 'invalidSyntax')
            if not isinstance(body, dict):
                return error(400, 'The body must be a JSON object', 'invalidSyntax')
        try:
            with connection_factory(settings) as conn:
                return action(conn, body)
        except ScimError as exc:
            return error(exc.status, exc.detail, exc.scim_type)
        except Exception:
            return error(503, 'Provisioning is unavailable')

    def paging(request):
        try:
            start = max(1, int(request.query_params.get('startIndex', '1')))
            count = min(200, max(0, int(request.query_params.get('count', '100'))))
        except ValueError:
            raise ScimError(400, 'startIndex and count must be numbers', 'invalidValue') from None
        raw = request.query_params.get('filter')
        if raw is None:
            return start, count, None, None
        match = FILTER.match(raw)
        if not match:
            raise ScimError(400, 'Only filters of the form attribute eq "value" are supported', 'invalidFilter')
        return start, count, match.group(1).lower(), match.group(2).replace('\\"', '"').replace('\\\\', '\\')

    def listing(total, start, items):
        return respond({'schemas': [LIST_SCHEMA], 'totalResults': total, 'startIndex': start, 'itemsPerPage': len(items), 'Resources': items})

    def operations(body):
        if PATCH_SCHEMA not in (body.get('schemas') or []):
            raise ScimError(400, 'PATCH needs the PatchOp schema', 'invalidSyntax')
        return body.get('Operations')

    # --- Users
    @router.get('/Users')
    async def users(request: Request):
        def run(conn, _):
            start, count, attribute, value = paging(request)
            total, rows = p.list_users(conn, organization_id=org, attribute=attribute, value=value, start=start, count=count)
            return listing(total, start, [user(u) for u in rows])
        return await guarded(request, run)

    @router.post('/Users')
    async def create_user(request: Request):
        return await guarded(request, lambda conn, body: respond(user(p.create_user(conn, organization_id=org, tenant_id=tenant, body=body)), 201))

    @router.get('/Users/{user_id}')
    async def get_user(user_id: str, request: Request):
        return await guarded(request, lambda conn, _: respond(user(p.get_user(conn, organization_id=org, user_id=user_id))))

    @router.patch('/Users/{user_id}')
    async def patch_user(user_id: str, request: Request):
        return await guarded(request, lambda conn, body: respond(user(p.update_user(conn, organization_id=org, tenant_id=tenant, user_id=user_id,
                                                                                    operations=operations(body)))))

    @router.put('/Users/{user_id}')
    async def put_user(user_id: str, request: Request):
        return await guarded(request, lambda conn, body: respond(user(p.update_user(conn, organization_id=org, tenant_id=tenant, user_id=user_id,
                                                                                    replacement=body))))

    @router.delete('/Users/{user_id}')
    async def delete_user(user_id: str, request: Request):
        def run(conn, _):
            p.delete_user(conn, organization_id=org, tenant_id=tenant, user_id=user_id)
            return Response(status_code=204)
        return await guarded(request, run)

    # --- Groups
    def wants_members(request):
        return 'members' not in (request.query_params.get('excludedAttributes') or '').replace(' ', '').lower().split(',')

    @router.get('/Groups')
    async def groups(request: Request):
        def run(conn, _):
            start, count, attribute, value = paging(request)
            total, rows = p.list_groups(conn, organization_id=org, attribute=attribute, value=value, start=start, count=count,
                                        members=wants_members(request))
            return listing(total, start, [group(g) for g in rows])
        return await guarded(request, run)

    @router.post('/Groups')
    async def create_group(request: Request):
        return await guarded(request, lambda conn, body: respond(group(p.create_group(conn, organization_id=org, tenant_id=tenant, body=body)), 201))

    @router.get('/Groups/{group_id}')
    async def get_group(group_id: str, request: Request):
        return await guarded(request, lambda conn, _: respond(group(p.get_group(conn, organization_id=org, group_id=group_id, members=wants_members(request)))))

    @router.patch('/Groups/{group_id}')
    async def patch_group(group_id: str, request: Request):
        def run(conn, body):
            p.update_group(conn, organization_id=org, tenant_id=tenant, group_id=group_id, operations=operations(body))
            return Response(status_code=204)  # RFC 7644 allows 204; Entra does not need the group back
        return await guarded(request, run)

    @router.put('/Groups/{group_id}')
    async def put_group(group_id: str, request: Request):
        return await guarded(request, lambda conn, body: respond(group(p.update_group(conn, organization_id=org, tenant_id=tenant, group_id=group_id,
                                                                                      replacement=body))))

    @router.delete('/Groups/{group_id}')
    async def delete_group(group_id: str, request: Request):
        def run(conn, _):
            p.delete_group(conn, organization_id=org, tenant_id=tenant, group_id=group_id)
            return Response(status_code=204)
        return await guarded(request, run)

    # --- Discovery
    @router.get('/ServiceProviderConfig')
    async def config(request: Request):
        return await guarded(request, lambda conn, _: respond({
            'schemas': ['urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig'],
            'patch': {'supported': True}, 'bulk': {'supported': False, 'maxOperations': 0, 'maxPayloadSize': 0},
            'filter': {'supported': True, 'maxResults': 200}, 'changePassword': {'supported': False}, 'sort': {'supported': False},
            'etag': {'supported': False},
            'authenticationSchemes': [{'type': 'oauthbearertoken', 'name': 'Bearer token', 'description': 'Secret token from the Entra enterprise app'}]}))

    @router.get('/ResourceTypes')
    async def resource_types(request: Request):
        types = [{'schemas': ['urn:ietf:params:scim:schemas:core:2.0:ResourceType'], 'id': n, 'name': n, 'endpoint': f'/{n}s', 'schema': s}
                 for n, s in (('User', USER_SCHEMA), ('Group', GROUP_SCHEMA))]
        return await guarded(request, lambda conn, _: listing(len(types), 1, types))

    return router
