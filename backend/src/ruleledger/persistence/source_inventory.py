"""Owner-visible, permission-filtered ingestion and extraction progress."""

from ruleledger.persistence.actors import workspace_actor


_KIND = {'microsoft-drive': 'SharePoint or OneDrive', 'microsoft-teams-channel': 'Teams channel', 'microsoft-teams-transcripts': 'Meeting transcript',
         'microsoft-mailbox': 'Shared mailbox', 'slack-channel': 'Slack channel', 'google-drive': 'Google shared drive', 'gmail-label': 'Gmail'}


def _title(source_id, raw):
    """A name people recognise: the upload's title, the connection's name, or the forwarding address an email came to."""
    if isinstance(raw, str) and raw.startswith('Attachment, forwarding address: '):
        return 'Attachment to an email sent to ' + raw.split(': ', 1)[1]
    if isinstance(raw, str) and raw.startswith('Forwarding address: '):
        return 'Email sent to ' + raw.split(': ', 1)[1]
    if isinstance(raw, str) and raw.strip():
        return raw
    return 'An item from a connected source' if source_id.startswith('connector:') else None


def _kind(source_id, provider):
    if provider in _KIND:
        return _KIND[provider]
    if source_id.startswith('manual:email-'):
        return 'Email'
    if source_id.startswith('manual:'):
        return 'Upload'
    return 'Connected source' if source_id.startswith('connector:') else None


def source_names(cur, organization_id, workspace_id, source_ids):
    """source_id -> a name people recognise (or None), for sources already shown to the caller.

    Same naming as the source list; callers must have checked evidence access first, since a
    name alone can say what a document is about."""
    ids = sorted({i for i in source_ids if i})
    if not ids:
        return {}
    cur.execute('''SELECT w.source_id, COALESCE(u.title, xa.name, q.label, a.reason)
        FROM workspace_sources w
        LEFT JOIN quarantined_uploads u ON u.organization_id=w.organization_id AND u.workspace_id=w.workspace_id
            AND w.source_id='manual:'||u.id
        LEFT JOIN connector_attachments xa ON (xa.organization_id,xa.source_id)=(w.organization_id,w.source_id)
        LEFT JOIN connector_resources cr ON (cr.organization_id,cr.source_id)=(w.organization_id,w.source_id)
        LEFT JOIN connector_activations ca ON (ca.organization_id,ca.connection_id)=(cr.organization_id,COALESCE(cr.connection_id,xa.connection_id))
        LEFT JOIN connector_onboarding_requests q ON (q.organization_id,q.workspace_id,q.id)=(ca.organization_id,ca.workspace_id,ca.request_id)
        LEFT JOIN source_audiences a ON (a.organization_id,a.workspace_id,a.source_id)=(w.organization_id,w.workspace_id,w.source_id)
        WHERE w.organization_id=%s AND w.workspace_id=%s AND w.source_id = ANY(%s)''', (organization_id, workspace_id, ids))
    found = dict(cur.fetchall())
    return {i: _title(i, found.get(i)) for i in ids}


def list_revisions(connection, *, organization_id, workspace_id, identity, limit=50, offset=0):
    if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
        raise ValueError('Invalid inventory page')
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, (organization_id, workspace_id), identity, ('owner',))
        cur.execute('''SELECT r.source_id,r.id,r.received_at,j.status,j.attempts,j.error_code,
            CASE WHEN p.enabled IS DISTINCT FROM true THEN 'not_enabled'
                 WHEN j.status <> 'parsed' OR j.status IS NULL THEN 'awaiting_parse'
                 ELSE COALESCE(x.status,'awaiting_discovery') END AS extraction_status,
            CASE WHEN r.source_id LIKE 'connector:%%' THEN 'connection' ELSE COALESCE(a.audience,'undecided') END,
            COALESCE(u.title, xa.name, q.label, a.reason) AS title, COALESCE(q.provider, cc.provider)
            FROM workspace_sources w
            LEFT JOIN quarantined_uploads u ON u.organization_id=w.organization_id AND u.workspace_id=w.workspace_id
                AND w.source_id='manual:'||u.id
            LEFT JOIN connector_attachments xa ON (xa.organization_id,xa.source_id)=(w.organization_id,w.source_id)
            LEFT JOIN connector_resources cr ON (cr.organization_id,cr.source_id)=(w.organization_id,w.source_id)
            LEFT JOIN connector_connections cc ON (cc.organization_id,cc.id)=(cr.organization_id,COALESCE(cr.connection_id,xa.connection_id))
            LEFT JOIN connector_activations ca ON (ca.organization_id,ca.connection_id)=(cr.organization_id,COALESCE(cr.connection_id,xa.connection_id))
            LEFT JOIN connector_onboarding_requests q ON (q.organization_id,q.workspace_id,q.id)=(ca.organization_id,ca.workspace_id,ca.request_id)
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
        'extraction_status': r[6], 'audience': r[7], 'title': _title(r[0], r[8]), 'kind': _kind(r[0], r[9])} for r in rows[:limit]],
        'next_offset': offset+limit if len(rows)>limit and offset+limit<=100000 else None}
