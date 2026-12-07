"""Internal source registration and durable bounded parser jobs.

Trusted worker/administrator callers only. This is not a customer upload API;
rights, malware screening, source ACL sync and S3 are outstanding gates.
"""

import threading
import time
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from ruleledger.ingestion.blocks import MAX_PAYLOAD, ParseReviewRequired
from ruleledger.ingestion.documents import parse_document
from ruleledger.ingestion.evidence_objects import ObjectRef


class IntakeRejected(ValueError):
    pass


# A parse holds its job for LEASE_SECONDS and renews while it works (ADR-104). The ceiling bounds how long a
# hung parser can keep a job: 2 minutes plus 1 minute per MiB, at most 15 minutes, after which renewal stops,
# the lease lapses and the job is retried like any lost attempt.
LEASE_SECONDS = 60
BASE_PARSE_SECONDS = 120
PARSE_SECONDS_PER_MIB = 60
MAX_PARSE_SECONDS = 900


def parse_ceiling(size: int) -> float:
    return min(MAX_PARSE_SECONDS, BASE_PARSE_SECONDS + PARSE_SECONDS_PER_MIB * size / (1024 * 1024))


@dataclass(frozen=True, slots=True)
class Lease:
    organization_id: str
    source_id: str
    revision_id: str
    token: str
    media_type: str
    payload: bytes | None
    object_ref: ObjectRef | None = None


def register_revision(connection, *, organization_id, workspace_id, source_id,
                      origin_uri, revision_id, media_type, payload: bytes, object_ref: ObjectRef | None = None) -> bool:
    """Atomically store evidence and queue; identical provider revision is idempotent.

    Identical content from distinct resources/revisions remains distinct evidence.
    No access grants or published knowledge are created.
    """
    if not all(isinstance(v, str) and v.strip() for v in (
        organization_id, workspace_id, source_id, origin_uri, revision_id, media_type
    )) or not isinstance(payload, bytes) or not 0 < len(payload) <= MAX_PAYLOAD:
        raise IntakeRejected('Invalid source revision')
    scope = (organization_id, source_id, revision_id)
    digest = sha256(payload).hexdigest()
    if object_ref is not None and not object_ref.matches(*scope,digest,len(payload)):
        raise IntakeRejected('Evidence object identity conflict')
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('INSERT INTO source_resources VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',
                    (organization_id, source_id, origin_uri))
        cur.execute('SELECT origin_uri FROM source_resources WHERE organization_id=%s AND id=%s FOR UPDATE',
                    (organization_id, source_id))
        if cur.fetchone()[0] != origin_uri:
            raise IntakeRejected('Source identity conflict')
        cur.execute('INSERT INTO workspace_sources VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',
                    (organization_id, workspace_id, source_id))
        cur.execute('SELECT content_sha256 FROM source_revisions WHERE organization_id=%s AND source_id=%s AND id=%s', scope)
        existing = cur.fetchone()
        if existing:
            cur.execute('SELECT media_type,payload,object_key,object_size FROM revision_payloads WHERE organization_id=%s AND source_id=%s AND revision_id=%s', scope)
            stored = cur.fetchone()
            if existing[0] != digest or stored is None or stored[0] != media_type or (stored[1] is not None and bytes(stored[1]) != payload) or (stored[1] is None and stored[3]!=len(payload)):
                raise IntakeRejected('Revision identity conflict')
            return False
        cur.execute('INSERT INTO source_revisions VALUES (%s,%s,%s,%s,clock_timestamp())', (*scope,digest))
        cur.execute('''INSERT INTO revision_payloads (organization_id,source_id,revision_id,media_type,payload,object_bucket,object_key,object_version,object_size)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(*scope,media_type,None if object_ref else payload,
            *( (object_ref.bucket,object_ref.key,object_ref.version,object_ref.size) if object_ref else (None,None,None,None))))
        cur.execute('INSERT INTO ingestion_jobs (organization_id,source_id,revision_id) VALUES (%s,%s,%s)', scope)
        return True


def claim_job(connection, organization_id: str) -> Lease | None:
    token = str(uuid4())
    with connection.transaction(), connection.cursor() as cur:
        cur.execute("""UPDATE ingestion_jobs SET status='failed',lease_token=NULL,lease_until=NULL,error_code='attempts_exhausted'
            WHERE organization_id=%s AND status='running' AND lease_until<=clock_timestamp() AND attempts>=3""", (organization_id,))
        cur.execute("""SELECT source_id,revision_id FROM ingestion_jobs WHERE organization_id=%s AND attempts<3 AND
            ((status='queued' AND available_at<=clock_timestamp()) OR (status='running' AND lease_until<=clock_timestamp()))
            ORDER BY available_at,source_id,revision_id FOR UPDATE SKIP LOCKED LIMIT 1""", (organization_id,))
        row = cur.fetchone()
        if row is None:
            return None
        scope = (organization_id,*row)
        cur.execute("""UPDATE ingestion_jobs SET status='running',attempts=attempts+1,lease_token=%s,
            lease_until=clock_timestamp()+make_interval(secs => %s),error_code=NULL
            WHERE organization_id=%s AND source_id=%s AND revision_id=%s""", (token,LEASE_SECONDS,*scope))
        cur.execute('''SELECT p.media_type,p.payload,p.object_bucket,p.object_key,p.object_version,p.object_size,r.content_sha256
            FROM revision_payloads p JOIN source_revisions r ON (r.organization_id,r.source_id,r.id)=(p.organization_id,p.source_id,p.revision_id)
            WHERE p.organization_id=%s AND p.source_id=%s AND p.revision_id=%s''',scope)
        media_type,payload,bucket,key,version,size,digest=cur.fetchone()
        return Lease(*scope,token,media_type,bytes(payload) if payload is not None else None,
                     ObjectRef(bucket,key,version,size,digest) if payload is None else None)


def renew_lease(connection, lease: Lease, *, seconds: int | None = None) -> bool:
    """Extend the lease only while this attempt still owns it. False means stop: the job is someone else's."""
    with connection.transaction(), connection.cursor() as cur:
        cur.execute("""UPDATE ingestion_jobs SET lease_until=clock_timestamp()+make_interval(secs => %s)
            WHERE organization_id=%s AND source_id=%s AND revision_id=%s
              AND status='running' AND lease_token=%s AND lease_until>clock_timestamp()""",
            (LEASE_SECONDS if seconds is None else seconds,lease.organization_id,lease.source_id,lease.revision_id,lease.token))
        return cur.rowcount == 1


class _Heartbeat:
    """Renews a parse lease from a background thread while the parser runs.

    The parser never touches the database, so the thread may use the worker's connection (psycopg
    serialises access). Renewal stops at the ceiling, on the first failed renewal, or when stopped.
    """

    def __init__(self, connection, lease: Lease, ceiling: float):
        self._connection, self._lease = connection, lease
        self._deadline = time.monotonic() + ceiling
        self._stop = threading.Event()
        self.lost = False
        self.renewals = 0
        self._thread = threading.Thread(target=self._run, name='parse-lease', daemon=True)

    def _run(self):
        while not self._stop.wait(LEASE_SECONDS / 3):
            if time.monotonic() >= self._deadline:
                return
            try:
                if not renew_lease(self._connection, self._lease):
                    self.lost = True
                    return
                self.renewals += 1
            except Exception:  # noqa: BLE001 - a broken renewal must never crash the parse; the lease simply lapses
                self.lost = True
                return

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        return False


def finish_job(connection, lease: Lease, *, blocks=(), failure: str | None = None) -> bool:
    """Fence stale attempts; atomically persist parsed evidence, or a bounded failure."""
    scope = (lease.organization_id,lease.source_id,lease.revision_id)
    with connection.transaction(), connection.cursor() as cur:
        cur.execute("""SELECT attempts FROM ingestion_jobs WHERE organization_id=%s AND source_id=%s AND revision_id=%s
            AND status='running' AND lease_token=%s AND lease_until>clock_timestamp() FOR UPDATE""", (*scope,lease.token))
        row = cur.fetchone()
        if row is None:
            return False
        if failure is None:
            if not blocks:
                raise IntakeRejected('No parsed evidence')
            cur.executemany('''INSERT INTO canonical_blocks (organization_id,source_id,revision_id,ordinal,kind,locator,content,
                heading_level,section_path,ocr_confidence) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                [(*scope,b.ordinal,b.kind,b.locator,b.content,b.level,list(b.section),b.ocr_confidence) for b in blocks])
            from ruleledger.persistence.versions import record_revision_metadata
            record_revision_metadata(cur,organization_id=lease.organization_id,source_id=lease.source_id,
                                     revision_id=lease.revision_id,media_type=lease.media_type,blocks=blocks)
            status,error = 'parsed',None
        elif failure == 'review_required':
            status,error = 'needs_review','parse_review_required'
        elif failure == 'retry':
            status,error = ('failed' if row[0]>=3 else 'queued'),'processing_error'
        else:
            raise IntakeRejected('Invalid processing outcome')
        cur.execute("""UPDATE ingestion_jobs SET status=%s,error_code=%s,lease_token=NULL,lease_until=NULL,
            available_at=clock_timestamp()+interval '5 seconds' WHERE organization_id=%s AND source_id=%s AND revision_id=%s""", (status,error,*scope))
        return True


def process_one(connection, organization_id: str, *, object_store=None, ocr=None) -> bool:
    lease = claim_job(connection, organization_id)
    if lease is None:
        return False
    size = lease.object_ref.size if lease.object_ref is not None else len(lease.payload or b'')
    try:
        with _Heartbeat(connection, lease, parse_ceiling(size)):
            payload=lease.payload
            if lease.object_ref is not None:
                if object_store is None:
                    raise IntakeRejected('Evidence storage unavailable')
                payload=object_store.get(lease.organization_id,lease.source_id,lease.revision_id,lease.object_ref)
                if not isinstance(payload,bytes) or len(payload)!=lease.object_ref.size or sha256(payload).hexdigest()!=lease.object_ref.digest:
                    raise IntakeRejected('Evidence object integrity mismatch')
            blocks = parse_document(payload,lease.media_type,ocr=ocr)
    except ParseReviewRequired:
        return finish_job(connection,lease,failure='review_required')
    except Exception:
        return finish_job(connection,lease,failure='retry')
    return finish_job(connection,lease,blocks=blocks)
