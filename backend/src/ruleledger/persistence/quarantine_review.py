"""Explicit independent admission review; no ingestion or publication authority."""

from ruleledger.ingestion.quarantine_objects import QuarantineContent
from ruleledger.ingestion.evidence_objects import ObjectStorageError

from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.publication import PublicationRejected


def _lock(cur,scope):
    cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('ruleledger:screen:'+':'.join(scope),))


def _eligible(cur,scope):
    cur.execute('''SELECT u.submitted_by,u.title,u.media_type,u.payload,u.content_sha256,r.id,u.object_bucket,u.object_key,u.object_version,u.object_size
        FROM quarantined_uploads u JOIN LATERAL (
            SELECT id,verdict,scanner_id,completed_at,content_sha256 FROM quarantine_scan_receipts s
            WHERE (s.organization_id,s.workspace_id,s.upload_id)=(u.organization_id,u.workspace_id,u.id)
            ORDER BY completed_at DESC,id DESC LIMIT 1
        ) r ON true WHERE (u.organization_id,u.workspace_id,u.id)=(%s,%s,%s)
        AND u.status='quarantined' AND r.verdict='clean' AND r.scanner_id='clamav-local'
        AND r.content_sha256=u.content_sha256 AND r.completed_at>clock_timestamp()-interval '24 hours'
        AND NOT EXISTS (SELECT 1 FROM quarantine_scan_receipts s WHERE
            (s.organization_id,s.workspace_id,s.upload_id)=(u.organization_id,u.workspace_id,u.id) AND s.verdict='blocked')''',scope)
    row=cur.fetchone()
    if row is None:
        raise PublicationRejected('Upload review unavailable')
    try:
        content=QuarantineContent.from_row(scope,row[3],row[4],*row[6:])
    except ObjectStorageError:
        raise PublicationRejected('Upload review unavailable') from None
    return (*row[:3],content,*row[4:6])


def _active(cur,scope,principal,roles):
    cur.execute('''SELECT 1 FROM workspace_memberships m JOIN principals p
        ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s AND m.active AND p.active
        AND m.role=ANY(%s) FOR SHARE OF m,p''',(*scope[:2],principal,list(roles)))
    if cur.fetchone() is None:
        raise PublicationRejected('Upload review unavailable')


def assign_upload_review(connection, *, organization_id,workspace_id,identity,upload_id,reviewer_id,authorized):
    if authorized is not True:
        raise ValueError('Explicit reviewer sharing authorization required')
    scope=(organization_id,workspace_id,upload_id)
    with connection.transaction(),connection.cursor() as cur:
        owner=workspace_actor(cur,scope[:2],identity,('owner',))
        _lock(cur,scope)
        row=_eligible(cur,scope)
        if row[0]!=owner or reviewer_id==owner:
            raise PublicationRejected('Upload review unavailable')
        _active(cur,scope,reviewer_id,('owner','reviewer'))
        cur.execute('''INSERT INTO quarantine_reviews (organization_id,workspace_id,upload_id,receipt_id,assigned_by,reviewer_id)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING reviewer_id''',(*scope,row[5],owner,reviewer_id))
        if cur.fetchone() is None:
            cur.execute('SELECT reviewer_id FROM quarantine_reviews WHERE (organization_id,workspace_id,upload_id,receipt_id)=(%s,%s,%s,%s)',(*scope,row[5]))
            if cur.fetchone()[0]!=reviewer_id:
                raise PublicationRejected('Upload review unavailable')
        return {'receipt_id':row[5],'status':'assigned'}


def _review(cur,scope,identity,receipt_id):
    actor=workspace_actor(cur,scope[:2],identity,('owner','reviewer'))
    _lock(cur,scope)
    row=_eligible(cur,scope)
    if row[5]!=receipt_id or row[0]==actor:
        raise PublicationRejected('Upload review unavailable')
    cur.execute('''SELECT assigned_by FROM quarantine_reviews WHERE
        (organization_id,workspace_id,upload_id,receipt_id)=(%s,%s,%s,%s) AND reviewer_id=%s''',(*scope,receipt_id,actor))
    assignment=cur.fetchone()
    if assignment is None or assignment[0]!=row[0]:
        raise PublicationRejected('Upload review unavailable')
    _active(cur,scope,row[0],('owner',))
    return row


def _review_original(connection,scope,identity,receipt_id,object_store):
    with connection.transaction(),connection.cursor() as cur:
        row=_review(cur,scope,identity,receipt_id)
    if row[3].reference is not None and (not connection.autocommit or connection.info.transaction_status.name!='IDLE'):
        raise ObjectStorageError('Object review requires idle connection')
    payload=row[3].load(scope,object_store)
    with connection.transaction(),connection.cursor() as cur:
        if _review(cur,scope,identity,receipt_id)!=row:
            raise PublicationRejected('Upload review unavailable')
    return row,payload


def preview_upload_review(connection, *, organization_id,workspace_id,identity,upload_id,receipt_id,object_store=None):
    row,payload=_review_original(connection,(organization_id,workspace_id,upload_id),identity,receipt_id,object_store)
    binary=row[2] not in ('text/plain','text/markdown')
    return {'upload_id':upload_id,'receipt_id':receipt_id,'title':row[1],'media_type':row[2],
        'content':None if binary else payload.decode('utf-8'),'binary':binary,'size_bytes':row[3].size,'content_sha256':row[4]}


def download_review_original(connection, *, organization_id,workspace_id,identity,upload_id,receipt_id,object_store=None):
    from ruleledger.persistence.quarantine import BINARY_MEDIA
    row,payload=_review_original(connection,(organization_id,workspace_id,upload_id),identity,receipt_id,object_store)
    if row[2] not in BINARY_MEDIA:
        raise PublicationRejected('Original unavailable')
    return row[2],payload


def decide_upload_review(connection, *, organization_id,workspace_id,identity,upload_id,receipt_id,approved,rationale,reviewed_original=False):
    if type(approved) is not bool or type(reviewed_original) is not bool or not isinstance(rationale,str) or not 1<=len(rationale.strip())<=2000:
        raise ValueError('Explicit decision and rationale required')
    scope=(organization_id,workspace_id,upload_id)
    with connection.transaction(),connection.cursor() as cur:
        row=_review(cur,scope,identity,receipt_id)
        if approved and row[2] not in ('text/plain','text/markdown') and not reviewed_original:
            raise ValueError('Explicit original-document review required')
        cur.execute('''INSERT INTO quarantine_review_decisions (organization_id,workspace_id,upload_id,receipt_id,approved,rationale,reviewed_original)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING approved''',(*scope,receipt_id,approved,rationale.strip(),reviewed_original))
        if cur.fetchone() is None:
            cur.execute('SELECT approved,rationale,reviewed_original FROM quarantine_review_decisions WHERE (organization_id,workspace_id,upload_id,receipt_id)=(%s,%s,%s,%s)',(*scope,receipt_id))
            if cur.fetchone()!=(approved,rationale.strip(),reviewed_original):
                raise PublicationRejected('Upload decision unavailable')
        return {'status':'approved_for_release' if approved else 'rejected','receipt_id':receipt_id}


def list_upload_reviews(connection, *, organization_id,workspace_id,identity):
    with connection.transaction(),connection.cursor() as cur:
        actor=workspace_actor(cur,(organization_id,workspace_id),identity,('owner','reviewer'))
        cur.execute('''SELECT a.upload_id,a.receipt_id FROM quarantine_reviews a LEFT JOIN quarantine_review_decisions d
            USING (organization_id,workspace_id,upload_id,receipt_id) WHERE a.organization_id=%s AND a.workspace_id=%s
            AND a.reviewer_id=%s AND d.upload_id IS NULL ORDER BY a.assigned_at DESC LIMIT 50''',(organization_id,workspace_id,actor))
        return [{'upload_id':r[0],'receipt_id':r[1]} for r in cur.fetchall()]
