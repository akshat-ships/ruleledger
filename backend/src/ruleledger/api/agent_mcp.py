"""Read-only agent API: an MCP server over Streamable HTTP for customers' own Copilot or agents.

One endpoint per workspace, authenticated with the caller's own bearer token, so an agent sees
exactly what that person may see. Three read-only tools reuse the API's permission-checked reads:
search published rules, look one up "as of" a date, and list the caller's rule changes. No answer
generation, no writes, no passage text (rule statements and source locators only).

Dual-era: modern MCP (2026-07-28, stateless, request metadata in `_meta` and mirrored headers) and
legacy clients (2025-11-25 / 2025-06-18) that open with `initialize`. No sessions are minted
(optional in the legacy revisions, removed in the modern one), and responses are always
`application/json`.
"""

from __future__ import annotations

import base64
import binascii
from collections import defaultdict, deque
from datetime import datetime, time, timezone
import json
import logging
import re
import threading
import time as clock
from typing import Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from ruleledger.api.authentication import AuthenticationDenied

MODERN = ('2026-07-28',)
LEGACY = ('2025-11-25', '2025-06-18')
SUPPORTED = MODERN + LEGACY
SERVER_INFO = {'name': 'ruleledger', 'title': 'Ruleledger rules', 'version': '0.1.0'}
INSTRUCTIONS = ('Read-only access to the approved rules this user may see. Rules are retired, never deleted: always pass '
                '`as_of` when the question is about a past or future date. A rule without evidence is never returned. '
                'Cite the source locators you were given; do not present a rule as current unless it was returned for that date.')
MAX_BODY = 64_000
CALLS_PER_MINUTE = 120

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
HEADER_MISMATCH, UNSUPPORTED_VERSION, RATE_LIMITED = -32020, -32022, -32000

log = logging.getLogger('ruleledger.agent_api')

_CONTEXT = {'type': 'object', 'maxProperties': 32, 'additionalProperties': {'type': 'string', 'maxLength': 200},
            'description': 'Where the rule applies, e.g. {"client": "Northwind"}. Rules for other scopes are excluded.'}
_AS_OF = {'type': 'string', 'description': 'Date (YYYY-MM-DD) or ISO 8601 date-time with time zone. Defaults to now.'}
_RULE = {'type': 'object', 'properties': {
    'claim_id': {'type': 'string'}, 'version_id': {'type': 'string'}, 'statement': {'type': 'string'},
    'effective_from': {'type': 'string'}, 'effective_to': {'type': ['string', 'null']},
    'applies_to': {'type': 'object'}, 'sources': {'type': 'array', 'items': {'type': 'object'}}},
    'required': ['claim_id', 'statement', 'effective_from', 'sources']}
READ_ONLY = {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}

TOOLS = (
    {'name': 'search_rules', 'title': 'Search approved rules',
     'description': 'Find approved rules matching a question, as they applied on a date. Returns evidence for you to read, '
                    'not a verdict; an empty list means no approved rule this user can see matches.',
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['question'], 'properties': {
         'question': {'type': 'string', 'minLength': 1, 'maxLength': 1000}, 'as_of': _AS_OF, 'context': _CONTEXT,
         'limit': {'type': 'integer', 'minimum': 1, 'maximum': 10, 'default': 6}}},
     'outputSchema': {'type': 'object', 'required': ['rules', 'as_of'], 'properties': {
         'as_of': {'type': 'string'}, 'rules': {'type': 'array', 'items': _RULE}}},
     'annotations': READ_ONLY},
    {'name': 'get_rule', 'title': 'Look up one rule',
     'description': 'The version of one rule (by claim_id from search_rules) that applied on a date, with its sources.',
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['claim_id'], 'properties': {
         'claim_id': {'type': 'string', 'minLength': 1, 'maxLength': 200}, 'as_of': _AS_OF, 'context': _CONTEXT}},
     'outputSchema': {'type': 'object', 'required': ['found', 'as_of'], 'properties': {
         'found': {'type': 'boolean'}, 'as_of': {'type': 'string'}, 'rule': _RULE}},
     'annotations': READ_ONLY},
    {'name': 'list_rule_changes', 'title': 'Recent rule changes for me',
     'description': "Rules recently added or changed that apply to this user, newest first, with whether they acknowledged them.",
     'inputSchema': {'type': 'object', 'additionalProperties': False, 'properties': {
         'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 20}}},
     'outputSchema': {'type': 'object', 'required': ['changes'], 'properties': {'changes': {'type': 'array', 'items': {'type': 'object'}}}},
     'annotations': READ_ONLY},
)
TOOL_NAMES = tuple(t['name'] for t in TOOLS)


class ToolError(ValueError):
    """A tool execution error the model can correct (shown to it with isError)."""


class _RateLimit:
    def __init__(self, per_minute: int):
        self._per_minute, self._calls, self._lock = per_minute, defaultdict(deque), threading.Lock()

    def allow(self, key) -> bool:
        now = clock.monotonic()
        with self._lock:
            calls = self._calls[key]
            while calls and now - calls[0] > 60:
                calls.popleft()
            if len(calls) >= self._per_minute:
                return False
            calls.append(now)
            return True


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def as_of(value) -> datetime:
    """A date means midday UTC on that date, so a rule effective that day is included in every time zone used by AP teams."""
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, str) or len(value) > 40:
        raise ToolError('as_of must be a date (YYYY-MM-DD) or an ISO 8601 date-time with a time zone.')
    try:
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            return datetime.combine(datetime.fromisoformat(value).date(), time(12), timezone.utc)
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ToolError('as_of must be a date (YYYY-MM-DD) or an ISO 8601 date-time with a time zone.') from None
    if parsed.tzinfo is None:
        raise ToolError('as_of needs a time zone, e.g. 2026-05-01T09:00:00+05:30, or use a plain date.')
    return parsed


def _context(value) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 32 or any(
            not isinstance(k, str) or not isinstance(v, str) or not k or len(k) > 40 or len(v) > 200 for k, v in value.items()):
        raise ToolError('context must be an object of up to 32 short text values, e.g. {"client": "Northwind"}.')
    return value


def _limit(value, default, top):
    if value is None:
        return default
    if type(value) is not int or not 1 <= value <= top:
        raise ToolError(f'limit must be a whole number from 1 to {top}.')
    return value


def _rule(row, claim_id=None):
    return {'claim_id': row.get('claim_id', claim_id), 'version_id': row['version_id'], 'statement': row['statement'],
            'effective_from': _iso(row['valid_from']), 'effective_to': _iso(row.get('valid_to')),
            'applies_to': row.get('applicability') or {}, 'sources': row.get('evidence') or []}


def _text(rule):
    to = f" until {rule['effective_to'][:10]}" if rule['effective_to'] else ''
    sources = '; '.join(f"{s['source_id']} {s['locator']}" for s in rule['sources'])
    scope = ', '.join(f'{k}: {v}' for k, v in rule['applies_to'].items()) or 'general'
    return f"- {rule['statement']} (effective {rule['effective_from'][:10]}{to}; applies to {scope}; sources: {sources}; claim_id {rule['claim_id']})"


def _sentinel(value: str) -> str:
    if value.startswith('=?base64?') and value.endswith('?='):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode('utf-8')
        except (binascii.Error, UnicodeDecodeError):
            raise ValueError('bad encoding') from None
    return value


def agent_router(settings, authenticate: Callable[[str], object], read_connection_factory, governance_connection_factory=None,
                 *, read_claim, search_claims, change_feed=None, rate_limit: int = CALLS_PER_MINUTE) -> APIRouter:
    router = APIRouter()
    limiter = _RateLimit(rate_limit)
    allowed_origins = set(settings.agent_allowed_origins)

    def metadata_url(workspace_id):
        if not settings.public_url:
            return None
        return f"{settings.public_url.rstrip('/')}/.well-known/oauth-protected-resource/v1/workspaces/{workspace_id}/mcp"

    def rpc_error(status, id_, code, message, data=None, headers=None):
        error = {'code': code, 'message': message}
        if data is not None:
            error['data'] = data
        body = {'jsonrpc': '2.0', 'error': error}
        if id_ is not None:
            body['id'] = id_
        return JSONResponse(body, status_code=status, headers={'Cache-Control': 'no-store', **(headers or {})})

    def ok(id_, result):
        return JSONResponse({'jsonrpc': '2.0', 'id': id_, 'result': result}, headers={'Cache-Control': 'no-store'})

    def call_tool(workspace_id, identity, name, args):
        if not isinstance(args, dict):
            raise ToolError('arguments must be an object.')
        allowed = next(t for t in TOOLS if t['name'] == name)['inputSchema']['properties']
        unknown = sorted(set(args) - set(allowed))
        if unknown:
            raise ToolError(f"Unknown argument(s): {', '.join(unknown)[:200]}.")
        known_at = datetime.now(timezone.utc)
        if name == 'search_rules':
            question = args.get('question')
            if not isinstance(question, str) or not question.strip() or len(question) > 1000:
                raise ToolError('question must be 1 to 1000 characters.')
            when = as_of(args.get('as_of'))
            with read_connection_factory(settings) as conn:
                hits = search_claims(conn, organization_id=settings.organization_id, workspace_id=workspace_id, identity=identity,
                                     question=question, valid_at=when, known_at=known_at, context=_context(args.get('context')),
                                     limit=_limit(args.get('limit'), 6, 10))
            rules = [_rule(h) for h in hits]
            text = '\n'.join(_text(r) for r in rules) or 'No approved rule this user can see matches that question for that date.'
            return {'as_of': when.isoformat(), 'rules': rules}, text
        if name == 'get_rule':
            claim_id = args.get('claim_id')
            if not isinstance(claim_id, str) or not claim_id.strip() or len(claim_id) > 200:
                raise ToolError('claim_id must be the claim_id returned by search_rules.')
            when = as_of(args.get('as_of'))
            with read_connection_factory(settings) as conn:
                row = read_claim(conn, organization_id=settings.organization_id, workspace_id=workspace_id, identity=identity,
                                 claim_id=claim_id, valid_at=when, known_at=known_at, context=_context(args.get('context')))
            if row is None:
                return ({'found': False, 'as_of': when.isoformat()},
                        'No version of that rule applied on that date that this user can see (it may not exist, not apply yet, or be out of scope).')
            rule = _rule(row, claim_id)
            return {'found': True, 'as_of': when.isoformat(), 'rule': rule}, _text(rule)
        if change_feed is None or governance_connection_factory is None:
            raise ToolError('Rule changes are not available on this deployment.')
        limit = _limit(args.get('limit'), 20, 50)
        with governance_connection_factory(settings) as conn:
            items = change_feed(conn, organization_id=settings.organization_id, workspace_id=workspace_id, identity=identity, limit=limit, before=None)
        items = json.loads(json.dumps(items, default=str))
        return {'changes': items}, f'{len(items)} recent change(s).'

    def tool_result(structured, text, error=False, modern=True):
        result = {'content': [{'type': 'text', 'text': text}], 'isError': error}
        if structured is not None:
            result['structuredContent'] = structured
        if modern:
            result['resultType'] = 'complete'
        return result

    @router.post('/v1/workspaces/{workspace_id}/mcp')
    async def mcp(workspace_id: str, request: Request):
        origin = request.headers.get('origin')
        if origin is not None and origin not in allowed_origins:
            return rpc_error(403, None, INVALID_REQUEST, 'Origin not allowed')
        auth = request.headers.get('authorization', '')
        try:
            if not auth.startswith('Bearer '):
                raise AuthenticationDenied('missing')
            identity = authenticate(auth[7:].strip())
        except AuthenticationDenied:
            challenge = 'Bearer'
            if metadata_url(workspace_id):
                challenge += f' resource_metadata="{metadata_url(workspace_id)}"'
            return rpc_error(401, None, INVALID_REQUEST, 'Authentication required', headers={'WWW-Authenticate': challenge})
        accept = request.headers.get('accept', '')
        if 'application/json' not in accept and '*/*' not in accept:
            return rpc_error(406, None, INVALID_REQUEST, 'Accept must include application/json')
        raw = await request.body()
        if len(raw) > MAX_BODY:
            return rpc_error(413, None, INVALID_REQUEST, 'Request too large')
        try:
            message = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return rpc_error(400, None, PARSE_ERROR, 'Parse error')
        if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or not isinstance(message.get('method'), str):
            return rpc_error(400, None, INVALID_REQUEST, 'Invalid request')
        method, id_, params = message['method'], message.get('id'), message.get('params') or {}
        if 'id' not in message:  # a notification
            return Response(status_code=202) if method.startswith('notifications/') else rpc_error(400, None, INVALID_REQUEST, 'Unknown notification')
        if not isinstance(id_, (str, int)) or isinstance(id_, bool) or not isinstance(params, dict):
            return rpc_error(400, None, INVALID_REQUEST, 'Invalid request')
        version = request.headers.get('mcp-protocol-version')

        if method == 'initialize':  # legacy handshake; modern clients never send it
            requested = params.get('protocolVersion')
            return ok(id_, {'protocolVersion': requested if requested in LEGACY else LEGACY[0],
                            'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': SERVER_INFO, 'instructions': INSTRUCTIONS})
        if version is None:
            return rpc_error(400, id_, HEADER_MISMATCH, 'MCP-Protocol-Version header required')
        if version not in SUPPORTED:
            return rpc_error(400, id_, UNSUPPORTED_VERSION, 'Unsupported protocol version', {'supported': list(SUPPORTED), 'requested': version[:40]})
        modern = version in MODERN
        meta = params.get('_meta')
        declared = meta.get('io.modelcontextprotocol/protocolVersion') if isinstance(meta, dict) else None
        if (modern or declared is not None) and declared != version:  # the header and the body must never disagree
            return rpc_error(400, id_, HEADER_MISMATCH, 'MCP-Protocol-Version header does not match _meta')
        if modern:
            if request.headers.get('mcp-method') != method:
                return rpc_error(400, id_, HEADER_MISMATCH, 'Mcp-Method header does not match the method')
            if method == 'tools/call':
                try:
                    named = _sentinel(request.headers.get('mcp-name', ''))
                except ValueError:
                    return rpc_error(400, id_, HEADER_MISMATCH, 'Mcp-Name header is malformed')
                if not named or named != params.get('name'):
                    return rpc_error(400, id_, HEADER_MISMATCH, 'Mcp-Name header does not match the tool name')

        if method == 'ping':
            return ok(id_, {'resultType': 'complete'} if modern else {})
        if method == 'server/discover' and modern:
            return ok(id_, {'resultType': 'complete', 'supportedVersions': list(SUPPORTED), 'capabilities': {'tools': {'listChanged': False}},
                            '_meta': {'io.modelcontextprotocol/serverInfo': SERVER_INFO}, 'instructions': INSTRUCTIONS})
        if method == 'tools/list':
            tools = [t for t in TOOLS if t['name'] != 'list_rule_changes' or change_feed is not None]
            return ok(id_, {'resultType': 'complete', 'tools': tools} if modern else {'tools': tools})
        if method == 'tools/call':
            name = params.get('name')
            if name not in TOOL_NAMES or (name == 'list_rule_changes' and change_feed is None):
                return rpc_error(200, id_, INVALID_PARAMS, 'Unknown tool')
            if not limiter.allow((identity.issuer, identity.subject)):
                return rpc_error(429, id_, RATE_LIMITED, 'Too many tool calls; try again in a minute')
            try:
                structured, text = call_tool(workspace_id, identity, name, params.get('arguments') or {})
                log.info('agent tool call', extra={'tool': name, 'outcome': 'ok'})
                return ok(id_, tool_result(structured, text, modern=modern))
            except ToolError as exc:
                log.info('agent tool call', extra={'tool': name, 'outcome': 'invalid'})
                return ok(id_, tool_result(None, str(exc), error=True, modern=modern))
            except ValueError:
                return ok(id_, tool_result(None, 'The request was not valid for this workspace.', error=True, modern=modern))
            except Exception:
                log.warning('agent tool call failed', extra={'tool': name, 'outcome': 'error'})
                return rpc_error(503, id_, -32603, 'Knowledge service unavailable')
        return rpc_error(404 if modern else 200, id_, METHOD_NOT_FOUND, 'Method not found')

    @router.get('/v1/workspaces/{workspace_id}/mcp')
    @router.delete('/v1/workspaces/{workspace_id}/mcp')
    def not_allowed(workspace_id: str):
        return Response(status_code=405, headers={'Allow': 'POST'})

    @router.get('/.well-known/oauth-protected-resource/v1/workspaces/{workspace_id}/mcp')
    def resource_metadata(workspace_id: str):
        """RFC 9728 metadata so MCP clients can find where to sign in."""
        if not settings.public_url:
            return Response(status_code=404)
        return JSONResponse({'resource': f"{settings.public_url.rstrip('/')}/v1/workspaces/{workspace_id}/mcp",
                             'authorization_servers': [settings.issuer], 'bearer_methods_supported': ['header'],
                             'resource_name': 'Ruleledger rules'}, headers={'Cache-Control': 'public, max-age=3600'})

    return router
