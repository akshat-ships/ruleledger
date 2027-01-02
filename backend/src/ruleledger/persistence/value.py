"""The Value page (M50, ADR-121): one view of what Ruleledger did for a team, and whether it beat the way they worked
before. Counts and durations only; never rule text, message text or names.

- The funnel: messages read, set aside as noise, possible rule changes, proposals found, sent for review, approved and
  live, not approved; plus conflicting and outdated rules the background scan flagged.
- Outcomes: questions answered from the rules, questions that needed an expert, how answers were rated, and how long
  a decision took to become a live rule.
- The baseline: numbers the owner measured before the pilot, each compared with Ruleledger's own measurement now.
  Where Ruleledger can't measure (rework), the owner records the later number too and it is labelled as theirs.
  Time saved is an estimate and says how it was worked out.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from ruleledger.persistence import approval_chains as chains
from ruleledger.persistence import lead_time
from ruleledger.persistence.actors import workspace_owner
from ruleledger.persistence.audit import record as audit
from ruleledger.persistence.publication import PublicationRejected

MAX_DAYS = 366
METRICS = {
    'lookup_minutes': 'Minutes to find the current rule',
    'expert_questions_per_week': 'Questions sent to an expert each week',
    'decision_to_live_days': 'Days from a decision to the SOP being updated',
    'rework_per_month': 'Items reworked each month because an outdated rule was followed',
}


class BaselineRejected(chains.ChainUnavailable):
    """A baseline that can't be recorded; the message is fixed text."""


def value_report(connection, *, organization_id, workspace_id, identity, days=90, now=None):
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ValueError('days must be between 1 and 366')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        workspace_owner(cur, scope, identity)
        if now is None:
            cur.execute('SELECT clock_timestamp()')
            now = cur.fetchone()[0]
        since = now - timedelta(days=days)
        funnel = _funnel(cur, scope, since, now)
        outcomes = _outcomes(cur, scope, since, now)
        baselines = _baselines(cur, scope)
    lead = lead_time.lead_times(connection, organization_id=organization_id, workspace_id=workspace_id, identity=identity,
                                days=days, now=now)['summary']
    outcomes.update(published_with_timeline=lead['published'], decision_to_live_hours_median=lead['lead_hours_median'],
                    live_within_one_day=lead['within_one_day'])
    return dict(days=days, since=since, until=now, funnel=funnel, outcomes=outcomes,
                comparison=_compare(baselines, outcomes, days))


def _count(cur, sql, params):
    cur.execute(sql, params)
    return cur.fetchone()[0]


def _funnel(cur, scope, since, now):
    p = (*scope, since, now)
    cur.execute("""SELECT count(*),count(*) FILTER (WHERE label IN ('noise','spoof')),count(*) FILTER (WHERE label IN ('decision','proposal','practice')),
            count(*) FILTER (WHERE label='question') FROM message_triage
        WHERE organization_id=%s AND workspace_id=%s AND decided_at>=%s AND decided_at<%s""", p)
    read, noise, possible, questions = cur.fetchone()
    documents = _count(cur, """SELECT count(*) FROM quarantine_releases WHERE organization_id=%s AND workspace_id=%s
        AND released_at>=%s AND released_at<%s""", p)
    proposals = _count(cur, """SELECT count(*) FROM extraction_proposals x JOIN extraction_runs r
        ON (r.organization_id,r.workspace_id,r.id)=(x.organization_id,x.workspace_id,x.run_id)
        WHERE x.organization_id=%s AND x.workspace_id=%s AND r.created_at>=%s AND r.created_at<%s""", p)
    sent = _count(cur, """SELECT count(*) FROM candidates WHERE organization_id=%s AND workspace_id=%s AND submitted_at>=%s AND submitted_at<%s""", p)
    live = _count(cur, """SELECT count(*) FROM publications WHERE organization_id=%s AND workspace_id=%s AND recorded_at>=%s AND recorded_at<%s""", p)
    rejected = _count(cur, """SELECT count(DISTINCT candidate_id) FROM candidate_review_events WHERE organization_id=%s AND workspace_id=%s
        AND action='rejected' AND recorded_at>=%s AND recorded_at<%s""", p)
    cur.execute("""SELECT count(*) FILTER (WHERE kind='value_disagreement'),count(*) FILTER (WHERE kind='outdated_source') FROM knowledge_findings
        WHERE organization_id=%s AND workspace_id=%s AND first_seen>=%s AND first_seen<%s""", p)
    conflicts, outdated = cur.fetchone()
    return dict(messages_read=read, documents_read=documents, set_aside_as_noise=noise, possible_changes=possible,
                questions_in_chat=questions, proposals_found=proposals, sent_for_review=sent, approved_live=live,
                not_approved=rejected, conflicts_flagged=conflicts, outdated_flagged=outdated)


def _outcomes(cur, scope, since, now):
    p = (*scope, since, now)
    cur.execute("""SELECT count(*) FILTER (WHERE status='answered'),count(*) FILTER (WHERE status='needs_review') FROM answer_jobs
        WHERE organization_id=%s AND workspace_id=%s AND created_at>=%s AND created_at<%s""", p)
    answered, not_covered = cur.fetchone()
    to_experts = _count(cur, """SELECT count(*) FROM question_reviews WHERE organization_id=%s AND workspace_id=%s
        AND assigned_at>=%s AND assigned_at<%s""", p)
    cur.execute("""SELECT count(*) FILTER (WHERE helpful),count(*) FILTER (WHERE NOT helpful) FROM answer_feedback
        WHERE organization_id=%s AND workspace_id=%s AND recorded_at>=%s AND recorded_at<%s""", p)
    helpful, not_right = cur.fetchone()
    return dict(answered_from_rules=answered, not_covered=not_covered, sent_to_experts=to_experts, rated_helpful=helpful,
                rated_not_right=not_right,
                helpful_share=round(helpful / (helpful + not_right), 3) if helpful + not_right else None)


def _baselines(cur, scope):
    cur.execute("""SELECT metric,before_value,before_basis,measured_on,now_value,now_measured_on,set_at FROM value_baselines
        WHERE organization_id=%s AND workspace_id=%s""", scope)
    return {m: dict(before=float(b), basis=basis, measured_on=on, now_recorded=float(n) if n is not None else None,
                    now_measured_on=non, set_at=at) for m, b, basis, on, n, non, at in cur.fetchall()}


def _compare(baselines, outcomes, days):
    """Each metric: the owner's before, Ruleledger's now (or the owner's, labelled), and the difference."""
    weeks = days / 7
    measured = {
        'expert_questions_per_week': round(outcomes['sent_to_experts'] / weeks, 2),
        'decision_to_live_days': round(outcomes['decision_to_live_hours_median'] / 24, 2)
        if outcomes.get('decision_to_live_hours_median') is not None else None,
    }
    out = []
    for metric, label in METRICS.items():
        b = baselines.get(metric)
        now_value, now_source = None, None
        if metric in measured and measured[metric] is not None:
            now_value, now_source = measured[metric], 'ruleledger'
        elif b and b['now_recorded'] is not None:
            now_value, now_source = b['now_recorded'], 'owner'
        row = dict(metric=metric, label=label, before=b['before'] if b else None, basis=b['basis'] if b else None,
                   measured_on=b['measured_on'] if b else None, now=now_value, now_source=now_source,
                   now_measured_on=b['now_measured_on'] if b and now_source == 'owner' else None,
                   change=round(now_value - b['before'], 2) if b and now_value is not None else None)
        if metric == 'lookup_minutes':
            row['now_note'] = 'Not measured inside Ruleledger: answers do not record how long a person spent looking.'
            if b:
                row['estimate'] = dict(hours_saved=round(outcomes['answered_from_rules'] * b['before'] / 60, 1),
                                       formula='questions answered from the rules × your minutes per lookup ÷ 60')
        out.append(row)
    return out


def set_baseline(connection, *, organization_id, workspace_id, identity, metric, before, basis, measured_on,
                 now_value=None, now_measured_on=None):
    """Owner: record a before-pilot measurement (and, for rework only, the later one)."""
    if metric not in METRICS:
        raise BaselineRejected('Unknown measure')
    if metric != 'rework_per_month' and now_value is not None:
        raise BaselineRejected('Ruleledger measures this one itself')
    if (now_value is None) != (now_measured_on is None):
        raise BaselineRejected('Give the later number with the date it was measured')
    for v in (before, now_value):
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float, Decimal)) or not 0 <= v <= 100000):
            raise BaselineRejected('Numbers between 0 and 100,000 only')
    if not isinstance(basis, str) or not 1 <= len(basis.strip()) <= 500:
        raise BaselineRejected('Say how it was measured')
    if not isinstance(measured_on, date) or (now_measured_on is not None and now_measured_on < measured_on):
        raise BaselineRejected('The later measurement must come after the baseline')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_owner(cur, scope, identity)
        cur.execute("""INSERT INTO value_baselines (organization_id,workspace_id,metric,before_value,before_basis,measured_on,now_value,now_measured_on,set_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,metric) DO UPDATE SET before_value=EXCLUDED.before_value,
            before_basis=EXCLUDED.before_basis,measured_on=EXCLUDED.measured_on,now_value=EXCLUDED.now_value,
            now_measured_on=EXCLUDED.now_measured_on,set_by=EXCLUDED.set_by,set_at=clock_timestamp()""",
                    (*scope, metric, before, basis.strip(), measured_on, now_value, now_measured_on, owner))
        audit(cur, scope, actor=owner, action='set_value_baseline', subject_type='value_baseline', subject_id=metric,
              before=float(before), measured_on=measured_on.isoformat(), now=float(now_value) if now_value is not None else None)
    return {'metric': metric}


__all__ = ['BaselineRejected', 'METRICS', 'PublicationRejected', 'set_baseline', 'value_report']
