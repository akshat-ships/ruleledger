"""What happened to what I sent in (M49): a message, meeting, expert reply, know-how or upload I contributed, and the
rule changes I put forward, each followed to where it is now.

Any workspace member sees only their own items. Rule text appears only when the person may open the evidence behind
it, as everywhere else; otherwise the item says that a change exists and where it stands. People are named, so the
proposer knows who holds it. A rejection's reason is shown, because "why not" is what makes the next proposal better.
"""

from __future__ import annotations

from datetime import timedelta

from ruleledger.persistence import approval_chains as chains
from ruleledger.persistence import people
from ruleledger.persistence.authorization import evidence_accessible

DAYS = 90
LIMIT = 50
SUBMISSION_KINDS = {'forwarded_message': 'message', 'meeting_transcript': 'meeting', 'expert_reply': 'expert_reply',
                    'know_how': 'know_how'}


def my_proposals(connection, *, organization_id, workspace_id, identity, now=None):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        me = chains._actor(cur, scope, identity, ('employee', 'reviewer', 'owner'))
        if now is None:
            cur.execute('SELECT clock_timestamp()')
            now = cur.fetchone()[0]
        since = now - timedelta(days=DAYS)
        named = set()
        sent = _submissions(cur, scope, me, since) + _uploads(cur, scope, me, since)
        sent.sort(key=lambda item: item['sent_at'], reverse=True)
        sent = sent[:LIMIT]
        seen = set()
        for item in sent:
            item.update(found_waiting=0, changes=[])
            if item.pop('source_id', None) is not None:
                item.update(_from_source(cur, scope, me, item['_source'], now, named, seen))
            item.pop('_source', None)
            named.update(p for p in (item.get('decided_by'),) if p)
        changes = _my_changes(cur, scope, me, since, now, named, seen)
        names = people.names(cur, organization_id, workspace_id, named)
        for item in sent + changes:
            _name(item, names)
        # What changed since they last looked (M53): the item itself, or a change made from it, has an unseen update.
        from ruleledger.persistence.proposal_updates import unseen
        fresh = unseen(cur, scope, me)
        for item in sent:
            for change in item['changes']:
                change['new'] = change['candidate_id'] in fresh
            item['new'] = item['id'] in fresh or any(c['new'] for c in item['changes'])
        for change in changes:
            change['new'] = change['candidate_id'] in fresh
        return dict(days=DAYS, sent=sent, changes=changes, unseen=len(fresh))


def _submissions(cur, scope, me, since):
    cur.execute("""SELECT s.id,s.kind,s.title,s.submitted_at,s.status,s.decided_by,s.decided_at,s.rationale,r.source_id,q.status
        FROM knowledge_submissions s
        LEFT JOIN quarantined_uploads q ON (q.organization_id,q.workspace_id,q.id)=(s.organization_id,s.workspace_id,s.upload_id)
        LEFT JOIN quarantine_releases r ON (r.organization_id,r.workspace_id,r.upload_id)=(s.organization_id,s.workspace_id,s.upload_id)
        WHERE s.organization_id=%s AND s.workspace_id=%s AND s.author_id=%s AND s.submitted_at>=%s
        ORDER BY s.submitted_at DESC LIMIT %s""", (*scope, me, since, LIMIT))
    out = []
    for sid, kind, title, at, status, by, decided_at, rationale, source, upload in cur.fetchall():
        state = ('waiting_owner' if status == 'pending' else 'not_taken' if status == 'rejected'
                 else 'read' if source else 'checking')
        out.append(dict(id=sid, kind=SUBMISSION_KINDS.get(kind, kind), title=title, sent_at=at, status=state,
                        decided_by=by, decided_at=decided_at, note=rationale if status == 'rejected' else None,
                        source_id=source, _source=source))
    return out


def _uploads(cur, scope, me, since):
    """Documents I uploaded myself; an upload made when an owner took in someone's submission belongs to that submission."""
    cur.execute("""SELECT q.id,q.title,q.submitted_at,r.source_id FROM quarantined_uploads q
        LEFT JOIN quarantine_releases r ON (r.organization_id,r.workspace_id,r.upload_id)=(q.organization_id,q.workspace_id,q.id)
        WHERE q.organization_id=%s AND q.workspace_id=%s AND q.submitted_by=%s AND q.submitted_at>=%s
          AND NOT EXISTS (SELECT 1 FROM knowledge_submissions s WHERE (s.organization_id,s.workspace_id,s.upload_id)=(q.organization_id,q.workspace_id,q.id))
        ORDER BY q.submitted_at DESC LIMIT %s""", (*scope, me, since, LIMIT))
    return [dict(id=uid, kind='upload', title=title, sent_at=at, status='read' if source else 'checking', decided_by=None,
                 decided_at=None, note=None, source_id=source, _source=source) for uid, title, at, source in cur.fetchall()]


def _from_source(cur, scope, me, source_id, now, named, seen):
    """What came out of a source once it was read: possible rules still waiting for the owner, and changes made from it."""
    cur.execute("""SELECT (SELECT count(*) FROM extraction_proposals WHERE organization_id=%s AND workspace_id=%s AND source_id=%s
            AND candidate_id IS NULL)
          + (SELECT count(*) FROM extraction_drops WHERE organization_id=%s AND workspace_id=%s AND source_id=%s AND decided_at IS NULL)""",
                (*scope, source_id) * 2)
    waiting = cur.fetchone()[0]  # possible rules, and items the model couldn't check, both waiting for the owner
    # Whether finding rules in it is still going on (M58), so "nothing came out of it" is said only once it's finished.
    cur.execute("""SELECT bool_or(status IN ('queued','running')),count(*) FROM extraction_jobs
        WHERE organization_id=%s AND workspace_id=%s AND source_id=%s""", (*scope, source_id))
    busy, jobs = cur.fetchone()
    extraction = 'reading' if busy else 'done' if jobs else None
    cur.execute("""SELECT DISTINCT c.id,c.submitted_at FROM candidates c JOIN candidate_evidence e
        ON (e.organization_id,e.workspace_id,e.candidate_id)=(c.organization_id,c.workspace_id,c.id)
        WHERE c.organization_id=%s AND c.workspace_id=%s AND e.source_id=%s ORDER BY c.submitted_at""", (*scope, source_id))
    changes = []
    for (candidate_id, _at) in cur.fetchall():
        seen.add(candidate_id)
        changes.append(_stage(cur, scope, me, candidate_id, now, named))
    return dict(found_waiting=waiting, changes=changes, extraction=extraction)


def _my_changes(cur, scope, me, since, now, named, seen):
    """Rule changes I put forward myself (staged from a proposal, a rule edit, a retirement), not already shown above."""
    cur.execute("""SELECT id FROM candidates WHERE organization_id=%s AND workspace_id=%s AND submitted_by=%s AND submitted_at>=%s
        ORDER BY submitted_at DESC LIMIT %s""", (*scope, me, since, LIMIT))
    return [_stage(cur, scope, me, cid, now, named) for (cid,) in cur.fetchall() if cid not in seen]


def _stage(cur, scope, me, candidate_id, now, named):
    """Where one change is: waiting to be sent for review, in an approval chain, with the final reviewer, published, or
    not approved (with the reason)."""
    cur.execute("""SELECT c.statement,c.kind,c.submitted_at,r.status,r.reviewer_id,p.recorded_at,g.change_size FROM candidates c
        LEFT JOIN candidate_reviews r ON (r.organization_id,r.workspace_id,r.candidate_id)=(c.organization_id,c.workspace_id,c.id)
        LEFT JOIN publications p ON (p.organization_id,p.workspace_id,p.candidate_id)=(c.organization_id,c.workspace_id,c.id)
        LEFT JOIN candidate_routing g ON (g.organization_id,g.workspace_id,g.candidate_id)=(c.organization_id,c.workspace_id,c.id)
        WHERE c.organization_id=%s AND c.workspace_id=%s AND c.id=%s""", (*scope, candidate_id))
    statement, kind, submitted_at, review, reviewer, published_at, size = cur.fetchone()
    cur.execute("""SELECT source_id,revision_id,locator FROM candidate_evidence WHERE organization_id=%s AND workspace_id=%s
        AND candidate_id=%s""", (*scope, candidate_id))
    evidence = cur.fetchall()
    readable = bool(evidence) and evidence_accessible(cur, scope[0], me, evidence)
    out = dict(candidate_id=candidate_id, statement=statement if readable else None, retirement=kind == 'retirement',
               size=size, proposed_at=submitted_at, waiting_on=[], due_at=None, reason=None, at=None)
    if published_at is not None:
        return {**out, 'stage': 'published', 'at': published_at}
    if review == 'corroborated':
        cur.execute("""SELECT recorded_at FROM candidate_review_events WHERE organization_id=%s AND workspace_id=%s
            AND candidate_id=%s AND action='corroborated' ORDER BY recorded_at DESC LIMIT 1""", (*scope, candidate_id))
        at = cur.fetchone()
        return {**out, 'stage': 'corroborated', 'at': at[0] if at else None}
    if review == 'rejected':
        cur.execute("""SELECT rationale,recorded_at FROM candidate_review_events WHERE organization_id=%s AND workspace_id=%s
            AND candidate_id=%s AND action='rejected' ORDER BY recorded_at DESC LIMIT 1""", (*scope, candidate_id))
        reason, at = cur.fetchone() or (None, None)
        return {**out, 'stage': 'not_approved', 'reason': reason, 'at': at}
    if review is None:
        return {**out, 'stage': 'waiting_to_send'}
    chain = chains.progress(cur, scope, candidate_id, now=now)
    if chain is not None and chain['status'] == 'in_progress':
        active = [s for s in chain['steps'] if s['status'] == 'active']
        holders = sorted({m for s in active for m in s['members'] if not any(v['principal_id'] == m for v in s['votes'])})
        named.update(holders)
        due = min((s['due_at'] for s in active if s.get('due_at')), default=None)
        return {**out, 'stage': 'in_approval', 'step': ', '.join(s['name'] for s in active), 'waiting_on': holders, 'due_at': due}
    named.add(reviewer)
    return {**out, 'stage': 'final_review', 'waiting_on': [reviewer]}


def _name(item, names):
    if item.get('decided_by'):
        item['decided_by_name'] = names.get(item['decided_by'], item['decided_by'])
    for change in item.get('changes', [item] if 'stage' in item else []):
        change['waiting_on'] = [names.get(p, p) for p in change['waiting_on']]
