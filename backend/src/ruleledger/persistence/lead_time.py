"""Lead time per rule change, read from timestamps the product already records (M12).

Owner only. Counts every change in the workspace, including ones on sources the owner cannot read, because the
clock is about the process, not the content; for those the statement is withheld.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ruleledger.domain import lead_time as clock
from ruleledger.persistence import approval_chains as chains
from ruleledger.persistence.actors import workspace_owner
from ruleledger.persistence.authorization import evidence_accessible

MAX_DAYS = 366
WITHHELD = 'A change on a source you cannot read'


def _steps(loaded) -> tuple[clock.StepTiming, ...]:
    if loaded is None:
        return ()
    out = []
    for s in loaded['state'].steps:
        approvals = sorted(v.at for v in loaded['votes'] if v.step == s.step.name and v.approve)
        approved = approvals[s.step.required - 1] if s.status == 'approved' and len(approvals) >= s.step.required else None
        if s.active_since is not None:
            out.append(clock.StepTiming(s.step.name, s.step.position, s.active_since, approved))
    return tuple(out)


def _said(cur, scope, candidate_id, submitted_at):
    """(said, noticed): the earliest mention in the change's case, and when Ruleledger opened that case."""
    cur.execute("""SELECT first_mention_at,opened_at FROM change_cases WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s""",
                (*scope, candidate_id))
    row = cur.fetchone()
    if row:
        return min(row[0], submitted_at), row[1]
    cur.execute("""SELECT min(effective_reference) FROM extraction_proposals WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s""",
                (*scope, candidate_id))
    first = cur.fetchone()[0]
    return (min(first, submitted_at), first) if first else (submitted_at, None)


def _readable(cur, scope, owner, candidate_id):
    cur.execute("""SELECT source_id,revision_id,locator FROM candidate_evidence WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s""",
                (*scope, candidate_id))
    evidence = cur.fetchall()
    return bool(evidence) and evidence_accessible(cur, scope[0], owner, evidence)


def lead_times(connection, *, organization_id, workspace_id, identity, days=90, now=None):
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ValueError('days must be between 1 and 366')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_owner(cur, scope, identity)
        if now is None:
            cur.execute('SELECT clock_timestamp()')
            now = cur.fetchone()[0]
        since = now - timedelta(days=days)
        cur.execute("""SELECT c.id,c.statement,c.submitted_at,p.id,p.recorded_at,r.status FROM candidates c
            JOIN candidate_reviews r ON (r.organization_id,r.workspace_id,r.candidate_id)=(c.organization_id,c.workspace_id,c.id)
            LEFT JOIN publications p ON (p.organization_id,p.workspace_id,p.candidate_id)=(c.organization_id,c.workspace_id,c.id)
            WHERE c.organization_id=%s AND c.workspace_id=%s AND (p.recorded_at>=%s OR (p.id IS NULL AND r.status='pending'))
            ORDER BY c.submitted_at LIMIT 2000""", (*scope, since))
        rows = cur.fetchall()
        timelines, in_flight = [], []
        for candidate_id, statement, submitted, publication_id, published, status in rows:
            said, noticed = _said(cur, scope, candidate_id, submitted)
            notified, acknowledged = (), ()
            if publication_id:
                cur.execute("""SELECT n.principal_id,min(n.created_at),min(a.acknowledged_at) FROM notifications n
                    LEFT JOIN change_acknowledgements a ON (a.organization_id,a.workspace_id,a.publication_id,a.principal_id)
                        =(n.organization_id,n.workspace_id,n.publication_id,n.principal_id)
                    WHERE n.organization_id=%s AND n.workspace_id=%s AND n.publication_id=%s GROUP BY n.principal_id""", (*scope, publication_id))
                people = cur.fetchall()
                notified = tuple(at for _, at, _ in people)
                acknowledged = tuple(ack for _, _, ack in people if ack is not None)
            loaded = chains._load(cur, scope, candidate_id)
            shown = statement if _readable(cur, scope, owner, candidate_id) else WITHHELD
            t = clock.Timeline(publication_id or candidate_id, shown, said, submitted, published, _steps(loaded), notified, acknowledged, noticed)
            if published is not None:
                timelines.append(t)
            else:
                active = [s.step.name for s in loaded['state'].active] if loaded and loaded['state'].status == 'in_progress' else []
                in_flight.append(dict(candidate_id=candidate_id, statement=shown, said_at=said, age_hours=clock.hours(said, now),
                                      waiting_on=active or ['final review']))
        cur.execute("""SELECT count(*),min(first_mention_at) FROM change_cases WHERE organization_id=%s AND workspace_id=%s AND status='open'
            AND last_mention_at>=%s""", (*scope, since))
        open_cases, oldest = cur.fetchone()
        changes = [dict(change_id=t.change_id, statement=t.statement, said_at=t.said_at, noticed_at=t.noticed_at, staged_at=t.staged_at,
                        published_at=t.published_at, lead_hours=clock.lead_hours(t), waited_longest=clock.waited_longest(t),
                        segments=[dict(name=n, hours=h) for n, h in clock.segments(t)],
                        notified=len(t.notified), acknowledged=len(t.acknowledged), adopted_at=clock.adopted_at(t))
                   for t in timelines]
        changes.sort(key=lambda c: c['lead_hours'] or 0, reverse=True)
        return dict(days=days, since=since, summary=clock.summary(timelines), changes=changes[:200],
                    in_flight=sorted(in_flight, key=lambda c: c['age_hours'] or 0, reverse=True)[:100],
                    not_yet_proposed=dict(open_cases=open_cases, oldest_said_at=oldest))
