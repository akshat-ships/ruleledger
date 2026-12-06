"""Forwarding addresses (M22, ADR-100): clients CC or forward rule-change email to a workspace address.

Owners create an address with a label, the sender domains allowed to use it and who may read what arrives. The
address is `<local part>@<deployment inbound domain>`; the local part is random enough not to be guessed.

The deployment's mail service (SES, Postmark, Mailgun or a relay) posts each message as raw MIME to the inbound
endpoint, signed with a shared secret. A message is captured only when:
  - it was sent to an active address,
  - its From domain is one of the address's allowed domains (or a subdomain), and
  - the receiving mail service recorded `dmarc=pass` for it in its own Authentication-Results header (identified by
    the deployment's authserv-id; headers the sender wrote are ignored), so the From domain is real.
Captured mail becomes a source (one per Message-ID; an edited resend is a new revision) that parses, triages and
extracts like any other email, with the address's audience. Nothing else is stored for refused mail: the log keeps
the sender's domain, a hash of the Message-ID and the outcome. Attachments are listed, never parsed, as for email.
"""

from __future__ import annotations

from email import message_from_bytes, policy
from email.utils import getaddresses
from hashlib import sha256
import re
import secrets
from uuid import uuid4

from ruleledger.ingestion.intake import register_revision

MAX_EMAIL = 16_777_216
_DOMAIN = re.compile(r'^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')
EML = 'message/rfc822'


class InboundRejected(ValueError):
    pass


def domain_ok(domain: str) -> bool:
    return isinstance(domain, str) and bool(_DOMAIN.match(domain))


def sender_allowed(domain: str, allowed: list[str]) -> bool:
    return any(domain == a or domain.endswith('.' + a) for a in allowed)


def _local_part(label: str) -> str:
    slug = re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')[:24] or 'rules'
    return f'{slug}-{secrets.token_hex(5)}'


# --- owners -----------------------------------------------------------------------------------------------------------

def create_address(connection, *, organization_id, workspace_id, identity, label, allowed_domains, audience):
    from ruleledger.persistence.audit import record
    from ruleledger.persistence.human_review import _actor
    from ruleledger.persistence.source_audience import AUDIENCES
    label = label.strip() if isinstance(label, str) else ''
    domains = sorted({d.strip().lower().lstrip('@') for d in allowed_domains or [] if isinstance(d, str) and d.strip()})
    if not 1 <= len(label) <= 80:
        raise InboundRejected('Give the address a name')
    if not 1 <= len(domains) <= 20 or not all(domain_ok(d) for d in domains):
        raise InboundRejected('List the sender domains allowed to use it, like client.com')
    if audience not in AUDIENCES:
        raise InboundRejected('Choose who can read what arrives')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        address_id, local = str(uuid4()), _local_part(label)
        cur.execute('''INSERT INTO inbound_addresses (organization_id,workspace_id,id,local_part,label,allowed_domains,audience,created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', (*scope, address_id, local, label, domains, audience, owner))
        record(cur, scope, actor=owner, action='create_inbound_address', subject_type='inbound_address', subject_id=address_id,
               allowed_domains=domains, audience=audience)
    return dict(address_id=address_id, local_part=local)


def list_addresses(connection, *, organization_id, workspace_id, identity):
    from ruleledger.persistence.human_review import _actor
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, scope, identity, ('owner',))
        cur.execute('''SELECT a.id,a.local_part,a.label,a.allowed_domains,a.audience,a.created_by,a.created_at,a.disabled_at,
                (SELECT count(*) FROM inbound_email_log l WHERE (l.organization_id,l.workspace_id,l.address_id)=(a.organization_id,a.workspace_id,a.id)
                 AND l.outcome='accepted' AND l.received_at>clock_timestamp()-interval '30 days'),
                (SELECT count(*) FROM inbound_email_log l WHERE (l.organization_id,l.workspace_id,l.address_id)=(a.organization_id,a.workspace_id,a.id)
                 AND l.outcome NOT IN ('accepted','duplicate') AND l.received_at>clock_timestamp()-interval '30 days'),
                (SELECT max(received_at) FROM inbound_email_log l WHERE (l.organization_id,l.workspace_id,l.address_id)=(a.organization_id,a.workspace_id,a.id)
                 AND l.outcome='accepted')
            FROM inbound_addresses a WHERE a.organization_id=%s AND a.workspace_id=%s ORDER BY a.disabled_at IS NOT NULL,a.created_at DESC''', scope)
        keys = ('address_id', 'local_part', 'label', 'allowed_domains', 'audience', 'created_by', 'created_at', 'disabled_at',
                'accepted_30d', 'refused_30d', 'last_accepted_at')
        return [dict(zip(keys, row)) for row in cur.fetchall()]


def disable_address(connection, *, organization_id, workspace_id, identity, address_id):
    """Owner: stop accepting mail at this address. What already arrived stays, with its audience."""
    from ruleledger.persistence.audit import record
    from ruleledger.persistence.human_review import _actor
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        cur.execute('''UPDATE inbound_addresses SET disabled_at=clock_timestamp(),disabled_by=%s
            WHERE organization_id=%s AND workspace_id=%s AND id=%s AND disabled_at IS NULL''', (owner, *scope, address_id))
        if cur.rowcount != 1:
            raise InboundRejected('Address unavailable')
        record(cur, scope, actor=owner, action='disable_inbound_address', subject_type='inbound_address', subject_id=address_id)
    return dict(address_id=address_id, disabled=True)


# --- receiving --------------------------------------------------------------------------------------------------------

def trusted_results(msg, authserv_id: str) -> dict:
    """Verdicts from the receiving mail service only: the first (topmost) Authentication-Results header whose
    authserv-id is the deployment's. Headers further down were written by whoever sent the message and can say
    anything, including `dmarc=pass`."""
    for value in msg.get_all('Authentication-Results', []):
        text = str(value).strip().lower()
        if text.split(';', 1)[0].split()[0:1] == [authserv_id.lower()]:
            return dict(re.findall(r'\b(spf|dkim|dmarc)=([a-z]+)', text))
    return {}


def _sender_and_auth(payload: bytes, authserv_id: str):
    msg = message_from_bytes(payload, policy=policy.default)
    senders = getaddresses([str(v) for v in msg.get_all('From', [])])
    if len(senders) != 1 or '@' not in senders[0][1]:
        return None, None, None
    domain = senders[0][1].rsplit('@', 1)[1].strip().lower().rstrip('.')
    message_id = str(msg.get('Message-ID', '')).strip()
    return domain, trusted_results(msg, authserv_id), message_id


def receive(connection, *, local_part: str, payload: bytes, authserv_id: str) -> dict:
    """Capture one message sent to a forwarding address. Returns the outcome; raises only for an unknown address."""
    if not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_EMAIL:
        raise InboundRejected('Message too large')
    if not isinstance(authserv_id, str) or not domain_ok(authserv_id.lower()):
        raise InboundRejected('Receiving mail service not configured')
    local = local_part.strip().lower() if isinstance(local_part, str) else ''
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('SELECT organization_id,workspace_id,address_id FROM inbound_route(%s)', (local,))
        route = cur.fetchone()
        if route is None:
            raise InboundRejected('Unknown address')
        organization_id, workspace_id, address_id = route
        cur.execute("SELECT set_config('ruleledger.organization_id',%s,true)", (organization_id,))
        cur.execute('''SELECT allowed_domains,audience,created_by,disabled_at,label FROM inbound_addresses
            WHERE organization_id=%s AND workspace_id=%s AND id=%s''', (organization_id, workspace_id, address_id))
        allowed, audience, creator, disabled_at, label = cur.fetchone()
        try:
            domain, auth, message_id = _sender_and_auth(payload, authserv_id)
        except Exception:
            domain, auth, message_id = None, None, None
        message_hash = sha256(f'{organization_id}\0{message_id or sha256(payload).hexdigest()}'.encode()).hexdigest()
        outcome, source_id = None, None
        if disabled_at is not None:
            outcome = 'address_disabled'
        elif domain is None or not domain_ok(domain):
            outcome, domain = 'malformed', None
        elif not sender_allowed(domain, allowed):
            outcome = 'sender_not_allowed'
        elif auth.get('dmarc') != 'pass':
            outcome = 'unauthenticated'
        if outcome is None:
            # Inside the existing manual-source boundary (0025): no new insert path into source tables.
            source_id = 'manual:email-' + message_hash[:40]
            revision_id = sha256(payload).hexdigest()[:40]
            cur.execute('SELECT 1 FROM source_revisions WHERE organization_id=%s AND source_id=%s AND id=%s',
                        (organization_id, source_id, revision_id))
            if cur.fetchone():
                outcome = 'duplicate'  # the same message delivered twice (CC and forward, provider retry)
            else:
                register_revision(connection, organization_id=organization_id, workspace_id=workspace_id, source_id=source_id,
                                  origin_uri=source_id, revision_id=revision_id, media_type=EML, payload=payload)
                cur.execute('''INSERT INTO source_audiences (organization_id,workspace_id,source_id,audience,set_by,reason)
                    VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                            (organization_id, workspace_id, source_id, audience, creator, f'Forwarding address: {label}'[:500]))
                outcome = 'accepted'
        cur.execute('''INSERT INTO inbound_email_log (organization_id,workspace_id,address_id,sender_domain,message_hash,outcome,source_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''', (organization_id, workspace_id, address_id, domain, message_hash, outcome, source_id))
    return dict(outcome=outcome, source_id=source_id)
