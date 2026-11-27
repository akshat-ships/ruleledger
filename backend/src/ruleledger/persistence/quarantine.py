"""Bounded inert document intake; release and parsing are separate boundaries."""

from hashlib import sha256
import re
from uuid import uuid4

from ruleledger.persistence.human_review import _actor
from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.ingestion.documents import DOCX,XLSX,PPTX

MAX_BYTES = 65536
MAX_BINARY_BYTES = MAX_PAYLOAD
BINARY_MEDIA = {'application/pdf':b'%PDF-',DOCX:b'PK\x03\x04',XLSX:b'PK\x03\x04',PPTX:b'PK\x03\x04'}
MAX_WORKSPACE = 50
MAX_ORGANIZATION = 200
MAX_WORKSPACE_BYTES = 32*1024*1024
MAX_ORGANIZATION_BYTES = 128*1024*1024


class UploadConflict(ValueError):
    pass


class UploadLimit(ValueError):
    pass


def validate_upload(*, title, media_type, content, request_key, authorized):
    if (authorized is not True or not isinstance(title, str) or not title.strip() or len(title)>200
            or any(ord(c)<32 or ord(c)==127 for c in title)
            or media_type not in ('text/plain','text/markdown') or not isinstance(content, str) or not content.strip()
            or not isinstance(request_key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',request_key)
            or any(ord(c)<32 and c not in '\t\r\n' or ord(c)==127 for c in content)):
        raise ValueError('Invalid upload')
    try:
        payload=content.encode('utf-8')
    except UnicodeError:
        raise ValueError('Invalid text encoding') from None
    if not 0<len(payload)<=MAX_BYTES:
        raise ValueError('Invalid upload size')
    return title.strip(),payload


def submit_upload(connection, *, organization_id, workspace_id, identity, title, media_type, content, request_key, authorized):
    title,payload=validate_upload(title=title,media_type=media_type,content=content,request_key=request_key,authorized=authorized)
    return _submit(connection,organization_id=organization_id,workspace_id=workspace_id,identity=identity,title=title,media_type=media_type,payload=payload,request_key=request_key)


def submit_binary_upload(connection, *, organization_id,workspace_id,identity,title,media_type,payload,request_key,authorized):
    # Check only bounded identity/format hints; never decompress or parse here.
    title,_=validate_upload(title=title,media_type='text/plain',content='validation',request_key=request_key,authorized=authorized)
    if (not isinstance(media_type,str) or media_type not in BINARY_MEDIA or not isinstance(payload,bytes)
            or not 0<len(payload)<=MAX_BINARY_BYTES or not payload.startswith(BINARY_MEDIA[media_type])):
        raise ValueError('Invalid binary upload')
    return _submit(connection,organization_id=organization_id,workspace_id=workspace_id,identity=identity,title=title,media_type=media_type,payload=payload,request_key=request_key)


def _submit(connection, *, organization_id,workspace_id,identity,title,media_type,payload,request_key):
    digest=sha256(payload).hexdigest()
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=_actor(cur,scope,identity,('owner',))
        # Serialize quota admission across all uploaders/workspaces of this organization.
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('ruleledger:quarantine:'+organization_id,))
        cur.execute('''SELECT id,title,media_type,content_sha256,status FROM quarantined_uploads
            WHERE organization_id=%s AND workspace_id=%s AND submitted_by=%s AND request_key=%s''',(*scope,actor,request_key))
        previous=cur.fetchone()
        if previous:
            if previous[1:4]!=(title,media_type,digest):
                raise UploadConflict('Upload key conflict')
            return {'upload_id':previous[0],'status':previous[4]}
        cur.execute('''SELECT count(*),count(*) FILTER (WHERE workspace_id=%s),
            COALESCE(sum(octet_length(payload)),0),COALESCE(sum(octet_length(payload)) FILTER (WHERE workspace_id=%s),0)
            FROM quarantined_uploads WHERE organization_id=%s''',(workspace_id,workspace_id,organization_id))
        org_count,workspace_count,org_bytes,workspace_bytes=cur.fetchone()
        if (org_count>=MAX_ORGANIZATION or workspace_count>=MAX_WORKSPACE or
                org_bytes+len(payload)>MAX_ORGANIZATION_BYTES or workspace_bytes+len(payload)>MAX_WORKSPACE_BYTES):
            raise UploadLimit('Quarantine intake limit')
        upload_id=str(uuid4())
        cur.execute('''INSERT INTO quarantined_uploads (organization_id,workspace_id,id,submitted_by,request_key,title,media_type,payload,content_sha256)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(*scope,upload_id,actor,request_key,title,media_type,payload,digest))
        cur.execute('INSERT INTO screening_jobs (organization_id,workspace_id,upload_id) VALUES (%s,%s,%s)',(*scope,upload_id))
        return {'upload_id':upload_id,'status':'quarantined'}


def list_uploads(connection, *, organization_id, workspace_id, identity):
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=_actor(cur,scope,identity,('owner',))
        cur.execute('''SELECT u.id,u.title,u.media_type,octet_length(u.payload),u.submitted_at,u.status,
            COALESCE(s.verdict,'pending'),CASE WHEN d.approved THEN 'approved_for_release' WHEN d.approved=false THEN 'rejected'
            WHEN a.reviewer_id IS NOT NULL THEN 'assigned' ELSE 'not_assigned' END,s.id,j.status,j.attempts FROM quarantined_uploads u LEFT JOIN LATERAL (
                SELECT id,verdict FROM quarantine_scan_receipts r WHERE (r.organization_id,r.workspace_id,r.upload_id,r.content_sha256)=
                (u.organization_id,u.workspace_id,u.id,u.content_sha256) ORDER BY completed_at DESC,id DESC LIMIT 1
            ) s ON true LEFT JOIN quarantine_reviews a ON (a.organization_id,a.workspace_id,a.upload_id,a.receipt_id)=(u.organization_id,u.workspace_id,u.id,s.id)
            LEFT JOIN quarantine_review_decisions d ON (d.organization_id,d.workspace_id,d.upload_id,d.receipt_id)=(u.organization_id,u.workspace_id,u.id,s.id)
            LEFT JOIN screening_jobs j ON (j.organization_id,j.workspace_id,j.upload_id)=(u.organization_id,u.workspace_id,u.id)
            WHERE u.organization_id=%s AND u.workspace_id=%s AND u.submitted_by=%s ORDER BY u.submitted_at DESC,u.id LIMIT 50''',(*scope,actor))
        return [{'upload_id':r[0],'title':r[1],'media_type':r[2],'size_bytes':r[3],'submitted_at':r[4],'status':r[5],'screening_status':r[6],'review_status':r[7],'receipt_id':r[8],'scan_job_status':r[9] or 'not_queued','scan_attempts':r[10] or 0} for r in cur.fetchall()]
