"""Durable bounded screening queue; no publication or release authority."""

from dataclasses import dataclass
from uuid import uuid4

from ruleledger.ingestion.leases import Heartbeat
from ruleledger.ingestion.screening import _identifier,_screen_locked

# A scan holds its job for LEASE_SECONDS and renews while the file is fetched and scanned (ADR-104). ClamAV has its own
# 30 s deadline, but fetching a 16 MiB object first has only per-read timeouts, so the total can pass one lease.
LEASE_SECONDS=60
SCAN_CEILING=300


@dataclass(frozen=True,slots=True)
class ScanLease:
    organization_id:str
    workspace_id:str
    upload_id:str
    token:str

    @property
    def scope(self):
        return (self.organization_id,self.workspace_id,self.upload_id)


class StaleScanLease(RuntimeError):
    pass


def claim_job(connection,organization_id):
    with connection.transaction():
        connection.execute('''UPDATE screening_jobs SET status='failed',lease_token=NULL,lease_until=NULL
            WHERE organization_id=%s AND status='running' AND lease_until<=clock_timestamp() AND attempts>=3''',(organization_id,))
        row=connection.execute('''SELECT workspace_id,upload_id FROM screening_jobs WHERE organization_id=%s AND attempts<3
            AND ((status='queued' AND available_at<=clock_timestamp()) OR (status='running' AND lease_until<=clock_timestamp()))
            ORDER BY available_at,workspace_id,upload_id FOR UPDATE SKIP LOCKED LIMIT 1''',(organization_id,)).fetchone()
        if row is None:
            return None
        lease=ScanLease(organization_id,*row,str(uuid4()))
        connection.execute('''UPDATE screening_jobs SET status='running',attempts=attempts+1,lease_token=%s,
            lease_until=clock_timestamp()+make_interval(secs => %s) WHERE (organization_id,workspace_id,upload_id)=(%s,%s,%s)''',(lease.token,LEASE_SECONDS,*lease.scope))
        return lease


def renew_lease(connection,lease):
    """Extend the lease only while this attempt still owns it; False means stop."""
    with connection.transaction():
        row=connection.execute('''UPDATE screening_jobs SET lease_until=clock_timestamp()+make_interval(secs => %s)
            WHERE (organization_id,workspace_id,upload_id)=(%s,%s,%s) AND status='running' AND lease_token=%s
            AND lease_until>clock_timestamp() RETURNING 1''',(LEASE_SECONDS,*lease.scope,lease.token)).fetchone()
    return row is not None


def _finish(connection,lease,verdict):
    if verdict not in ('clean','blocked','unavailable','cancelled'):
        raise ValueError('Invalid screening result')
    row=connection.execute('''UPDATE screening_jobs SET status=CASE WHEN %s='unavailable' THEN
        CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END ELSE %s END,
        available_at=clock_timestamp()+interval '30 seconds',lease_token=NULL,lease_until=NULL
        WHERE (organization_id,workspace_id,upload_id)=(%s,%s,%s) AND status='running'
        AND lease_token=%s AND lease_until>clock_timestamp() RETURNING status''',(verdict,verdict,*lease.scope,lease.token)).fetchone()
    if row is None:
        raise StaleScanLease('Screening lease expired')


def process_one(connection,organization_id,*,scanner_id,scanner,object_store=None):
    if not _identifier(scanner_id) or not callable(scanner) or not connection.autocommit or connection.info.transaction_status.name!='IDLE':
        raise ValueError('Invalid screening worker configuration')
    lease=claim_job(connection,organization_id)
    if lease is None:
        return False
    key='ruleledger:screen:'+':'.join(lease.scope)
    connection.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))',(key,))
    try:
        with connection.transaction():
            active=connection.execute('''SELECT 1 FROM screening_jobs WHERE (organization_id,workspace_id,upload_id)=(%s,%s,%s)
                AND status='running' AND lease_token=%s AND lease_until>clock_timestamp()''',(*lease.scope,lease.token)).fetchone()
            if not active:
                raise StaleScanLease('Screening lease expired')
            row=connection.execute('''SELECT u.status, r.verdict, EXISTS (SELECT 1 FROM quarantine_scan_receipts b
                WHERE (b.organization_id,b.workspace_id,b.upload_id)=(u.organization_id,u.workspace_id,u.id) AND b.verdict='blocked')
                FROM quarantined_uploads u LEFT JOIN LATERAL (SELECT verdict,scanner_id,content_sha256 FROM quarantine_scan_receipts s
                WHERE (s.organization_id,s.workspace_id,s.upload_id)=(u.organization_id,u.workspace_id,u.id)
                ORDER BY completed_at DESC,id DESC LIMIT 1) r ON r.scanner_id=%s AND r.content_sha256=u.content_sha256
                WHERE (u.organization_id,u.workspace_id,u.id)=(%s,%s,%s)''',(scanner_id,*lease.scope)).fetchone()
            if row is None or row[0]!='quarantined':
                _finish(connection,lease,'cancelled');return True
            if row[2] or row[1] in ('clean','blocked'):
                _finish(connection,lease,'blocked' if row[2] else row[1]);return True
        _screen_locked(connection,lease.scope,scanner_id,scanner,finalize=lambda conn,verdict:_finish(conn,lease,verdict),object_store=object_store,
                       keepalive=lambda:Heartbeat(connection,lambda conn:renew_lease(conn,lease),lease_seconds=LEASE_SECONDS,ceiling=SCAN_CEILING))
        return True
    finally:
        connection.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',(key,))
