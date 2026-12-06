"""Inbound email endpoint (M22): the deployment's mail service posts each message sent to a forwarding address.

Provider-neutral: SES (through a small relay), Postmark, Mailgun or any service that can POST the raw MIME. Each
request is signed with a shared secret: HMAC-SHA256 over "<timestamp>.<recipient>.<body>", at most five minutes old,
in `X-Ruleledger-Signature: v1=<hex>`. The recipient is the envelope recipient (a Bcc or forward is not in To), and
it must be under the deployment's inbound domain. The message itself is checked in `persistence.inbound_email`.
"""


from dataclasses import dataclass
import hashlib
import hmac
import logging
import time


from ruleledger.persistence.inbound_email import MAX_EMAIL, InboundRejected, receive

log = logging.getLogger('ruleledger.inbound_email')

# The inbound database role: exactly what `receive` touches, in the release role's style (exact columns, RLS on,
# no DELETE). The organization fence is set per message from the route lookup.
INSERT = {
    'source_resources': ('organization_id', 'id', 'origin_uri'),
    'workspace_sources': ('organization_id', 'workspace_id', 'source_id'),
    'source_revisions': ('organization_id', 'source_id', 'id', 'content_sha256', 'received_at'),
    'revision_payloads': ('organization_id', 'source_id', 'revision_id', 'media_type', 'payload', 'object_bucket', 'object_key',
                          'object_version', 'object_size'),
    'ingestion_jobs': ('organization_id', 'source_id', 'revision_id'),
    'source_audiences': ('organization_id', 'workspace_id', 'source_id', 'audience', 'set_by', 'reason'),
    'inbound_email_log': ('organization_id', 'workspace_id', 'address_id', 'sender_domain', 'message_hash', 'outcome', 'source_id'),
}
UPDATE = {'source_resources': ('organization_id',)}  # row lock only; policy forbids changes
TABLES = tuple(sorted(set(INSERT) | set(UPDATE) | {'inbound_addresses'}))
EXECUTE = ('inbound_route(text)',)


def check_inbound_role(conn):
    """Refuse to start with a role that can do more than receive mail."""
    role = conn.execute('SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=current_user').fetchone()
    if role is None or any(role):
        raise RuntimeError('Privileged inbound role rejected')
    for (table,) in conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=current_schema()').fetchall():
        if conn.execute("SELECT has_table_privilege(%s,'DELETE,TRUNCATE')", (table,)).fetchone()[0]:
            raise RuntimeError('Inbound role has excessive privileges')
        if table in TABLES and not conn.execute('SELECT row_security_active(%s::regclass)', (table,)).fetchone()[0]:
            raise RuntimeError('Inbound role must enforce row security')
        columns = conn.execute("""SELECT attname,has_column_privilege(attrelid,attnum,'INSERT'),has_column_privilege(attrelid,attnum,'UPDATE')
            FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped""", (table,)).fetchall()
        if {n for n, i, _ in columns if i} != set(INSERT.get(table, ())) or {n for n, _, u in columns if u} != set(UPDATE.get(table, ())):
            raise RuntimeError('Inbound role privileges do not match contract')
        if conn.execute("SELECT has_any_column_privilege(%s,'SELECT')", (table,)).fetchone()[0] != (table in TABLES):
            raise RuntimeError('Inbound role read scope does not match contract')
MAX_AGE = 300


@dataclass(frozen=True, slots=True)
class InboundEmailBinding:
    signing_secret: object  # callable returning the shared secret from the deployment's secret store
    authserv_id: str  # the receiving mail service's Authentication-Results identifier, e.g. amazonses.com
    connection_factory: object  # context manager yielding a connection with the inbound database role


def signed(secret: str, timestamp: str | None, recipient: str | None, signature: str | None, body: bytes, now: float | None = None) -> bool:
    if not isinstance(secret, str) or len(secret) < 32 or not timestamp or not timestamp.isdigit() or not recipient or not signature:
        return False
    if abs((now if now is not None else time.time()) - int(timestamp)) > MAX_AGE:
        return False
    expected = 'v1=' + hmac.new(secret.encode(), timestamp.encode() + b'.' + recipient.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def inbound_email_router(settings, binding: InboundEmailBinding):
    from fastapi import APIRouter, Request, Response  # imported here so the contract and signature check need no web stack
    router = APIRouter()
    domain = settings.inbound_email_domain

    @router.post('/inbound-email', status_code=202)
    async def inbound(request: Request):
        if int(request.headers.get('content-length') or 0) > MAX_EMAIL:
            return Response(status_code=413)
        body = await request.body()
        if len(body) > MAX_EMAIL:
            return Response(status_code=413)
        try:
            secret = binding.signing_secret()
        except Exception:
            log.warning('Inbound email secret unavailable')
            return Response(status_code=503)
        recipient = (request.headers.get('x-ruleledger-recipient') or '').strip().lower()
        if not signed(secret, request.headers.get('x-ruleledger-timestamp'), recipient, request.headers.get('x-ruleledger-signature'), body):
            return Response(status_code=401)
        local, _, host = recipient.partition('@')
        if not domain or host != domain or not local:
            return Response(status_code=404)
        try:
            with binding.connection_factory() as connection:
                result = receive(connection, local_part=local, payload=body, authserv_id=binding.authserv_id)
        except InboundRejected as exc:
            return Response(status_code=404 if str(exc) == 'Unknown address' else 422)
        except Exception:
            log.exception('Inbound email failed')
            return Response(status_code=503)  # the mail service retries
        return {'outcome': result['outcome']}

    return router
