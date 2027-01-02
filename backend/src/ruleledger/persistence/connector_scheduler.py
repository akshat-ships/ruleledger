"""Durable per-connection scheduling; an external worker invokes tick repeatedly."""

from dataclasses import dataclass
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorThrottled
from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.connectors import _idle, refresh_one, sync_one


@dataclass(frozen=True, slots=True)
class ScheduleLease:
    organization_id: str
    connection_id: str
    token: str
    kind: str


def claim(connection, organization_id):
    _idle(connection)
    with connection.transaction(),connection.cursor() as cur:
        cur.execute('''SELECT s.connection_id,CASE WHEN s.next_refresh_at<=s.next_sync_at THEN 'refresh' ELSE 'sync' END
            FROM connector_schedules s JOIN connector_connections c ON (c.organization_id,c.id)=(s.organization_id,s.connection_id)
            WHERE s.organization_id=%s AND c.status IN ('active','degraded') AND c.paused_at IS NULL AND s.blocked_until<=clock_timestamp()
            AND (s.lease_token IS NULL OR s.lease_until<=clock_timestamp())
            AND LEAST(s.next_sync_at,s.next_refresh_at)<=clock_timestamp()
            ORDER BY LEAST(s.next_sync_at,s.next_refresh_at),s.connection_id FOR UPDATE OF s SKIP LOCKED LIMIT 1''',(organization_id,))
        row=cur.fetchone()
        if row is None:
            return None
        token=str(uuid4())
        cur.execute('''UPDATE connector_schedules SET lease_token=%s,lease_kind=%s,lease_until=clock_timestamp()+interval '10 minutes',
            last_error=CASE WHEN lease_token IS NOT NULL THEN 'lease_expired' ELSE last_error END
            WHERE organization_id=%s AND connection_id=%s''',(token,row[1],organization_id,row[0]))
        return ScheduleLease(organization_id,row[0],token,row[1])


def live(connection,lease):
    return connection.execute('''SELECT 1 FROM connector_schedules WHERE organization_id=%s AND connection_id=%s
        AND lease_token=%s AND lease_kind=%s AND lease_until>clock_timestamp() FOR UPDATE''',
        (lease.organization_id,lease.connection_id,lease.token,lease.kind)).fetchone() is not None


def finish(connection,lease,*,worked=False,error=None,retry_after=None):
    _idle(connection)
    if lease.kind not in ('sync','refresh') or error not in (None,'provider_error','throttled'):
        raise ValueError('Invalid schedule outcome')
    with connection.transaction(),connection.cursor() as cur:
        cur.execute('''SELECT sync_failures,refresh_failures FROM connector_schedules WHERE organization_id=%s AND connection_id=%s
            AND lease_token=%s AND lease_kind=%s AND lease_until>clock_timestamp() FOR UPDATE''',
            (lease.organization_id,lease.connection_id,lease.token,lease.kind))
        row=cur.fetchone()
        if row is None:
            return False
        failures=0 if error is None else min(5,row[0 if lease.kind=='sync' else 1]+1)
        delay=(60 if lease.kind=='sync' else (10 if worked else 30)) if error is None else (900 if failures>=5 else 30*2**(failures-1))
        if error=='throttled' and type(retry_after) is int and 0<=retry_after<=604800:
            delay=max(delay,retry_after)
        # Only fixed, locally validated identifiers are interpolated.
        kind=lease.kind
        cur.execute(f'''UPDATE connector_schedules SET next_{kind}_at=clock_timestamp()+%s*interval '1 second',
            {kind}_failures=%s,last_{kind}_at=CASE WHEN %s::text IS NULL THEN clock_timestamp() ELSE last_{kind}_at END,
            last_error=%s,blocked_until=CASE WHEN %s='throttled' THEN clock_timestamp()+%s*interval '1 second' ELSE blocked_until END,
            lease_token=NULL,lease_kind=NULL,lease_until=NULL WHERE organization_id=%s AND connection_id=%s''',
            (delay,failures,error,error,error,delay,lease.organization_id,lease.connection_id))
        return True


def tick(connection,organization_id,*,adapter_factory,object_store=None):
    """Process one due task; trust factory to return the configured scope-bound adapter."""
    lease=claim(connection,organization_id)
    if lease is None:
        return False
    try:
        adapter=adapter_factory(lease.organization_id,lease.connection_id)
        operation=sync_one if lease.kind=='sync' else refresh_one
        worked=operation(connection,organization_id=lease.organization_id,connection_id=lease.connection_id,
                         adapter=adapter,lease_valid=lambda:live(connection,lease),object_store=object_store)
    except ConnectorThrottled as exc:
        return finish(connection,lease,error='throttled',retry_after=exc.retry_after)
    except Exception:
        return finish(connection,lease,error='provider_error')
    return finish(connection,lease,worked=worked)


def health(connection,*,organization_id,workspace_id,identity):
    """Owner-only operational metadata; no provider cursors, credentials or document content."""
    with connection.transaction(),connection.cursor() as cur:
        workspace_actor(cur,(organization_id,workspace_id),identity,('owner',))
        cur.execute('''SELECT c.id,c.provider,c.status,s.next_sync_at,s.next_refresh_at,s.blocked_until,
            s.last_sync_at,s.last_refresh_at,s.sync_failures,s.refresh_failures,s.last_error,
            (SELECT count(*) FROM connector_resources r WHERE r.organization_id=c.organization_id AND r.connection_id=c.id
                AND r.status<>'deleted' AND r.observed_at<=statement_timestamp()-interval '5 minutes')
            FROM connector_connections c JOIN connector_schedules s ON (s.organization_id,s.connection_id)=(c.organization_id,c.id)
            WHERE c.organization_id=%s AND c.workspace_id=%s ORDER BY c.id LIMIT 100''',(organization_id,workspace_id))
        fields=('connection_id','provider','status','next_sync_at','next_refresh_at','blocked_until','last_sync_at','last_refresh_at','sync_failures','refresh_failures','last_error','due_resources')
        return [dict(zip(fields,row)) for row in cur.fetchall()]
