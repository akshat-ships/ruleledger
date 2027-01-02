"""Client approvers, single-change approval links, and delivery of approval alerts.

A client approver is a principal with no sign-in and no workspace membership. They can act only through a link
for one step of one change: the token is random (256 bits), stored only as its SHA-256, used once, and expires a
week after the step's deadline. The link is sent by Ruleledger to the approver's registered address or, when no
e-mail is configured, copied by an owner, which the vote records ("shared_link") so the audit trail says so.

Messages never carry rule text (see `delivery`): they say a change is waiting, at which step, by when, and link
into the app (or, for a client, to the link page), where the text is shown after the checks below.
"""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
import json
import re
import secrets
from urllib.parse import quote
from uuid import uuid4

from ruleledger.domain import approval_chain as rules
from ruleledger.domain.temporal import utc_instant
from ruleledger.persistence import approval_chains as chains
from ruleledger.persistence.actors import workspace_actor, workspace_owner
from ruleledger.persistence.approval_chains import ChainUnavailable
from ruleledger.persistence.audit import record as audit
from ruleledger.persistence.delivery import EMAIL, _app_link
from ruleledger.persistence.publication import _typed

TOKEN = re.compile(r'^[A-Za-z0-9_-]{43}$')
LINK_GRACE = timedelta(days=7)      # a link outlives the step's deadline by this much
LINK_MINIMUM = timedelta(days=3)    # and is never issued for less than this


class LinkUnavailable(LookupError):
    """Unknown, used, revoked or expired link, or nothing left to decide. One message for all: no oracle."""


def _hash(token):
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise LinkUnavailable()
    return sha256(token.encode()).hexdigest()


def _now(cur):
    cur.execute('SELECT clock_timestamp()')
    return cur.fetchone()[0]


# ------------------------------------------------------------------------------------ client approvers

def _clean(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit or re.search(r'[\r\n\x00-\x1f]', value):
        raise ChainUnavailable('Name, company and a valid e-mail address are required')
    return value.strip()


def add_client_approver(connection, *, organization_id, workspace_id, identity, display_name, company, email):
    """Owner: register someone at the client who approves by link. They get no sign-in and see nothing else."""
    name, company = _clean(display_name, 120), _clean(company, 120)
    if not isinstance(email, str) or len(email) > 320 or not EMAIL.fullmatch(email.strip()):
        raise ChainUnavailable('Name, company and a valid e-mail address are required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_owner(cur, scope, identity)
        cur.execute("""SELECT 1 FROM external_approvers WHERE organization_id=%s AND workspace_id=%s AND lower(email)=lower(%s) AND active""",
                    (*scope, email.strip()))
        if cur.fetchone():
            raise ChainUnavailable('A client approver with this e-mail address already exists')
        principal = f'rl-client-{uuid4()}'  # the reserved prefix: never a sign-in, never a membership (0061)
        cur.execute('INSERT INTO principals (organization_id,id) VALUES (%s,%s)', (organization_id, principal))
        cur.execute("""INSERT INTO external_approvers (organization_id,workspace_id,principal_id,display_name,company,email,added_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""", (*scope, principal, name, company, email.strip(), owner))
        audit(cur, scope, actor=owner, action='add_client_approver', subject_type='principal', subject_id=principal, company=company)
        return principal


def _mask(email):
    local, domain = email.split('@', 1)
    return f'{local[0]}***@{domain}'


def list_client_approvers(connection, *, organization_id, workspace_id, identity):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        workspace_actor(cur, scope, identity, ('owner', 'reviewer'))
        cur.execute("""SELECT principal_id,display_name,company,email,added_at FROM external_approvers WHERE organization_id=%s AND workspace_id=%s
            AND active ORDER BY company,display_name""", scope)
        return [dict(principal_id=p, display_name=n, company=c, email=_mask(e), added_at=a) for p, n, c, e, a in cur.fetchall()]


def remove_client_approver(connection, *, organization_id, workspace_id, identity, principal_id, rationale):
    """Owner: the approver can no longer act; their open links stop working at once. Chains naming them must be changed."""
    _clean(rationale, 2000)
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_owner(cur, scope, identity)
        cur.execute("""UPDATE external_approvers SET active=false WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s AND active
            RETURNING principal_id""", (*scope, principal_id))
        if cur.fetchone() is None:
            raise ChainUnavailable('No such client approver')
        cur.execute("""UPDATE approval_links SET revoked_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s
            AND used_at IS NULL AND revoked_at IS NULL""", (*scope, principal_id))
        audit(cur, scope, actor=owner, action='remove_client_approver', subject_type='principal', subject_id=principal_id, rationale=rationale)


# ------------------------------------------------------------------------------------------------ links

def _client(cur, scope, principal):
    cur.execute("""SELECT x.display_name,x.company,x.email FROM external_approvers x JOIN principals p ON (p.organization_id,p.id)=(x.organization_id,x.principal_id)
        WHERE x.organization_id=%s AND x.workspace_id=%s AND x.principal_id=%s AND x.active AND p.active""", (*scope, principal))
    return cur.fetchone()


def _open_client_steps(loaded):
    """(step state, client member) pairs that may vote now."""
    voted = frozenset(v.principal_id for v in loaded['votes'])
    for s in loaded['state'].active:
        if not s.step.external:
            continue
        for member in sorted(s.step.members):
            if rules.can_vote(loaded['state'], s.step.name, member, loaded['submitter'], voted) is None:
                yield s, member


def _issue(cur, scope, candidate_id, step_state, principal, issued_by):
    """A new link for this approver and step; any earlier unused one stops working. Returns (token, expires_at)."""
    zone = chains._zone(cur, scope)
    now = _now(cur)
    expires = max(chains._due(step_state, zone) + LINK_GRACE, now + LINK_MINIMUM)
    cur.execute("""UPDATE approval_links SET revoked_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s
        AND step_name=%s AND principal_id=%s AND used_at IS NULL AND revoked_at IS NULL""", (*scope, candidate_id, step_state.step.name, principal))
    token = secrets.token_urlsafe(32)
    cur.execute("""INSERT INTO approval_links (organization_id,workspace_id,token_sha256,candidate_id,step_name,principal_id,issued_by,expires_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (*scope, _hash(token), candidate_id, step_state.step.name, principal, issued_by, expires))
    return token, expires


def share_link(connection, *, organization_id, workspace_id, identity, candidate_id, step, principal_id):
    """Owner: a link to pass to a client approver yourself (when e-mail is not set up, or it went astray).
    The vote it carries is recorded as cast through a link an owner shared."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_owner(cur, scope, identity)
        loaded = chains._load(cur, scope, candidate_id, lock=True)
        target = next(((s, m) for s, m in (_open_client_steps(loaded) if loaded else ()) if s.step.name == step and m == principal_id), None)
        if target is None or _client(cur, scope, principal_id) is None:
            raise ChainUnavailable('This client approver has nothing waiting at this step')
        token, expires = _issue(cur, scope, candidate_id, target[0], principal_id, owner)
        audit(cur, scope, actor=owner, action='share_approval_link', subject_type='candidate', subject_id=candidate_id,
              step=step, approver=principal_id)
        return dict(token=token, expires_at=expires)


_LINK = """SELECT workspace_id,candidate_id,step_name,principal_id,issued_by,expires_at FROM approval_links
    WHERE organization_id=%s AND token_sha256=%s AND used_at IS NULL AND revoked_at IS NULL AND expires_at>clock_timestamp()"""
_LINK_LOCKED = _LINK + ' FOR UPDATE'


def _resolve(cur, organization_id, token, lock=False):
    """The link's scope and checked state, or LinkUnavailable."""
    digest = _hash(token)
    cur.execute(_LINK_LOCKED if lock else _LINK, (organization_id, digest))
    row = cur.fetchone()
    if row is None:
        raise LinkUnavailable()
    workspace_id, candidate_id, step, principal, issued_by, expires = row
    scope = (organization_id, workspace_id)
    client = _client(cur, scope, principal)
    loaded = chains._load(cur, scope, candidate_id, lock=lock)
    target = next((s for s, m in (_open_client_steps(loaded) if loaded else ()) if s.step.name == step and m == principal), None)
    if client is None or target is None:
        raise LinkUnavailable()
    return dict(scope=scope, token_sha256=digest, candidate_id=candidate_id, step=target, principal=principal,
                issued_by=issued_by, expires_at=expires, client=client, loaded=loaded)


_CANDIDATE = """SELECT claim_id,statement,valid_from,valid_to,submitted_by,replaces_version_id FROM candidates
    WHERE organization_id=%s AND workspace_id=%s AND id=%s"""


def _snapshot(cur, scope, candidate_id, principal, step, lock=True):
    """What the reader is shown and approves, bound into a digest: statement, dates, scope, typed value, evidence ids."""
    cur.execute(_CANDIDATE + ' FOR SHARE' if lock else _CANDIDATE, (*scope, candidate_id))
    claim_id, statement, start, end, submitter, target = cur.fetchone()
    cur.execute('SELECT applicability FROM claims WHERE organization_id=%s AND workspace_id=%s AND id=%s', (*scope, claim_id))
    applicability = cur.fetchone()[0]
    cur.execute("""SELECT source_id,revision_id,locator FROM candidate_evidence WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s
        ORDER BY source_id,revision_id,locator""", (*scope, candidate_id))
    evidence = cur.fetchall()
    kind, typed_value = _typed(cur, scope, candidate_id)
    payload = [*scope, candidate_id, principal, step.step.name, step.step.share_evidence, claim_id, statement,
               utc_instant(start).isoformat(), utc_instant(end).isoformat() if end else None, target, applicability,
               [list(e) for e in evidence], kind, typed_value]
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()
    return dict(statement=statement, valid_from=start, valid_to=end, applicability=applicability, evidence=evidence), digest


def card_marker(cur, scope, candidate_id, step_state):
    """For a Teams approval card: the statement it shows and a marker of exactly that version (worker, no locks)."""
    snapshot, marker = _snapshot(cur, scope, candidate_id, '', step_state, lock=False)
    return snapshot['statement'], marker


def card_vote(connection, *, organization_id, workspace_id, identity, candidate_id, step, marker, approve, rationale):
    """A vote from a Teams card: refused if the change is no longer the version the card showed."""
    with connection.transaction(), connection.cursor() as cur:
        loaded = chains._load(cur, (organization_id, workspace_id), candidate_id)
        state = next((s for s in loaded['state'].active if s.step.name == step), None) if loaded else None
        if state is None or _snapshot(cur, (organization_id, workspace_id), candidate_id, '', state, lock=False)[1] != marker:
            raise ChainUnavailable('This change was edited or is no longer waiting at this step. Open it in Ruleledger.')
    preview = chains.preview_approval(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity, candidate_id=candidate_id)
    if preview['step'] != step:
        raise ChainUnavailable('This change is waiting for you at another step. Open it in Ruleledger.')
    return chains.vote(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity, candidate_id=candidate_id,
                       step=step, decision_digest=preview['decision_digest'], approve=approve, rationale=rationale)


def link_preview(connection, *, organization_id, token):
    """Public, by link only: what the client approver must read before deciding."""
    from ruleledger.persistence.human_review import _passages
    with connection.transaction(), connection.cursor() as cur:
        link = _resolve(cur, organization_id, token)
        scope, step = link['scope'], link['step']
        snapshot, digest = _snapshot(cur, scope, link['candidate_id'], link['principal'], step)
        name, company, _ = link['client']
        audit(cur, scope, actor=link['principal'], action='approval_link_viewed', subject_type='candidate', subject_id=link['candidate_id'],
              step=step.step.name)
        zone = chains._zone(cur, scope)
        return dict(approver=name, company=company, step=step.step.name, due_at=chains._due(step, zone), expires_at=link['expires_at'],
                    statement=snapshot['statement'], valid_from=snapshot['valid_from'], valid_to=snapshot['valid_to'],
                    applicability=snapshot['applicability'],
                    passages=_passages(cur, organization_id, snapshot['evidence']) if step.step.share_evidence else [],
                    evidence_shared=step.step.share_evidence, decision_digest=digest)


def link_decide(connection, *, organization_id, token, decision_digest, approve, rationale):
    """Public, by link only: the client approver's decision. The link is used up by it."""
    if type(approve) is not bool or not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise ChainUnavailable('An explicit decision and a reason are required')
    with connection.transaction(), connection.cursor() as cur:
        link = _resolve(cur, organization_id, token, lock=True)
        scope = link['scope']
        _, digest = _snapshot(cur, scope, link['candidate_id'], link['principal'], link['step'])
        if digest != decision_digest:
            raise ChainUnavailable('The change was edited after you opened it. Read it again before deciding.')
        cur.execute('UPDATE approval_links SET used_at=clock_timestamp() WHERE organization_id=%s AND token_sha256=%s',
                    (organization_id, link['token_sha256']))
        return chains.record_vote(cur, scope, link['loaded'], link['candidate_id'], link['principal'], link['step'].step.name,
                                  approve, rationale, digest, 'shared_link' if link['issued_by'] else 'link')


# --------------------------------------------------------------------------------------------- delivery

def _internal_address(cur, scope, principal):
    """The person's chosen channel and address, or None (in-app only, no contact, or no longer active)."""
    cur.execute("""SELECT 1 FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s AND m.active AND p.active""", (*scope, principal))
    if cur.fetchone() is None:
        return None
    cur.execute('SELECT mode,channel FROM notification_preferences WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s',
                (*scope, principal))
    mode, channel = cur.fetchone() or ('immediate', 'email')
    if mode == 'in_app':
        return None
    cur.execute('SELECT address FROM principal_contacts WHERE organization_id=%s AND principal_id=%s AND channel=%s AND active',
                (scope[0], principal, channel))
    row = cur.fetchone()
    return (channel, row[0]) if row else None


def _owners(cur, scope):
    cur.execute("""SELECT m.principal_id FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.role='owner' AND m.active AND p.active ORDER BY m.principal_id""", scope)
    return [r[0] for r in cur.fetchall()]


def _when(value):
    moment = utc_instant(value)
    return f"{moment.day} {moment.strftime('%b %Y, %H:%M')} UTC"


def render_internal(kind, step, due, app_url):
    link = _app_link(app_url, '/review?tab=approvals')
    if kind == 'escalation':
        subject = f'Approval overdue - {step}'
        first = f'A rule change has passed its approval deadline at "{step}" (due {_when(due)}).'
    else:
        subject = f'Approval needed - {step}'
        first = (f'Reminder: a rule change is still waiting for your approval at "{step}", due {_when(due)}.' if kind == 'reminder'
                 else f'A rule change is waiting for your approval at "{step}", due {_when(due)}.')
    return dict(subject=subject[:150], text=f'{first}\nOpen in Ruleledger: {link}', link=link, preview=first[:150])


def render_client(kind, name, company, step, due, expires, app_url, token):
    link = _app_link(app_url, '/approve') + '#t=' + quote(token, safe='')
    first = ('Reminder: a' if kind == 'reminder' else 'A') + f' rule change for {company} is waiting for your approval ("{step}"), due {_when(due)}.'
    text = '\n'.join([f'Dear {name},', '', first, '', f'Read it and approve or reject it here: {link}', '',
                      f'The link is for you only, works once, and expires {_when(expires)}.'
                      + (' Links sent to you earlier for this change no longer work.' if kind == 'reminder' else ''),
                      'If you were not expecting this message, ignore it; nothing changes without a decision.'])
    return dict(subject=f'Approval needed - {company}'[:150], text=text, link=link, preview=first[:150])


def deliver_alerts(connection, organization_id, *, senders, app_url, limit=50, teams=None):
    """Worker: send each recorded alert once. Opened and reminder go to the step's approvers who have not voted
    (client approvers get a fresh link), escalation to the step's escalation contact or else the workspace owners.

    `teams` (optional: dict(client=BotConnectorClient, issuer=Teams identity issuer, detail='full'|'link')) sends an
    approval card to the bot chat of approvers whose channel is Teams and who have chatted with the bot; others get the
    Teams activity-feed notification.

    One alert per transaction: a send that fails rolls its alert back to try again on the next pass (a person who
    was already sent to in that attempt may get the message twice; nobody gets nothing).
    """
    delivered = 0
    for _ in range(limit):
        try:
            with connection.transaction(), connection.cursor() as cur:
                if not _deliver_one(cur, organization_id, senders, app_url, teams):
                    break
        except Exception:
            break  # rolled back; the alert stays undelivered and is tried on the next pass
        delivered += 1
    return delivered


def _send_internal(cur, scope, person, kind, candidate_id, state, due, senders, app_url, teams):
    target = _internal_address(cur, scope, person)
    if target is None:
        return 0
    if target[0] == 'teams' and teams is not None:
        from ruleledger.domain import teams_cards
        from ruleledger.persistence.teams_channels import conversation_for
        chat = conversation_for(cur, scope[0], teams['issuer'], person)
        if chat is not None:
            statement, marker = card_marker(cur, scope, candidate_id, state)
            teams['client'].send(chat[0], chat[1], teams_cards.approval_activity(
                kind, candidate_id=candidate_id, step=state.step.name, due=_when(due), app_url=app_url, marker=marker,
                statement=statement if teams['detail'] == 'full' and kind != 'escalation' else None))
            return 1
    if target[0] not in senders:
        return 0
    senders[target[0]].send(target[1], **render_internal(kind, state.step.name, due, app_url))
    return 1


def _deliver_one(cur, organization_id, senders, app_url, teams=None):
    cur.execute("""SELECT a.workspace_id,a.candidate_id,a.step_name,a.kind,a.due_at FROM candidate_step_alerts a
        WHERE a.organization_id=%s AND a.delivered_at IS NULL ORDER BY a.recorded_at LIMIT 1 FOR UPDATE SKIP LOCKED""", (organization_id,))
    row = cur.fetchone()
    if row is None:
        return False
    workspace_id, candidate_id, step_name, kind, due = row
    scope = (organization_id, workspace_id)
    loaded = chains._load(cur, scope, candidate_id)
    sent = 0
    cur.execute("""SELECT 1 FROM candidate_step_alerts WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s AND step_name=%s
        AND kind<>'opened' AND %s='opened' AND kind<>'escalation'""", (*scope, candidate_id, step_name, kind))
    superseded = cur.fetchone() is not None  # the worker was behind: send the reminder only, not both
    state = None if superseded else next((s for s in loaded['state'].active if s.step.name == step_name), None) if loaded else None
    if state is not None and kind == 'escalation':
        for person in ([state.step.escalate_to] if state.step.escalate_to else _owners(cur, scope)):
            sent += _send_internal(cur, scope, person, kind, candidate_id, state, due, senders, app_url, teams)
    elif state is not None:
        voted = frozenset(v.principal_id for v in loaded['votes'])
        people = sorted((set(state.step.members) - set(state.delegates)) | set(state.delegates.values()))
        for person in people:
            if rules.can_vote(loaded['state'], step_name, person, loaded['submitter'], voted) is not None:
                continue
            client = _client(cur, scope, person)
            if client is not None:
                if 'email' not in senders:
                    continue  # an owner can share a link instead
                token, expires = _issue(cur, scope, candidate_id, state, person, None)
                senders['email'].send(client[2], **render_client(kind, client[0], client[1], step_name, due, expires, app_url, token))
                sent += 1
                continue
            sent += _send_internal(cur, scope, person, kind, candidate_id, state, due, senders, app_url, teams)
    cur.execute("""UPDATE candidate_step_alerts SET delivered_at=clock_timestamp(),delivered_to=%s WHERE organization_id=%s
        AND workspace_id=%s AND candidate_id=%s AND step_name=%s AND kind=%s""", (sent, *scope, candidate_id, step_name, kind))
    return True
