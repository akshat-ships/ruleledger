"""Review response targets, the overdue queue and the governance audit export (owners only).

Overdue items and audit rows carry identifiers, names, topic and rule names, roles, timestamps and rationales, never rule
statements or evidence text. The overdue queue lists only candidates whose evidence the owner
can read. Exporting the audit is itself audited.
"""



from ruleledger.domain.review_targets import DEFAULTS, add_working_days
from ruleledger.domain.temporal import utc_instant
from ruleledger.persistence.audit import record as audit
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.review_policy import evaluate as evaluate_policy

MAX_EXPORT = 10_000


class OperationsUnavailable(ValueError):
    pass


def _owner(cur, scope, identity):
    from ruleledger.persistence.human_review import _actor
    return _actor(cur, scope, identity, ('owner',))


def _targets(cur, scope):
    cur.execute('SELECT high_risk_days,normal_days FROM review_targets WHERE organization_id=%s AND workspace_id=%s', scope)
    row = cur.fetchone()
    return {'high': row[0], 'normal': row[1]} if row else dict(DEFAULTS)


def set_review_targets(connection, *, organization_id, workspace_id, identity, high_risk_days, normal_days):
    if not all(type(v) is int for v in (high_risk_days, normal_days)) or not 1 <= high_risk_days <= 30 or not 1 <= normal_days <= 60:
        raise OperationsUnavailable('Targets must be whole working days')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        cur.execute("""INSERT INTO review_targets (organization_id,workspace_id,high_risk_days,normal_days,set_by) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id) DO UPDATE SET high_risk_days=EXCLUDED.high_risk_days,normal_days=EXCLUDED.normal_days,
            set_by=EXCLUDED.set_by,set_at=clock_timestamp()""", (*scope, high_risk_days, normal_days, owner))
        audit(cur, scope, actor=owner, action='set_review_targets', subject_type='workspace', subject_id=workspace_id,
              high_risk_days=high_risk_days, normal_days=normal_days)


def review_queue(connection, *, organization_id, workspace_id, identity, now=None):
    """Pending candidate reviews with risk, due time and whether they are overdue, oldest due first."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        cur.execute('SELECT clock_timestamp()')
        now = utc_instant(now) if now is not None else cur.fetchone()[0]
        targets = _targets(cur, scope)
        cur.execute("""SELECT r.candidate_id,r.reviewer_id,(SELECT max(e.recorded_at) FROM candidate_review_events e
                WHERE (e.organization_id,e.workspace_id,e.candidate_id)=(r.organization_id,r.workspace_id,r.candidate_id) AND e.action='assigned'),
                t.label,c.label
            FROM candidate_reviews r
            JOIN candidates k ON (k.organization_id,k.workspace_id,k.id)=(r.organization_id,r.workspace_id,r.candidate_id)
            LEFT JOIN claim_catalog c ON (c.organization_id,c.workspace_id,c.claim_id)=(k.organization_id,k.workspace_id,k.claim_id)
            LEFT JOIN knowledge_topics t ON (t.organization_id,t.workspace_id,t.id)=(c.organization_id,c.workspace_id,c.topic_id)
            WHERE r.organization_id=%s AND r.workspace_id=%s AND r.status='pending'
            ORDER BY r.candidate_id LIMIT 1000""", scope)
        out = []
        for candidate_id, reviewer_id, assigned_at, topic, rule in cur.fetchall():
            cur.execute('SELECT source_id,revision_id,locator FROM candidate_evidence WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s',
                        (*scope, candidate_id))
            if assigned_at is None or not evidence_accessible(cur, organization_id, owner, cur.fetchall()):
                continue
            policy = evaluate_policy(cur, scope, candidate_id=candidate_id, reviewer_id=reviewer_id)
            due = add_working_days(assigned_at, targets[policy['risk']])
            out.append(dict(candidate_id=candidate_id, topic=topic, rule=rule, reviewer_id=reviewer_id, risk=policy['risk'], requires=policy['requires'],
                            reviewer_allowed=policy['allowed'], assigned_at=assigned_at, due_at=due, overdue=now > due,
                            waiting_hours=round((now - assigned_at).total_seconds() / 3600, 1)))
        from ruleledger.persistence.people import name_fields
        return sorted(name_fields(cur, organization_id, workspace_id, out, 'reviewer_id'), key=lambda item: item['due_at'])


def export_audit(connection, *, organization_id, workspace_id, identity, since, until, limit=MAX_EXPORT):
    """Governance actions in [since, until): administrative changes, review events and publications."""
    since, until = utc_instant(since), utc_instant(until)
    if until <= since or type(limit) is not int or not 0 < limit <= MAX_EXPORT:
        raise OperationsUnavailable('Invalid audit window')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        cur.execute("""SELECT * FROM (
                SELECT recorded_at,'governance' AS stream,action,actor_id,subject_type,subject_id,details FROM governance_audit
                    WHERE organization_id=%(o)s AND workspace_id=%(w)s AND recorded_at>=%(s)s AND recorded_at<%(u)s
                UNION ALL
                SELECT recorded_at,'review',action,actor_id,'candidate',candidate_id,
                    jsonb_build_object('reviewer',reviewer_id,'rationale',rationale,'review_digest',review_digest) FROM candidate_review_events
                    WHERE organization_id=%(o)s AND workspace_id=%(w)s AND recorded_at>=%(s)s AND recorded_at<%(u)s
                UNION ALL
                SELECT recorded_at,'publication','publish',approved_by,'candidate',candidate_id,
                    jsonb_build_object('publication',id,'review_digest',review_digest) FROM publications
                    WHERE organization_id=%(o)s AND workspace_id=%(w)s AND recorded_at>=%(s)s AND recorded_at<%(u)s
            ) entries ORDER BY recorded_at,stream,subject_id LIMIT %(n)s""",
            dict(o=organization_id, w=workspace_id, s=since, u=until, n=limit + 1))
        rows = cur.fetchall()
        if len(rows) > limit:
            raise OperationsUnavailable('Audit window too large; export a shorter period')
        audit(cur, scope, actor=owner, action='export_audit', subject_type='workspace', subject_id=workspace_id,
              since=since, until=until, rows=len(rows))
        return [dict(recorded_at=r[0], stream=r[1], action=r[2], actor=r[3], subject_type=r[4], subject_id=r[5], details=r[6])
                for r in rows]


