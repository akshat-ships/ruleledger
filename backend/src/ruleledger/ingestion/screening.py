"""Trusted screening boundary. No HTTP caller can assert a scan verdict."""

from contextlib import nullcontext
from dataclasses import dataclass
import re
from uuid import uuid4
from ruleledger.ingestion.quarantine_objects import QuarantineContent


@dataclass(frozen=True, slots=True)
class ScreeningResult:
    verdict: str
    scanner_version: str


def _identifier(value):
    return isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_.:+-]{1,128}',value) is not None


def screen_upload(connection, *, organization_id, workspace_id, upload_id, scanner_id, scanner,object_store=None):
    """Run an explicitly supplied trusted scanner outside transactions; record no raw output.

    The scanner must return an actual engine verdict and version. An exception,
    malformed response, or byte-integrity failure cannot produce a clean receipt.
    This function is for a separately provisioned trusted screening worker only.
    """
    if not _identifier(scanner_id) or not callable(scanner) or not connection.autocommit or connection.info.transaction_status.name!='IDLE':
        raise ValueError('Invalid screening configuration')
    scope=(organization_id,workspace_id,upload_id)
    # Keep release/review fences held while scanning outside a SQL transaction.
    # The trusted worker owns this dedicated session; finally releases its lock.
    key='ruleledger:screen:'+':'.join(scope)
    connection.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))',(key,))
    try:
        return _screen_locked(connection,scope,scanner_id,scanner,object_store=object_store)
    finally:
        connection.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',(key,))


def _screen_locked(connection,scope,scanner_id,scanner,finalize=None,object_store=None,keepalive=None):
    with connection.transaction():
        row=connection.execute('''SELECT payload,content_sha256,object_bucket,object_key,object_version,object_size FROM quarantined_uploads
            WHERE organization_id=%s AND workspace_id=%s AND id=%s AND status='quarantined' ''',scope).fetchone()
    if row is None:
        raise ValueError('Upload unavailable')
    digest=row[1]
    result=ScreeningResult('unavailable','unknown')
    # Between the two transactions nothing else uses the connection, so a lease heartbeat may (ADR-104).
    with (keepalive() if keepalive is not None else nullcontext()):
        try:
            payload=QuarantineContent.from_row(scope,*row).load(scope,object_store)
            candidate=scanner(payload)
            if isinstance(candidate,ScreeningResult) and candidate.verdict in ('clean','blocked','unavailable') and _identifier(candidate.scanner_version):
                result=candidate
        except Exception:
            pass
    with connection.transaction():
        # The session lock remains held; recheck immutable bytes.
        current=connection.execute('''SELECT payload,content_sha256,object_bucket,object_key,object_version,object_size FROM quarantined_uploads
            WHERE organization_id=%s AND workspace_id=%s AND id=%s AND status='quarantined' ''',scope).fetchone()
        if current!=row:
            raise ValueError('Upload changed during screening')
        receipt_id=str(uuid4())
        connection.execute('''INSERT INTO quarantine_scan_receipts
            (organization_id,workspace_id,upload_id,id,content_sha256,scanner_id,scanner_version,verdict)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',(*scope,receipt_id,digest,scanner_id,result.scanner_version,result.verdict))
        if finalize is not None:
            finalize(connection,result.verdict)
    return {'receipt_id':receipt_id,'verdict':result.verdict}
