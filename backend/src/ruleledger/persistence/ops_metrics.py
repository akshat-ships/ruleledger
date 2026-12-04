"""Operational snapshot of one organization, computed from the database (the source of truth for every queue).

Read-only, counts and ages only. Runs as the worker role, which can read every table used here. Upload screening
runs under its own role and is not included.
"""

UNITS = {
    'answers_queued': 'Count', 'answers_running': 'Count', 'answers_oldest_queued_seconds': 'Seconds',
    'answers_retried_1h': 'Count', 'answers_failed_1h': 'Count', 'answers_needs_review_1h': 'Count', 'answers_1h': 'Count',
    'ingestion_backlog': 'Count', 'ingestion_failed': 'Count', 'extraction_backlog': 'Count', 'extraction_failed': 'Count',
    'index_backlog': 'Count', 'notifications_pending': 'Count', 'notifications_oldest_pending_seconds': 'Seconds',
    'teams_replies_pending': 'Count', 'teams_replies_failed_1h': 'Count',
    'model_calls_1h': 'Count', 'model_calls_uncertain_1h': 'Count', 'budget_used_ratio': 'None',
}


def snapshot(connection, organization_id) -> dict:
    org = (organization_id,)
    one = lambda sql, params=org: connection.execute(sql, params).fetchone()  # noqa: E731
    answers = one('''SELECT count(*) FILTER (WHERE status='queued'), count(*) FILTER (WHERE status='running'),
            coalesce(extract(epoch FROM clock_timestamp()-min(available_at) FILTER (WHERE status='queued')),0),
            count(*) FILTER (WHERE attempts>1 AND created_at>clock_timestamp()-interval '1 hour'),
            count(*) FILTER (WHERE status='failed' AND created_at>clock_timestamp()-interval '1 hour'),
            count(*) FILTER (WHERE status='needs_review' AND created_at>clock_timestamp()-interval '1 hour'),
            count(*) FILTER (WHERE created_at>clock_timestamp()-interval '1 hour')
        FROM answer_jobs WHERE organization_id=%s''')
    ingestion = one('''SELECT count(*) FILTER (WHERE status IN ('queued','running')), count(*) FILTER (WHERE status='failed')
        FROM ingestion_jobs WHERE organization_id=%s''')
    extraction = one('''SELECT count(*) FILTER (WHERE status IN ('queued','running')), count(*) FILTER (WHERE status='failed')
        FROM extraction_jobs WHERE organization_id=%s''')
    index = one('''SELECT count(*) FROM claim_versions v WHERE v.organization_id=%s AND v.purged_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM claim_embeddings e WHERE e.organization_id=v.organization_id AND e.workspace_id=v.workspace_id AND e.version_id=v.id)''')
    notifications = one('''SELECT count(*), coalesce(extract(epoch FROM clock_timestamp()-min(created_at)),0)
        FROM notifications WHERE organization_id=%s AND status='pending' ''')
    teams = one('''SELECT count(*) FILTER (WHERE status='pending'), count(*) FILTER (WHERE status='failed' AND created_at>clock_timestamp()-interval '1 hour')
        FROM teams_replies WHERE organization_id=%s''')
    usage = one('''SELECT count(*) FILTER (WHERE created_at>clock_timestamp()-interval '1 hour'),
            count(*) FILTER (WHERE status IN ('uncertain','overrun') AND created_at>clock_timestamp()-interval '1 hour'),
            coalesce(sum(charged) FILTER (WHERE created_at>=date_trunc('month',clock_timestamp())),0)
        FROM inference_usage WHERE organization_id=%s''')
    limit = one('SELECT monthly_limit FROM inference_budgets WHERE organization_id=%s')
    return {
        'answers_queued': answers[0], 'answers_running': answers[1], 'answers_oldest_queued_seconds': round(float(answers[2]), 1),
        'answers_retried_1h': answers[3], 'answers_failed_1h': answers[4], 'answers_needs_review_1h': answers[5], 'answers_1h': answers[6],
        'ingestion_backlog': ingestion[0], 'ingestion_failed': ingestion[1], 'extraction_backlog': extraction[0], 'extraction_failed': extraction[1],
        'index_backlog': index[0], 'notifications_pending': notifications[0], 'notifications_oldest_pending_seconds': round(float(notifications[1]), 1),
        'teams_replies_pending': teams[0], 'teams_replies_failed_1h': teams[1],
        'model_calls_1h': usage[0], 'model_calls_uncertain_1h': usage[1],
        'budget_used_ratio': round(float(usage[2]) / limit[0], 4) if limit and limit[0] else None,
    }
