"""Approval chains in the database: define them, start one per change, vote, delegate, remind and escalate.

The chain sits in front of the existing final review: `human_review.decide_candidate` publishes only when the
change's chain (if it has one) is approved. Every vote is bound to the same reviewed snapshot as the final
decision (statement, dates, evidence), so a vote on one version of a change never counts for an edited one.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from uuid import uuid4

from ruleledger.domain import approval_chain as rules
from ruleledger.domain import dates
from ruleledger.domain.review_targets import add_working_days
from ruleledger.domain.temporal import utc_instant
from ruleledger.domain.wording import meaning_difference
from ruleledger.persistence import people
from ruleledger.persistence.audit import record as audit
from ruleledger.persistence.publication import PublicationRejected, _review_snapshot


class ChainUnavailable(PublicationRejected):
    pass


def _actor(cur, scope, identity, roles=('owner', 'reviewer')):
    from ruleledger.persistence.human_review import _actor as actor
    return actor(cur, scope, identity, roles)


def _active_clients(cur, scope, principals):
    cur.execute("""SELECT x.principal_id FROM external_approvers x JOIN principals p ON (p.organization_id,p.id)=(x.organization_id,x.principal_id)
        WHERE x.organization_id=%s AND x.workspace_id=%s AND x.principal_id=ANY(%s) AND x.active AND p.active""", (*scope, list(principals)))
    return {r[0] for r in cur.fetchall()}


def _active_members(cur, scope, principals):
    cur.execute("""SELECT m.principal_id FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=ANY(%s) AND m.active AND p.active AND m.role IN ('owner','reviewer')""",
                (*scope, list(principals)))
    return {r[0] for r in cur.fetchall()}


# ------------------------------------------------------------------------------------------ definition

SIZES = ('new', 'change', 'wording', 'retirement')  # the kinds of change a chain can apply to (ADR-120)


def define_chain(connection, *, organization_id, workspace_id, identity, risk, name, steps, applies_to=SIZES):
    """Owner: a new version of the chain for one risk level; the previous version keeps applying to changes in progress.
    `applies_to`: which kinds of change go through it; the others need only the final review."""
    if risk not in ('normal', 'high') or not isinstance(name, str) or not name.strip() or len(name) > 80 or not isinstance(steps, list):
        raise ChainUnavailable('Risk, name and steps required')
    if not isinstance(applies_to, (list, tuple)) or not applies_to or not set(applies_to) <= set(SIZES):
        raise ChainUnavailable('Choose which changes the chain applies to')
    applies_to = [size for size in SIZES if size in applies_to]
    if risk == 'high' and 'wording' not in applies_to:  # no shortcut on payments or bank details, whatever is declared
        raise ChainUnavailable('A high-risk chain always applies to wording-only fixes')
    try:
        sources = {str(s['name']).strip(): s.get('members_from', 'fixed') for s in steps}
        wanted = {str(s['name']).strip(): int(s.get('required', 1)) for s in steps}
        # A step that follows the organisation may ask for more approvals than its fallback has people (a department
        # of five, say); the fallback is checked for what it can give, and a change never needs more than it found.
        parsed = rules.validate([rules.Step(int(s['position']), str(s['name']).strip(), frozenset(s['members']),
                                            int(s.get('required', 1)) if s.get('members_from', 'fixed') == 'fixed'
                                            else min(int(s.get('required', 1)), len(set(s['members']))),
                                            int(s.get('deadline_days', 1)), s.get('escalate_to'), s.get('external', False) is True,
                                            s.get('share_evidence', False) is True)
                                 for s in steps])
        if any(not 1 <= n <= 20 for n in wanted.values()):
            raise ChainUnavailable('Approvals needed must be 1 to 20')
    except (KeyError, TypeError, ValueError) as exc:
        raise ChainUnavailable(str(exc) if isinstance(exc, rules.ChainInvalid) else 'Invalid steps') from None
    for step in parsed:
        if sources.get(step.name) not in MEMBER_SOURCES:
            raise ChainUnavailable('Unknown way of choosing approvers')
        if step.external and sources[step.name] != 'fixed':
            raise ChainUnavailable('A client step names its approvers')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        people = {m for s in parsed for m in s.members} | {s.escalate_to for s in parsed if s.escalate_to}
        clients = _active_clients(cur, scope, people)
        try:
            rules.check_people(parsed, frozenset(clients))
        except rules.ChainInvalid as exc:
            raise ChainUnavailable(str(exc)) from None
        missing = people - clients - _active_members(cur, scope, people)
        if missing:
            raise ChainUnavailable('Every approver must be an active owner or reviewer of this workspace, or a client approver')
        cur.execute("""UPDATE approval_chains SET retired_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s
            AND risk=%s AND retired_at IS NULL""", (*scope, risk))
        chain_id = str(uuid4())
        cur.execute('INSERT INTO approval_chains (organization_id,workspace_id,id,risk,name,created_by,applies_to) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                    (*scope, chain_id, risk, name.strip(), owner, applies_to))
        for s in parsed:
            cur.execute("""INSERT INTO approval_chain_steps (organization_id,workspace_id,chain_id,name,position,required,deadline_days,escalate_to,external,
                share_evidence,members_from) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (*scope, chain_id, s.name, s.position, wanted[s.name], s.deadline_days, s.escalate_to, s.external, s.share_evidence,
                         sources[s.name]))
            cur.executemany('INSERT INTO approval_chain_members VALUES (%s,%s,%s,%s,%s)',
                            [(*scope, chain_id, s.name, m) for m in sorted(s.members)])
        audit(cur, scope, actor=owner, action='define_approval_chain', subject_type='approval_chain', subject_id=chain_id,
              risk=risk, applies_to=applies_to, steps=[dict(position=s.position, name=s.name, members=sorted(s.members), required=wanted[s.name],
                                     deadline_days=s.deadline_days, escalate_to=s.escalate_to, external=s.external,
                                     share_evidence=s.share_evidence, members_from=sources[s.name]) for s in parsed])
        return chain_id


def retire_chain(connection, *, organization_id, workspace_id, identity, risk, rationale):
    """Owner: no chain for this risk level from now on (changes in progress keep theirs)."""
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise ChainUnavailable('Rationale required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        cur.execute("""UPDATE approval_chains SET retired_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s
            AND risk=%s AND retired_at IS NULL RETURNING id""", (*scope, risk))
        row = cur.fetchone()
        if row is None:
            raise ChainUnavailable('No chain to retire')
        audit(cur, scope, actor=owner, action='retire_approval_chain', subject_type='approval_chain', subject_id=row[0], rationale=rationale)


MEMBER_SOURCES = ('fixed', 'manager', 'skip_manager', 'department')


def _definition(cur, scope, chain_id):
    cur.execute("""SELECT s.position,s.name,s.required,s.deadline_days,s.escalate_to,s.external,s.share_evidence,
            (SELECT array_agg(m.principal_id ORDER BY m.principal_id) FROM approval_chain_members m
             WHERE (m.organization_id,m.workspace_id,m.chain_id,m.step_name)=(s.organization_id,s.workspace_id,s.chain_id,s.name)),
            s.members_from
        FROM approval_chain_steps s WHERE s.organization_id=%s AND s.workspace_id=%s AND s.chain_id=%s ORDER BY s.position,s.name""",
                (*scope, chain_id))
    return cur.fetchall()


def _resolved(cur, scope, candidate_id):
    """{step: ({members}, 'structure'|'fallback')} fixed for this change when its chain started (ADR-114)."""
    cur.execute("""SELECT step_name,principal_id,resolved_from FROM candidate_step_members WHERE organization_id=%s AND workspace_id=%s
        AND candidate_id=%s""", (*scope, candidate_id))
    out = {}
    for step, principal, source in cur.fetchall():
        members, _ = out.get(step, (set(), source))
        members.add(principal)
        out[step] = (members, source)
    return out


def _steps(cur, scope, chain_id, candidate_id=None):
    """The chain's steps; for one change, steps that follow the organisation carry the people resolved for it."""
    resolved = _resolved(cur, scope, candidate_id) if candidate_id else {}
    out = []
    for p, n, r, d, e, x, sh, m, source in _definition(cur, scope, chain_id):
        members = frozenset(m or ())
        if source != 'fixed':
            members = frozenset(resolved[n][0]) if n in resolved else members
            r = min(r, max(1, len(members)))
        out.append(rules.Step(p, n, members, r, d, e, x, sh))
    return tuple(out)


def _sources(cur, scope, chain_id, candidate_id=None):
    """{step: how its approvers are chosen, and for one change whether the structure or the fallback named them}."""
    resolved = _resolved(cur, scope, candidate_id) if candidate_id else {}
    return {row[1]: dict(members_from=row[8], resolved_from=resolved.get(row[1], (None, None))[1] if row[8] != 'fixed' else None)
            for row in _definition(cur, scope, chain_id)}


def current_chains(connection, *, organization_id, workspace_id, identity):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, scope, identity)
        cur.execute("""SELECT id,risk,name,created_by,created_at,applies_to FROM approval_chains WHERE organization_id=%s AND workspace_id=%s
            AND retired_at IS NULL ORDER BY risk""", scope)
        out = []
        for chain_id, risk, name, by, at, applies_to in cur.fetchall():
            steps = _steps(cur, scope, chain_id)
            sources = _sources(cur, scope, chain_id)
            out.append(dict(chain_id=chain_id, risk=risk, name=name, created_by=by, created_at=at, applies_to=list(applies_to),
                            people=people.names(cur, organization_id, workspace_id,
                                                {m for s in steps for m in s.members} | {s.escalate_to for s in steps if s.escalate_to} | {by}),
                            steps=[
                dict(position=s.position, name=s.name, members=sorted(s.members), required=s.required, deadline_days=s.deadline_days,
                     escalate_to=s.escalate_to, external=s.external, share_evidence=s.share_evidence,
                     members_from=sources[s.name]['members_from']) for s in steps]))
        return out


def routing(cur, scope, candidate_id):
    """Why this change has (or has not) a chain: its kind, who declared it wording-only, and the chain it was measured
    against. Identifiers only; part of what the final reviewer approves."""
    cur.execute("""SELECT r.change_size,r.declared_by,r.chain_id,r.routed,c.name,c.risk FROM candidate_routing r
        LEFT JOIN approval_chains c ON (c.organization_id,c.workspace_id,c.id)=(r.organization_id,r.workspace_id,r.chain_id)
        WHERE r.organization_id=%s AND r.workspace_id=%s AND r.candidate_id=%s""", (*scope, candidate_id))
    row = cur.fetchone()
    if row is None:
        return None
    size, declared_by, chain_id, routed, name, risk = row
    return dict(change_size=size, declared_by=declared_by, chain_id=chain_id, chain_name=name, risk=risk, routed=routed)


# --------------------------------------------------------------------------------- one change's chain

class NotWordingOnly(ChainUnavailable):
    """An owner said only the wording changes, but something checkable changed."""


def change_size(cur, scope, candidate_id, *, wording_only=False):
    """What kind of change this is (ADR-120). Only the owner can say a change is wording-only: the words can change the
    meaning while every number stays the same ("over" to "under"), so it is never inferred. The claim is refused when
    the rule's kind, typed value or end date differs from its current version, and the final reviewer sees it."""
    cur.execute("""SELECT c.kind,c.typed_value,c.valid_to,c.claim_id,c.replaces_version_id,c.statement FROM candidates c
        WHERE c.organization_id=%s AND c.workspace_id=%s AND c.id=%s""", (*scope, candidate_id))
    kind, typed, valid_to, claim_id, target, statement = cur.fetchone()
    if kind == 'retirement':
        if wording_only:
            raise NotWordingOnly('A retirement ends a rule; it is not a wording change')
        return 'retirement'
    if target is not None:
        cur.execute("""SELECT kind,typed_value,valid_to,statement FROM claim_versions WHERE organization_id=%s AND workspace_id=%s AND id=%s""",
                    (*scope, target))
    else:  # the version in force now; without one this is a new rule
        cur.execute("""SELECT kind,typed_value,valid_to,statement FROM claim_versions WHERE organization_id=%s AND workspace_id=%s AND claim_id=%s
            AND retracted_at IS NULL AND valid_from<=statement_timestamp() AND (valid_to IS NULL OR valid_to>statement_timestamp())
            ORDER BY valid_from DESC LIMIT 1""", (*scope, claim_id))
    current = cur.fetchone()
    if current is None:
        if wording_only:
            raise NotWordingOnly('This is a new rule, so it is not only a wording change')
        return 'new'
    if not wording_only:
        return 'change'
    if current[0] != kind:
        raise NotWordingOnly('Not only the wording: the kind of rule changes')
    if current[1] != typed:
        raise NotWordingOnly('Not only the wording: the value changes')
    if current[2] != valid_to:
        raise NotWordingOnly('Not only the wording: the end date changes')
    difference = meaning_difference(current[3], statement)
    if difference:  # a number, comparison, negation, obligation, acronym or name differs (M48b)
        raise NotWordingOnly(f'Not only the wording: {difference}')
    return 'wording'


def start_chain(cur, scope, candidate_id, risk, size='change', declared_by=None):
    """Called when a change is assigned for review: it gets the current chain for its risk, once, if that chain applies
    to this kind of change. The routing is recorded either way, once (a later re-assignment does not change it)."""
    cur.execute('SELECT id,applies_to FROM approval_chains WHERE organization_id=%s AND workspace_id=%s AND risk=%s AND retired_at IS NULL',
                (*scope, risk))
    row = cur.fetchone()
    routed = 'no_chain' if row is None else 'chain' if size in row[1] else 'not_applicable'
    cur.execute("""INSERT INTO candidate_routing (organization_id,workspace_id,candidate_id,change_size,declared_by,chain_id,routed)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (*scope, candidate_id, size, declared_by if size == 'wording' else None, row[0] if row else None, routed))
    if routed != 'chain':
        return None
    cur.execute("""INSERT INTO candidate_chains (organization_id,workspace_id,candidate_id,chain_id) VALUES (%s,%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING chain_id""", (*scope, candidate_id, row[0]))
    started = (cur.fetchone() or (None,))[0]
    if started is not None:
        _resolve_structure(cur, scope, candidate_id, started)
    return started


def _resolve_structure(cur, scope, candidate_id, chain_id):
    """Fix, once, who each organisation-following step names for this change: the submitter's manager, their
    manager's manager, or the reviewers in their department; the step's own people when the structure names nobody
    who can approve here."""
    cur.execute('SELECT submitted_by FROM candidates WHERE organization_id=%s AND workspace_id=%s AND id=%s', (*scope, candidate_id))
    submitter = cur.fetchone()[0]
    for _p, name, _r, _d, _e, _x, _sh, fallback, source in _definition(cur, scope, chain_id):
        if source == 'fixed':
            continue
        found = people.structure_members(cur, scope, submitter, source)
        rows = [(p, 'structure') for p in sorted(found)] or [(p, 'fallback') for p in sorted(fallback or ()) if p != submitter]
        cur.executemany("""INSERT INTO candidate_step_members (organization_id,workspace_id,candidate_id,step_name,principal_id,resolved_from)
            VALUES (%s,%s,%s,%s,%s,%s)""", [(*scope, candidate_id, name, p, how) for p, how in rows])


_LOAD = """SELECT k.chain_id,k.started_at,k.status,c.submitted_by FROM candidate_chains k JOIN candidates c
        ON (c.organization_id,c.workspace_id,c.id)=(k.organization_id,k.workspace_id,k.candidate_id)
    WHERE k.organization_id=%s AND k.workspace_id=%s AND k.candidate_id=%s"""
_LOAD_LOCKED = _LOAD + ' FOR UPDATE OF k'


def _load(cur, scope, candidate_id, lock=False):
    cur.execute(_LOAD_LOCKED if lock else _LOAD, (*scope, candidate_id))
    row = cur.fetchone()
    if row is None:
        return None
    chain_id, started, stored, submitter = row
    steps = _steps(cur, scope, chain_id, candidate_id)
    cur.execute("""SELECT step_name,principal_id,approve,recorded_at,on_behalf_of,via FROM candidate_approval_votes
        WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s ORDER BY recorded_at""", (*scope, candidate_id))
    rows = cur.fetchall()
    votes = tuple(rules.Vote(s, p, a, t, o) for s, p, a, t, o, _ in rows)
    via = {p: v for _, p, *_, v in rows}
    cur.execute("""SELECT step_name,principal_id,delegate_id FROM candidate_approval_delegations
        WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s""", (*scope, candidate_id))
    delegations = {(s, p): d for s, p, d in cur.fetchall()}
    return dict(chain_id=chain_id, started=started, stored=stored, submitter=submitter, steps=steps, votes=votes, via=via,
                delegations=delegations, state=rules.evaluate(steps, votes, started, delegations))


def _zone(cur, scope):
    cur.execute('SELECT time_zone FROM workspaces WHERE organization_id=%s AND id=%s', scope)
    return dates.time_zone(cur.fetchone()[0])


def _due(step_state, zone):
    if step_state.active_since is None:
        return None
    return add_working_days(utc_instant(step_state.active_since), step_state.step.deadline_days, zone)


def chain_gate(cur, scope, candidate_id):
    """For the final reviewer: None when publishing may go ahead, else why not."""
    loaded = _load(cur, scope, candidate_id)
    if loaded is None or loaded['state'].status == 'approved':
        return None
    if loaded['state'].status == 'rejected':
        return 'The approval chain rejected this change'
    waiting = ', '.join(s.step.name for s in loaded['state'].active)
    return f'Waiting for the approval chain: {waiting}'


def progress(cur, scope, candidate_id, now: datetime | None = None, timeless: bool = False):
    """The chain's progress for display: steps, who voted, due times. Identifiers only, never rule text.

    `timeless` drops due times and overdue flags, for inclusion in a decision digest that must not change by itself.
    """
    loaded = _load(cur, scope, candidate_id)
    if loaded is None:
        return None
    zone = _zone(cur, scope)
    if now is None:
        cur.execute('SELECT clock_timestamp()')
        now = cur.fetchone()[0]
    votes = {v.principal_id: v for v in loaded['votes']}
    sources = _sources(cur, scope, loaded['chain_id'], candidate_id)
    named = {m for s in loaded['steps'] for m in s.members} | {v.principal_id for v in loaded['votes']} | {loaded['submitter']}
    named |= {d for s in loaded['state'].steps for d in s.delegates.values()}
    names = people.names(cur, scope[0], scope[1], named)
    out = []
    for s in loaded['state'].steps:
        due = _due(s, zone) if s.status == 'active' else None
        item = dict(position=s.step.position, name=s.step.name, status=s.status, required=s.step.required,
                    approvals=s.approvals, members=sorted(s.step.members), external=s.step.external,
                    delegates=dict(sorted(s.delegates.items())),
                    votes=[dict(principal_id=v.principal_id, approve=v.approve, at=v.at, on_behalf_of=v.on_behalf_of,
                                via=loaded['via'].get(v.principal_id, 'app'))
                           for v in votes.values() if v.step == s.step.name], **sources[s.step.name])
        if not timeless:
            item.update(due_at=due, overdue=bool(due and now > due))
        out.append(item)
    return dict(chain_id=loaded['chain_id'], status=loaded['state'].status, started_at=loaded['started'], people=names, steps=out)


def _digest(cur, scope, candidate_id, actor, step_name):
    candidate, evidence, review_digest, applicability = _review_snapshot(cur, scope, candidate_id, actor)
    payload = [review_digest, step_name]
    return candidate, evidence, applicability, sha256(json.dumps(payload).encode()).hexdigest()


def preview_approval(connection, *, organization_id, workspace_id, identity, candidate_id):
    """What an approver must read before voting: the change, its evidence and the chain so far."""
    from ruleledger.persistence.human_review import _passages
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity)
        loaded = _load(cur, scope, candidate_id)
        if loaded is None:
            raise ChainUnavailable('Approval unavailable')
        step = next((s.step.name for s in loaded['state'].active
                     if rules.can_vote(loaded['state'], s.step.name, actor, loaded['submitter'],
                                       frozenset(v.principal_id for v in loaded['votes'])) is None), None)
        if step is None:
            raise ChainUnavailable('Nothing is waiting for your approval on this change')
        candidate, evidence, applicability, digest = _digest(cur, scope, candidate_id, actor, step)
        claim_id, statement, start, end, submitter, _ = candidate
        return dict(candidate_id=candidate_id, step=step, acting_for=rules.acting_for(loaded['state'], step, actor),
                    statement=statement, valid_from=start, valid_to=end, submitted_by=submitter, applicability=applicability,
                    passages=_passages(cur, organization_id, evidence), chain=progress(cur, scope, candidate_id),
                    decision_digest=digest)


def vote(connection, *, organization_id, workspace_id, identity, candidate_id, step, decision_digest, approve, rationale):
    if type(approve) is not bool or not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise ChainUnavailable('An explicit decision and a reason are required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity)
        loaded = _load(cur, scope, candidate_id, lock=True)
        if loaded is None:
            raise ChainUnavailable('Approval unavailable')
        voted = frozenset(v.principal_id for v in loaded['votes'])
        reason = rules.can_vote(loaded['state'], step, actor, loaded['submitter'], voted)
        if reason:
            raise ChainUnavailable(reason)
        *_, digest = _digest(cur, scope, candidate_id, actor, step)
        if digest != decision_digest:
            raise ChainUnavailable('The change was edited; read it again')
        return record_vote(cur, scope, loaded, candidate_id, actor, step, approve, rationale, digest, 'app')


def record_vote(cur, scope, loaded, candidate_id, actor, step, approve, rationale, digest, via):
    """Store one checked vote, close the chain when it is decided, and reject the change on any rejection."""
    cur.execute("""INSERT INTO candidate_approval_votes (organization_id,workspace_id,candidate_id,principal_id,step_name,approve,
        on_behalf_of,rationale,review_digest,via) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (*scope, candidate_id, actor, step, approve, rules.acting_for(loaded['state'], step, actor), rationale.strip(), digest, via))
    after = _load(cur, scope, candidate_id)['state'].status
    if after != 'in_progress':
        cur.execute("""UPDATE candidate_chains SET status=%s,closed_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s
            AND candidate_id=%s""", (after, *scope, candidate_id))
    if after == 'rejected':
        from ruleledger.persistence.human_review import _event
        cur.execute("""UPDATE candidate_reviews SET status='rejected' WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s
            AND status='pending' RETURNING reviewer_id""", (*scope, candidate_id))
        row = cur.fetchone()
        if row is not None:
            _event(cur, scope, candidate_id, actor, row[0], 'rejected', f'Rejected at "{step}": {rationale.strip()}'[:2000], digest)
            from ruleledger.persistence import proposal_updates
            proposal_updates.change_decided(cur, scope, candidate_id, actor, False)
    audit(cur, scope, actor=actor, action='approval_vote', subject_type='candidate', subject_id=candidate_id,
          step=step, approve=approve, chain_status=after, via=via)
    return after


def delegate(connection, *, organization_id, workspace_id, identity, candidate_id, step, delegate_id, rationale):
    """A step member hands their vote on this change to someone else who may read its evidence."""
    if not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise ChainUnavailable('Rationale required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity)
        loaded = _load(cur, scope, candidate_id, lock=True)
        if loaded is None or loaded['state'].status != 'in_progress':
            raise ChainUnavailable('Approval unavailable')
        target = next((s for s in loaded['state'].steps if s.step.name == step), None)
        voted = {v.principal_id for v in loaded['votes']}
        if target is None or actor not in target.step.members or actor in target.delegates or actor in voted:
            raise ChainUnavailable('Only an approver who has not voted may delegate')
        if delegate_id in voted or delegate_id == loaded['submitter'] or delegate_id in target.step.members \
                or delegate_id in target.delegates.values() or not _active_members(cur, scope, [delegate_id]):
            raise ChainUnavailable('Choose another active owner or reviewer who has not taken part in this change')
        _review_snapshot(cur, scope, candidate_id, delegate_id)  # the delegate must be able to read the evidence
        cur.execute("""INSERT INTO candidate_approval_delegations (organization_id,workspace_id,candidate_id,step_name,principal_id,delegate_id,rationale)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""", (*scope, candidate_id, step, actor, delegate_id, rationale.strip()))
        audit(cur, scope, actor=actor, action='approval_delegated', subject_type='candidate', subject_id=candidate_id,
              step=step, delegate=delegate_id)


def my_approvals(connection, *, organization_id, workspace_id, identity, now=None):
    """Changes waiting for my vote now (as a member or a delegate), soonest due first."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity)
        zone = _zone(cur, scope)
        cur.execute('SELECT clock_timestamp()')
        now = utc_instant(now) if now is not None else cur.fetchone()[0]
        cur.execute("""SELECT DISTINCT k.candidate_id FROM candidate_chains k
            LEFT JOIN approval_chain_members m ON (m.organization_id,m.workspace_id,m.chain_id)=(k.organization_id,k.workspace_id,k.chain_id)
            LEFT JOIN candidate_step_members r ON (r.organization_id,r.workspace_id,r.candidate_id)=(k.organization_id,k.workspace_id,k.candidate_id)
            LEFT JOIN candidate_approval_delegations d ON (d.organization_id,d.workspace_id,d.candidate_id)=(k.organization_id,k.workspace_id,k.candidate_id)
            WHERE k.organization_id=%s AND k.workspace_id=%s AND k.status='in_progress' AND (m.principal_id=%s OR r.principal_id=%s OR d.delegate_id=%s)
            ORDER BY k.candidate_id LIMIT 200""", (*scope, actor, actor, actor))
        out = []
        for (candidate_id,) in cur.fetchall():
            loaded = _load(cur, scope, candidate_id)
            voted = frozenset(v.principal_id for v in loaded['votes'])
            for s in loaded['state'].active:
                if rules.can_vote(loaded['state'], s.step.name, actor, loaded['submitter'], voted) is None:
                    due = _due(s, zone)
                    out.append(dict(candidate_id=candidate_id, step=s.step.name, acting_for=rules.acting_for(loaded['state'], s.step.name, actor),
                                    due_at=due, overdue=bool(due and now > due)))
        return sorted(out, key=lambda item: (item['due_at'] is None, item['due_at'] or now))


def process_alerts(connection, organization_id, now=None):
    """Worker: record that a step opened, a reminder at half the deadline and an escalation once it has passed. Idempotent."""
    recorded = 0
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('SELECT clock_timestamp()')
        now = utc_instant(now) if now is not None else cur.fetchone()[0]
        cur.execute("""SELECT workspace_id,candidate_id FROM candidate_chains WHERE organization_id=%s AND status='in_progress'
            ORDER BY started_at LIMIT 500""", (organization_id,))
        for workspace_id, candidate_id in cur.fetchall():
            scope = (organization_id, workspace_id)
            loaded = _load(cur, scope, candidate_id)
            zone = _zone(cur, scope)
            for s in loaded['state'].active:
                due = _due(s, zone)
                start = utc_instant(s.active_since)
                for kind, when in (('opened', start), ('reminder', start + (due - start) / 2), ('escalation', due)):
                    if now >= when:
                        cur.execute("""INSERT INTO candidate_step_alerts (organization_id,workspace_id,candidate_id,step_name,kind,due_at)
                            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (*scope, candidate_id, s.step.name, kind, due))
                        recorded += cur.rowcount
    return recorded


def pending_alerts(connection, *, organization_id, workspace_id, identity):
    """Owner: escalations and reminders raised, newest first, with who they go to."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT a.candidate_id,a.step_name,a.kind,a.due_at,a.recorded_at,s.escalate_to,
                CASE WHEN s.members_from='fixed' THEN
                (SELECT array_agg(m.principal_id ORDER BY m.principal_id) FROM approval_chain_members m
                 WHERE (m.organization_id,m.workspace_id,m.chain_id,m.step_name)=(s.organization_id,s.workspace_id,s.chain_id,s.name))
                ELSE (SELECT array_agg(r.principal_id ORDER BY r.principal_id) FROM candidate_step_members r
                 WHERE (r.organization_id,r.workspace_id,r.candidate_id,r.step_name)=(a.organization_id,a.workspace_id,a.candidate_id,a.step_name)) END
            FROM candidate_step_alerts a JOIN candidate_chains k ON (k.organization_id,k.workspace_id,k.candidate_id)=(a.organization_id,a.workspace_id,a.candidate_id)
            JOIN approval_chain_steps s ON (s.organization_id,s.workspace_id,s.chain_id,s.name)=(k.organization_id,k.workspace_id,k.chain_id,a.step_name)
            WHERE a.organization_id=%s AND a.workspace_id=%s AND k.status='in_progress' ORDER BY a.recorded_at DESC LIMIT 200""", scope)
        return [dict(candidate_id=c, step=s, kind=k, due_at=d, raised_at=r,
                     notify=[e] if k == 'escalation' and e else list(m or ())) for c, s, k, d, r, e, m in cur.fetchall()]
