"""Whether people can trust the answers, read from data the product already keeps (ADR-107).

For owners, per workspace and period: how many questions were answered or found not covered, what share of rated
answers people marked "not right" (week by week, beside how many changes were published that week, so a bad change
shows as a rise after a publish wave), and how long questions sent to an expert waited for a reply. Counts only: no
question text, no names, nothing about who rated what.
"""

from datetime import timedelta
import statistics

from ruleledger.persistence.actors import workspace_actor

MAX_DAYS = 366


def _hours(values):
    return round(values, 1) if values is not None else None


def _p90(values):
    ordered = sorted(values)
    return ordered[max(0, int(len(ordered) * 0.9 + 0.5) - 1)] if ordered else None


def answer_trust(connection, *, organization_id, workspace_id, identity, days=90, now=None):
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ValueError('days must be between 1 and 366')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        workspace_actor(cur, scope, identity, ('owner',))
        if now is None:
            cur.execute('SELECT clock_timestamp()')
            now = cur.fetchone()[0]
        since = now - timedelta(days=days)
        cur.execute("""SELECT count(*) FILTER (WHERE status='answered'),count(*) FILTER (WHERE status='needs_review'),
                count(*) FILTER (WHERE status='failed')
            FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s AND created_at>=%s AND created_at<%s""", (*scope, since, now))
        answered, not_covered, failed = cur.fetchone()
        # Weeks start on Monday (ISO); the current week is partial.
        cur.execute("""WITH weeks AS (SELECT generate_series(date_trunc('week',%(s)s::timestamptz),date_trunc('week',%(n)s::timestamptz),interval '1 week') AS w)
            SELECT w,
                (SELECT count(*) FROM answer_jobs j WHERE j.organization_id=%(o)s AND j.workspace_id=%(ws)s AND j.status='answered'
                    AND j.created_at>=greatest(w,%(s)s) AND j.created_at<least(w+interval '1 week',%(n)s)),
                (SELECT count(*) FILTER (WHERE f.helpful) FROM answer_feedback f WHERE f.organization_id=%(o)s AND f.workspace_id=%(ws)s
                    AND f.recorded_at>=greatest(w,%(s)s) AND f.recorded_at<least(w+interval '1 week',%(n)s)),
                (SELECT count(*) FILTER (WHERE NOT f.helpful) FROM answer_feedback f WHERE f.organization_id=%(o)s AND f.workspace_id=%(ws)s
                    AND f.recorded_at>=greatest(w,%(s)s) AND f.recorded_at<least(w+interval '1 week',%(n)s)),
                (SELECT count(*) FROM publications p WHERE p.organization_id=%(o)s AND p.workspace_id=%(ws)s
                    AND p.recorded_at>=greatest(w,%(s)s) AND p.recorded_at<least(w+interval '1 week',%(n)s))
            FROM weeks ORDER BY w""", dict(o=organization_id, ws=workspace_id, s=since, n=now))
        weeks = [{'week_start': w.date().isoformat(), 'answered': a, 'helpful': h, 'not_right': nr, 'published': p,
                  'not_right_share': round(nr / (h + nr), 3) if h + nr else None} for w, a, h, nr, p in cur.fetchall()]
        cur.execute("""SELECT assigned_at,resolved_at FROM question_reviews
            WHERE organization_id=%s AND workspace_id=%s AND (assigned_at>=%s OR resolved_at IS NULL)""", (*scope, since))
        reviews = cur.fetchall()
    waited = [(done - asked).total_seconds() / 3600 for asked, done in reviews if done is not None and asked >= since]
    waiting = [(now - asked).total_seconds() / 3600 for asked, done in reviews if done is None]
    helpful, not_right = sum(w['helpful'] for w in weeks), sum(w['not_right'] for w in weeks)
    return {'days': days,
            'answers': {'answered': answered, 'not_covered': not_covered, 'failed': failed,
                        'not_covered_share': round(not_covered / (answered + not_covered), 3) if answered + not_covered else None},
            'feedback': {'helpful': helpful, 'not_right': not_right, 'rated_share': round((helpful + not_right) / answered, 3) if answered else None,
                         'not_right_share': round(not_right / (helpful + not_right), 3) if helpful + not_right else None},
            'experts': {'replied': len(waited), 'median_hours': _hours(statistics.median(waited)) if waited else None,
                        'p90_hours': _hours(_p90(waited)), 'waiting': len(waiting), 'oldest_waiting_hours': _hours(max(waiting)) if waiting else None},
            'weeks': weeks}
