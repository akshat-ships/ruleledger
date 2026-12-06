"""Owner-visible, permission-filtered ingestion and extraction progress."""

from ruleledger.persistence.human_review import _actor


def list_revisions(connection, *, organization_id, workspace_id, identity, limit=50, offset=0):
    if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
        raise ValueError('Invalid inventory page')
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, (organization_id, workspace_id), identity, ('owner',))
        cur.execute('''SELECT r.source_id,r.id,r.received_at,j.status,j.attempts,j.error_code,
            CASE WHEN p.enabled IS DISTINCT FROM true THEN 'not_enabled'
                 WHEN j.status <> 'parsed' OR j.status IS NULL THEN 'awaiting_parse'
                 ELSE COALESCE(x.status,'awaiting_discovery') END AS extraction_status,
            CASE WHEN r.source_id LIKE 'connector:%%' THEN 'connection' ELSE COALESCE(a.audience,'undecided') END
            FROM workspace_sources w
            LEFT JOIN source_audiences a ON (a.organization_id,a.workspace_id,a.source_id)=(w.organization_id,w.workspace_id,w.source_id)
            JOIN source_revisions r ON (r.organization_id,r.source_id)=(w.organization_id,w.source_id)
            JOIN revision_access_grants g ON (g.organization_id,g.source_id,g.revision_id)=(r.organization_id,r.source_id,r.id)
            LEFT JOIN ingestion_jobs j ON (j.organization_id,j.source_id,j.revision_id)=(r.organization_id,r.source_id,r.id)
            LEFT JOIN extraction_policies p ON (p.organization_id,p.workspace_id)=(w.organization_id,w.workspace_id)
            LEFT JOIN extraction_jobs x ON (x.organization_id,x.workspace_id,x.source_id,x.revision_id,x.policy_generation)=
                (w.organization_id,w.workspace_id,r.source_id,r.id,p.generation)
            WHERE w.organization_id=%s AND w.workspace_id=%s AND g.principal_id=%s
              AND g.revoked_at IS NULL AND g.expires_at>statement_timestamp()
            ORDER BY r.received_at DESC,r.source_id,r.id LIMIT %s OFFSET %s''',
            (organization_id, workspace_id, owner, limit+1, offset))
        rows = cur.fetchall()
    return {'revisions': [{'source_id': r[0], 'revision_id': r[1], 'received_at': r[2],
        'parse_status': r[3] or 'not_queued', 'parse_attempts': r[4] or 0,
        'error_code': r[5] if r[5] in ('attempts_exhausted','parse_review_required','processing_error') else None,
        'extraction_status': r[6], 'audience': r[7]} for r in rows[:limit]],
        'next_offset': offset+limit if len(rows)>limit and offset+limit<=100000 else None}
