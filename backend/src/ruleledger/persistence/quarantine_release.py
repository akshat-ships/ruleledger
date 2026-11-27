"""Trusted release transaction. No HTTP caller may invoke this without a separately provisioned release role."""

from ruleledger.ingestion.intake import register_revision
from ruleledger.persistence.human_review import _actor
from ruleledger.persistence.publication import PublicationRejected
from ruleledger.persistence.quarantine_review import _active,_eligible,_lock


def release_upload(connection, *, organization_id,workspace_id,identity,upload_id,receipt_id,authorized,reviewer_access):
    if authorized is not True or type(reviewer_access) is not bool:
        raise ValueError('Explicit processing and access authorization required')
    scope=(organization_id,workspace_id,upload_id)
    with connection.transaction(),connection.cursor() as cur:
        owner=_actor(cur,scope[:2],identity,('owner',))
        _lock(cur,scope)
        cur.execute('''SELECT receipt_id,released_by,source_id,revision_id,reviewer_access FROM quarantine_releases
            WHERE (organization_id,workspace_id,upload_id)=(%s,%s,%s)''',scope)
        prior=cur.fetchone()
        if prior:
            if (prior[0],prior[1],prior[4])!=(receipt_id,owner,reviewer_access):
                raise PublicationRejected('Upload release unavailable')
            return {'status':'released','source_id':prior[2],'revision_id':prior[3]}
        row=_eligible(cur,scope)
        if row[0]!=owner or row[5]!=receipt_id:
            raise PublicationRejected('Upload release unavailable')
        cur.execute('''SELECT a.reviewer_id FROM quarantine_reviews a JOIN quarantine_review_decisions d
            USING (organization_id,workspace_id,upload_id,receipt_id)
            WHERE (a.organization_id,a.workspace_id,a.upload_id,a.receipt_id)=(%s,%s,%s,%s)
              AND a.assigned_by=%s AND a.reviewer_id<>%s AND d.approved
              AND (%s IN ('text/plain','text/markdown') OR d.reviewed_original)''',(*scope,receipt_id,owner,owner,row[2]))
        reviewed=cur.fetchone()
        if reviewed is None:
            raise PublicationRejected('Upload release unavailable')
        reviewer=reviewed[0]
        _active(cur,scope,reviewer,('owner','reviewer'))
        source_id='manual:'+upload_id
        revision_id=row[4]
        # Inline bounded text is staging only; no implicit storage provider fallback.
        if not register_revision(connection,organization_id=organization_id,workspace_id=workspace_id,source_id=source_id,
                origin_uri=source_id,revision_id=revision_id,media_type=row[2],payload=bytes(row[3])):
            raise PublicationRejected('Unexpected existing source revision')
        for principal in (owner,reviewer) if reviewer_access else (owner,):
            cur.execute('''INSERT INTO revision_access_grants (organization_id,source_id,revision_id,principal_id,expires_at)
                VALUES (%s,%s,%s,%s,clock_timestamp()+interval '24 hours')''',(organization_id,source_id,revision_id,principal))
        cur.execute('''INSERT INTO quarantine_releases (organization_id,workspace_id,upload_id,receipt_id,released_by,source_id,revision_id,reviewer_access)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',(*scope,receipt_id,owner,source_id,revision_id,reviewer_access))
        cur.execute('''UPDATE quarantined_uploads SET status='released' WHERE (organization_id,workspace_id,id)=(%s,%s,%s)
            AND status='quarantined' RETURNING id''',scope)
        if cur.fetchone() is None:
            raise PublicationRejected('Upload release unavailable')
        return {'status':'released','source_id':source_id,'revision_id':revision_id}
