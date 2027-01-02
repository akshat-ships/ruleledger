"""Bounded inert document intake; release and parsing are separate boundaries."""

from hashlib import sha256
import re
from uuid import uuid4,uuid5,NAMESPACE_URL
import json

from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.ingestion.communications import MEDIA_TYPES as COMMUNICATION_MEDIA, signature_ok as communication_signature_ok
from ruleledger.ingestion.documents import DOCX,XLSX,PPTX
from ruleledger.ingestion.evidence_objects import ObjectRef,ObjectStorageError
from ruleledger.ingestion.quarantine_objects import quarantine_source
from ruleledger.persistence.actors import workspace_actor

MAX_BYTES = 65536
MAX_BINARY_BYTES = MAX_PAYLOAD
BINARY_MEDIA = {'application/pdf':b'%PDF-',DOCX:b'PK\x03\x04',XLSX:b'PK\x03\x04',PPTX:b'PK\x03\x04',
                'image/png':b'\x89PNG\r\n\x1a\n','image/jpeg':b'\xff\xd8\xff','image/tiff':(b'II*\x00',b'MM\x00*'),
                **{media:None for media in COMMUNICATION_MEDIA}}  # None: checked by content signature


def media_signature_ok(media_type, payload):
    prefix = BINARY_MEDIA.get(media_type, b'')
    return communication_signature_ok(media_type,payload) if prefix is None else payload.startswith(prefix)
MAX_WORKSPACE = 50
MAX_ORGANIZATION = 200
MAX_WORKSPACE_BYTES = 256*1024*1024  # pending quarantine, not stored evidence; sized for 16 MiB scans (0066)
MAX_ORGANIZATION_BYTES = 1024*1024*1024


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


def submit_upload(connection, *, organization_id, workspace_id, identity, title, media_type, content, request_key, authorized,object_store=None,require_object_storage=False):
    title,payload=validate_upload(title=title,media_type=media_type,content=content,request_key=request_key,authorized=authorized)
    return _submit(connection,organization_id=organization_id,workspace_id=workspace_id,identity=identity,title=title,media_type=media_type,payload=payload,request_key=request_key,object_store=object_store,require_object_storage=require_object_storage)


def submit_binary_upload(connection, *, organization_id,workspace_id,identity,title,media_type,payload,request_key,authorized,object_store=None,require_object_storage=False,expected_upload_id=None):
    # Check only bounded identity/format hints; never decompress or parse here.
    title,_=validate_upload(title=title,media_type='text/plain',content='validation',request_key=request_key,authorized=authorized)
    if (not isinstance(media_type,str) or media_type not in BINARY_MEDIA or not isinstance(payload,bytes)
            or not 0<len(payload)<=MAX_BINARY_BYTES or not media_signature_ok(media_type,payload)):
        raise ValueError('Invalid binary upload')
    return _submit(connection,organization_id=organization_id,workspace_id=workspace_id,identity=identity,title=title,media_type=media_type,payload=payload,request_key=request_key,object_store=object_store,require_object_storage=require_object_storage,expected_upload_id=expected_upload_id)


def _admit(cur,scope,identity,title,media_type,digest,size,request_key,bucket=None):
        organization_id,workspace_id=scope
        actor=workspace_actor(cur,scope,identity,('owner',))
        # Serialize quota admission across all uploaders/workspaces of this organization.
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",('ruleledger:quarantine:'+organization_id,))
        cur.execute('''SELECT id,title,media_type,content_sha256,status FROM quarantined_uploads
            WHERE organization_id=%s AND workspace_id=%s AND submitted_by=%s AND request_key=%s''',(*scope,actor,request_key))
        previous=cur.fetchone()
        if previous:
            if previous[1:4]!=(title,media_type,digest):
                raise UploadConflict('Upload key conflict')
            return actor,{'upload_id':previous[0],'status':previous[4]},None
        cur.execute('''SELECT id,title,media_type,content_sha256,size_bytes,bucket FROM upload_reservations
            WHERE organization_id=%s AND workspace_id=%s AND submitted_by=%s AND request_key=%s''',(*scope,actor,request_key))
        reserved=cur.fetchone()
        if reserved:
            if reserved[1:]!=(title,media_type,digest,size,bucket):
                raise UploadConflict('Upload reservation conflict')
            return actor,None,reserved[0]
        cur.execute('''SELECT count(*),count(*) FILTER (WHERE workspace_id=%s),
            COALESCE(sum(COALESCE(octet_length(payload),object_size)),0),COALESCE(sum(COALESCE(octet_length(payload),object_size)) FILTER (WHERE workspace_id=%s),0)
            FROM quarantined_uploads WHERE organization_id=%s''',(workspace_id,workspace_id,organization_id))
        org_count,workspace_count,org_bytes,workspace_bytes=cur.fetchone()
        cur.execute('''SELECT count(*),count(*) FILTER (WHERE r.workspace_id=%s),COALESCE(sum(r.size_bytes),0),
            COALESCE(sum(r.size_bytes) FILTER (WHERE r.workspace_id=%s),0) FROM upload_reservations r
            WHERE r.organization_id=%s AND NOT EXISTS (SELECT 1 FROM quarantined_uploads u WHERE
            (u.organization_id,u.workspace_id,u.id)=(r.organization_id,r.workspace_id,r.id))''',(workspace_id,workspace_id,organization_id))
        reserved_org,reserved_workspace,reserved_bytes,reserved_workspace_bytes=cur.fetchone()
        org_count+=reserved_org;workspace_count+=reserved_workspace;org_bytes+=reserved_bytes;workspace_bytes+=reserved_workspace_bytes
        if (org_count>=MAX_ORGANIZATION or workspace_count>=MAX_WORKSPACE or
                org_bytes+size>MAX_ORGANIZATION_BYTES or workspace_bytes+size>MAX_WORKSPACE_BYTES):
            raise UploadLimit('Quarantine intake limit')
        return actor,None,None


def _submit(connection, *, organization_id,workspace_id,identity,title,media_type,payload,request_key,object_store=None,require_object_storage=False,expected_upload_id=None):
    if require_object_storage and object_store is None:
        raise ObjectStorageError('Quarantine storage unavailable')
    args=dict(organization_id=organization_id,workspace_id=workspace_id,identity=identity,title=title,media_type=media_type,payload=payload,request_key=request_key,object_store=object_store,expected_upload_id=expected_upload_id)
    if object_store is None:
        return _submit_locked(connection,**args)
    if not connection.autocommit or connection.info.transaction_status.name!='IDLE':
        raise ObjectStorageError('Object upload requires idle connection')
    # Serialize quota reservation across the bounded write without holding a SQL transaction.
    key='ruleledger:quarantine:'+organization_id
    connection.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))',(key,))
    try:
        return _submit_locked(connection,**args)
    finally:
        connection.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',(key,))


def _submit_locked(connection, *, organization_id,workspace_id,identity,title,media_type,payload,request_key,object_store,expected_upload_id):
    digest=sha256(payload).hexdigest()
    scope=(organization_id,workspace_id)
    ref=None;expected_actor=None;upload_id=str(uuid4())
    if object_store is not None:
        with connection.transaction(),connection.cursor() as cur:
            expected_actor,previous,reserved=_admit(cur,scope,identity,title,media_type,digest,len(payload),request_key,object_store.bucket)
            if expected_upload_id is not None and (previous['upload_id'] if previous else reserved)!=expected_upload_id:
                raise UploadConflict('Upload reservation unavailable')
            if previous:return previous
            upload_id=reserved or str(uuid5(NAMESPACE_URL,json.dumps(['ruleledger-quarantine',*scope,expected_actor,request_key],ensure_ascii=False)))
            if reserved is None:
                cur.execute('''INSERT INTO upload_reservations (organization_id,workspace_id,id,submitted_by,request_key,title,media_type,content_sha256,size_bytes,bucket)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(*scope,upload_id,expected_actor,request_key,title,media_type,digest,len(payload),object_store.bucket))
        source=quarantine_source(workspace_id,upload_id)
        ref=object_store.put(organization_id,source,digest,payload)
        if not isinstance(ref,ObjectRef) or not ref.matches(organization_id,source,digest,digest,len(payload)):
            raise ObjectStorageError('Quarantine object identity mismatch')
    with connection.transaction(),connection.cursor() as cur:
        actor,previous,reserved=_admit(cur,scope,identity,title,media_type,digest,len(payload),request_key,object_store.bucket if object_store is not None else None)
        if expected_upload_id is not None and (previous['upload_id'] if previous else reserved)!=expected_upload_id:
            raise UploadConflict('Upload reservation unavailable')
        if expected_actor is not None and actor!=expected_actor:
            raise ObjectStorageError('Upload identity changed')
        if previous:return previous
        if object_store is not None and reserved!=upload_id:
            raise ObjectStorageError('Upload reservation unavailable')
        if object_store is None and reserved is not None:
            upload_id=reserved
        cur.execute('''INSERT INTO quarantined_uploads (organization_id,workspace_id,id,submitted_by,request_key,title,media_type,payload,content_sha256,object_bucket,object_key,object_version,object_size)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(*scope,upload_id,actor,request_key,title,media_type,None if ref else payload,digest,
                *((ref.bucket,ref.key,ref.version,ref.size) if ref else (None,None,None,None))))
        cur.execute('INSERT INTO screening_jobs (organization_id,workspace_id,upload_id) VALUES (%s,%s,%s)',(*scope,upload_id))
        return {'upload_id':upload_id,'status':'quarantined'}


def list_upload_reservations(connection, *, organization_id,workspace_id,identity):
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=workspace_actor(cur,scope,identity,('owner',))
        cur.execute('''SELECT r.id,r.request_key,r.title,r.media_type,r.size_bytes,r.reserved_at,r.transport,r.bucket IS NOT NULL
            FROM upload_reservations r WHERE r.organization_id=%s AND r.workspace_id=%s AND r.submitted_by=%s
            AND NOT EXISTS (SELECT 1 FROM quarantined_uploads u WHERE
            (u.organization_id,u.workspace_id,u.id)=(r.organization_id,r.workspace_id,r.id)) ORDER BY r.reserved_at DESC LIMIT 50''',(*scope,actor))
        return [{'upload_id':r[0],'request_key':r[1],'title':r[2],'media_type':r[3],'size_bytes':r[4],'reserved_at':r[5],'transport':r[6],'object_required':r[7]} for r in cur.fetchall()]


def list_uploads(connection, *, organization_id, workspace_id, identity):
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=workspace_actor(cur,scope,identity,('owner',))
        cur.execute('''SELECT u.id,u.title,u.media_type,COALESCE(octet_length(u.payload),u.object_size),u.submitted_at,u.status,
            COALESCE(s.verdict,'pending'),CASE WHEN d.approved THEN 'approved_for_release' WHEN d.approved=false THEN 'rejected'
            WHEN a.reviewer_id IS NOT NULL THEN 'assigned' ELSE 'not_assigned' END,s.id,j.status,j.attempts FROM quarantined_uploads u LEFT JOIN LATERAL (
                SELECT id,verdict FROM quarantine_scan_receipts r WHERE (r.organization_id,r.workspace_id,r.upload_id,r.content_sha256)=
                (u.organization_id,u.workspace_id,u.id,u.content_sha256) ORDER BY completed_at DESC,id DESC LIMIT 1
            ) s ON true LEFT JOIN quarantine_reviews a ON (a.organization_id,a.workspace_id,a.upload_id,a.receipt_id)=(u.organization_id,u.workspace_id,u.id,s.id)
            LEFT JOIN quarantine_review_decisions d ON (d.organization_id,d.workspace_id,d.upload_id,d.receipt_id)=(u.organization_id,u.workspace_id,u.id,s.id)
            LEFT JOIN screening_jobs j ON (j.organization_id,j.workspace_id,j.upload_id)=(u.organization_id,u.workspace_id,u.id)
            WHERE u.organization_id=%s AND u.workspace_id=%s AND u.submitted_by=%s ORDER BY u.submitted_at DESC,u.id LIMIT 50''',(*scope,actor))
        return [{'upload_id':r[0],'title':r[1],'media_type':r[2],'size_bytes':r[3],'submitted_at':r[4],'status':r[5],'screening_status':r[6],'review_status':r[7],'receipt_id':r[8],'scan_job_status':r[9] or 'not_queued','scan_attempts':r[10] or 0} for r in cur.fetchall()]
