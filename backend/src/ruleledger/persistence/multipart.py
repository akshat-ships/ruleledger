"""Bounded resumable document parts; final admission uses the existing quarantine gate."""

from hashlib import sha256
import re
from uuid import uuid4

from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.publication import PublicationRejected
from ruleledger.persistence.quarantine import _admit,validate_upload,submit_binary_upload,BINARY_MEDIA,MAX_BINARY_BYTES,UploadConflict
from ruleledger.ingestion.evidence_objects import ObjectStorageError

PART_SIZE=262144


def start_upload(connection,*,organization_id,workspace_id,identity,title,media_type,request_key,authorized,size_bytes,content_sha256,object_store=None,require_object_storage=False):
    title,_=validate_upload(title=title,media_type='text/plain',content='validation',request_key=request_key,authorized=authorized)
    if media_type not in BINARY_MEDIA or type(size_bytes) is not int or not 1<=size_bytes<=MAX_BINARY_BYTES or not re.fullmatch('[a-f0-9]{64}',content_sha256):
        raise ValueError('Invalid multipart metadata')
    if require_object_storage and object_store is None:raise ObjectStorageError('Quarantine storage unavailable')
    bucket=object_store.bucket if object_store is not None else None
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor,previous,reserved=_admit(cur,scope,identity,title,media_type,content_sha256,size_bytes,request_key,bucket)
        if previous:return previous
        upload_id=reserved or str(uuid4())
        if reserved is None:
            cur.execute('''INSERT INTO upload_reservations (organization_id,workspace_id,id,submitted_by,request_key,title,media_type,content_sha256,size_bytes,bucket,transport)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'multipart')''',(*scope,upload_id,actor,request_key,title,media_type,content_sha256,size_bytes,bucket))
        return _status(cur,(*scope,upload_id),actor)


def _reservation(cur,scope,actor):
    cur.execute('''SELECT title,media_type,request_key,size_bytes,content_sha256,bucket FROM upload_reservations
        WHERE (organization_id,workspace_id,id)=(%s,%s,%s) AND submitted_by=%s AND transport='multipart' ''',(*scope,actor))
    row=cur.fetchone()
    if row is None:raise PublicationRejected('Upload unavailable')
    return row


def _status(cur,scope,actor):
    row=_reservation(cur,scope,actor)
    cur.execute('SELECT status FROM quarantined_uploads WHERE (organization_id,workspace_id,id)=(%s,%s,%s)',scope)
    complete=cur.fetchone()
    if complete:return {'upload_id':scope[2],'status':complete[0]}
    cur.execute('SELECT part_index FROM upload_parts WHERE (organization_id,workspace_id,upload_id)=(%s,%s,%s) ORDER BY part_index',scope)
    return {'upload_id':scope[2],'status':'pending','size_bytes':row[3],'part_size':PART_SIZE,'received_parts':[r[0] for r in cur.fetchall()]}


def upload_status(connection,*,organization_id,workspace_id,identity,upload_id):
    with connection.transaction(),connection.cursor() as cur:
        actor=workspace_actor(cur,(organization_id,workspace_id),identity,('owner',))
        return _status(cur,(organization_id,workspace_id,upload_id),actor)


def _expected(size,index):
    if type(index) is not int or index<0 or index*PART_SIZE>=size:raise ValueError('Invalid part index')
    return min(PART_SIZE,size-index*PART_SIZE)


def put_part(connection,*,organization_id,workspace_id,identity,upload_id,part_index,payload,content_sha256):
    scope=(organization_id,workspace_id,upload_id)
    if not isinstance(payload,bytes) or sha256(payload).hexdigest()!=content_sha256:raise ValueError('Invalid part digest')
    with connection.transaction(),connection.cursor() as cur:
        actor=workspace_actor(cur,scope[:2],identity,('owner',))
        cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('ruleledger:multipart:'+':'.join(scope),))
        row=_reservation(cur,scope,actor)
        if len(payload)!=_expected(row[3],part_index):raise ValueError('Invalid part size')
        status=_status(cur,scope,actor)
        if status['status']!='pending':return status
        cur.execute('''INSERT INTO upload_parts (organization_id,workspace_id,upload_id,part_index,content_sha256,payload)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING part_index''',(*scope,part_index,content_sha256,payload))
        if cur.fetchone() is None:
            cur.execute('SELECT content_sha256,payload FROM upload_parts WHERE (organization_id,workspace_id,upload_id,part_index)=(%s,%s,%s,%s)',(*scope,part_index))
            previous=cur.fetchone()
            if previous is None or previous[0]!=content_sha256 or bytes(previous[1])!=payload:raise UploadConflict('Upload part conflict')
        return _status(cur,scope,actor)


def complete_upload(connection,*,organization_id,workspace_id,identity,upload_id,object_store=None,require_object_storage=False):
    scope=(organization_id,workspace_id,upload_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=workspace_actor(cur,scope[:2],identity,('owner',))
        row=_reservation(cur,scope,actor)
        status=_status(cur,scope,actor)
        if status['status']!='pending':return status
        cur.execute('SELECT part_index,content_sha256,payload FROM upload_parts WHERE (organization_id,workspace_id,upload_id)=(%s,%s,%s) ORDER BY part_index',scope)
        parts=cur.fetchall()
        if len(parts)!=(row[3]+PART_SIZE-1)//PART_SIZE:raise UploadConflict('Upload parts incomplete')
        data=bytearray()
        for i,(index,digest,payload) in enumerate(parts):
            if index!=i or len(payload)!=_expected(row[3],i) or sha256(payload).hexdigest()!=digest:raise UploadConflict('Upload part integrity mismatch')
            data.extend(payload)
        if len(data)!=row[3] or sha256(data).hexdigest()!=row[4]:raise UploadConflict('Upload integrity mismatch')
    return submit_binary_upload(connection,organization_id=organization_id,workspace_id=workspace_id,identity=identity,
        title=row[0],media_type=row[1],request_key=row[2],payload=bytes(data),authorized=True,object_store=object_store,require_object_storage=require_object_storage,expected_upload_id=upload_id)
