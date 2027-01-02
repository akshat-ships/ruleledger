"""Incremental sync with current-state ACL snapshots and atomic cursor advancement."""

from hashlib import sha256
import json
from uuid import uuid4

from ruleledger.ingestion.connector_contract import AccessRevoked, ChangePage, ConnectorRejected, ConnectorThrottled, ResourceSnapshot, identifier
from ruleledger.ingestion.intake import register_revision
from ruleledger.ingestion.evidence_objects import ObjectRef
from ruleledger.persistence.actors import workspace_actor


def _idle(connection):
    if not connection.autocommit or connection.info.transaction_status.name!='IDLE':
        raise ConnectorRejected('Sync requires idle autocommit connection')


def create_connection(connection, *, organization_id,workspace_id,identity,provider,collection_id,identity_issuer):
    for value in (provider,collection_id,identity_issuer):
        identifier(value)
    with connection.transaction(),connection.cursor() as cur:
        owner=workspace_actor(cur,(organization_id,workspace_id),identity,('owner',))
        connection_id=str(uuid4())
        cur.execute('''INSERT INTO connector_connections (organization_id,id,workspace_id,provider,collection_id,identity_issuer,approved_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s)''',(organization_id,connection_id,workspace_id,provider,collection_id,identity_issuer,owner))
        cur.execute('INSERT INTO connector_schedules (organization_id,connection_id) VALUES (%s,%s)',(organization_id,connection_id))
        return connection_id


def _source_id(connection_id,resource_id):
    return 'connector:'+sha256(json.dumps([connection_id,resource_id]).encode()).hexdigest()


def _revoke(cur,org,connection_id):
    cur.execute('''UPDATE revision_access_grants g SET revoked_at=clock_timestamp() FROM connector_resources r
        WHERE r.organization_id=%s AND r.connection_id=%s AND (g.organization_id,g.source_id)=(r.organization_id,r.source_id)
          AND g.revoked_at IS NULL''',(org,connection_id))
    # Attachments of the connection's email lose access with it (M54).
    cur.execute('''UPDATE revision_access_grants g SET revoked_at=clock_timestamp() FROM connector_attachments x
        WHERE x.organization_id=%s AND x.connection_id=%s AND (g.organization_id,g.source_id)=(x.organization_id,x.source_id)
          AND g.revoked_at IS NULL''',(org,connection_id))


def disconnect(connection, *, organization_id,workspace_id,identity,connection_id):
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        workspace_actor(cur,scope,identity,('owner',))
        cur.execute("""UPDATE connector_connections SET status='disconnected',generation=generation+1
            WHERE organization_id=%s AND workspace_id=%s AND id=%s RETURNING id""",(*scope,connection_id))
        if not cur.fetchone():
            raise ConnectorRejected('Connection unavailable')
        _revoke(cur,organization_id,connection_id)


def _put(connection,org,source,revision_id,media_type,payload,object_store):
    """Store one revision's bytes in the evidence bucket, or reuse the reference already recorded for it."""
    row=connection.execute('''SELECT r.content_sha256,p.media_type,p.object_bucket,p.object_key,p.object_version,p.object_size
        FROM source_revisions r JOIN revision_payloads p ON (p.organization_id,p.source_id,p.revision_id)=(r.organization_id,r.source_id,r.id)
        WHERE r.organization_id=%s AND r.source_id=%s AND r.id=%s''',(org,source,revision_id)).fetchone()
    digest=sha256(payload).hexdigest()
    if row:
        if row[:2]!=(digest,media_type):
            raise ConnectorRejected('Revision identity conflict')
        if row[2] is not None and row[2]!=object_store.bucket:
            raise ConnectorRejected('Evidence bucket mismatch')
        return ObjectRef(*row[2:],digest) if row[2] is not None else None
    return object_store.put(org,source,revision_id,payload)


def _prepare(connection,org,connection_id,resource,object_store):
    """No network calls under a database transaction; reuse existing revision references."""
    if object_store is None or resource.status!='active':
        return None
    _idle(connection)
    return _put(connection,org,_source_id(connection_id,resource.resource_id),resource.revision_id,resource.media_type,resource.payload,object_store)


EMAIL='message/rfc822'


def _prepare_parts(connection,org,connection_id,resource,object_store):
    """An email's readable attachments, each with its own source and revision (and stored object), before the transaction."""
    if resource.status!='active' or resource.media_type!=EMAIL:
        return []
    from ruleledger.persistence.inbound_email import named_attachments
    parts=[]
    for position,(name,media,content) in enumerate(named_attachments(resource.payload),1):
        source=_source_id(connection_id,f'{resource.resource_id}#attachment-{position}')
        revision=sha256(content).hexdigest()[:40]
        reference=None
        if object_store is not None:
            _idle(connection)
            reference=_put(connection,org,source,revision,media,content,object_store)
        parts.append(dict(position=position,name=name,media=media,content=content,source=source,revision=revision,reference=reference))
    return parts


def _grant(cur,org,source,revision_id,observed,connection_id,issuer,subjects):
    """Current-state grants for one revision: the provider's readers now, each for 15 minutes (and within live consent)."""
    cur.execute('''INSERT INTO revision_access_grants (organization_id,source_id,revision_id,principal_id,expires_at)
        SELECT %s,%s,%s,i.principal_id,MIN(LEAST(%s::timestamptz+interval '15 minutes',COALESCE(e.expires_at,'infinity'::timestamptz))) FROM identity_bindings i
        JOIN principals p ON (p.organization_id,p.id)=(i.organization_id,i.principal_id)
        LEFT JOIN connector_activations a ON a.organization_id=i.organization_id AND a.connection_id=%s
        LEFT JOIN microsoft_employee_consents e ON (e.organization_id,e.registration_id,e.subject)=(a.organization_id,a.broker_registration_id,i.subject)
        WHERE i.organization_id=%s AND i.issuer=%s AND i.subject=ANY(%s) AND i.active AND p.active
        AND (a.connection_id IS NULL OR a.broker_registration_id IS NULL OR (e.revoked_at IS NULL AND e.expires_at>clock_timestamp()))
        GROUP BY i.principal_id
        ON CONFLICT (organization_id,source_id,revision_id,principal_id) DO UPDATE SET expires_at=EXCLUDED.expires_at,revoked_at=NULL''',
        (org,source,revision_id,observed,connection_id,org,issuer,list(subjects)))


def _attachments(connection,cur,org,connection_id,workspace,issuer,observed,resource,parts):
    """Keep an email's attachments in step with it: same readers, same lifetime (M54)."""
    cur.execute('''SELECT position,source_id FROM connector_attachments WHERE organization_id=%s AND connection_id=%s
        AND provider_resource_id=%s FOR UPDATE''',(org,connection_id,resource.resource_id))
    known=dict(cur.fetchall())
    kept=set()
    for part in parts:
        register_revision(connection,organization_id=org,workspace_id=workspace,source_id=part['source'],origin_uri=part['source'],
                          revision_id=part['revision'],media_type=part['media'],payload=part['content'],object_ref=part['reference'])
        cur.execute('''INSERT INTO connector_attachments (organization_id,connection_id,provider_resource_id,position,source_id,revision_id,name,status,observed_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'active',%s) ON CONFLICT (organization_id,connection_id,provider_resource_id,position)
            DO UPDATE SET revision_id=EXCLUDED.revision_id,name=EXCLUDED.name,status='active',observed_at=EXCLUDED.observed_at''',
                    (org,connection_id,resource.resource_id,part['position'],part['source'],part['revision'],part['name'],observed))
        cur.execute('UPDATE revision_access_grants SET revoked_at=clock_timestamp() WHERE organization_id=%s AND source_id=%s AND revoked_at IS NULL',
                    (org,part['source']))
        if resource.subjects:
            _grant(cur,org,part['source'],part['revision'],observed,connection_id,issuer,resource.subjects)
        kept.add(part['position'])
    # Gone with the email (deleted, moved, access lost) or dropped from an edited version of it.
    gone='deleted' if resource.status=='active' else resource.status
    for position,source in known.items():
        if position in kept:
            continue
        cur.execute('''UPDATE connector_attachments SET status=%s,observed_at=%s WHERE organization_id=%s AND connection_id=%s
            AND provider_resource_id=%s AND position=%s''',(gone,observed,org,connection_id,resource.resource_id,position))
        cur.execute('UPDATE revision_access_grants SET revoked_at=clock_timestamp() WHERE organization_id=%s AND source_id=%s AND revoked_at IS NULL',
                    (org,source))


def _snapshot(connection,cur,org,connection_id,workspace,issuer,observed,generation,resource,object_ref=None,parts=()):
    source=_source_id(connection_id,resource.resource_id)
    cur.execute('SELECT current_revision_id,status FROM connector_resources WHERE organization_id=%s AND connection_id=%s AND provider_resource_id=%s',
                (org,connection_id,resource.resource_id))
    previous=cur.fetchone()
    if resource.status=='active':
        register_revision(connection,organization_id=org,workspace_id=workspace,source_id=source,
                          origin_uri=source,revision_id=resource.revision_id,media_type=resource.media_type,payload=resource.payload,object_ref=object_ref)
    else:
        # A tombstone may precede any content fetch; keep stable identity without creating evidence.
        cur.execute('INSERT INTO source_resources VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',(org,source,source))
    cur.execute('''INSERT INTO connector_resources (organization_id,connection_id,provider_resource_id,source_id,current_revision_id,status,observed_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,connection_id,provider_resource_id)
        DO UPDATE SET current_revision_id=EXCLUDED.current_revision_id,status=EXCLUDED.status,observed_at=EXCLUDED.observed_at,
        refresh_requested_at=NULL''',
        (org,connection_id,resource.resource_id,source,resource.revision_id,resource.status,observed))
    if previous!=(resource.revision_id,resource.status):
        cur.execute('INSERT INTO connector_changes VALUES (%s,%s,%s,%s,%s,%s,%s)',
                    (org,connection_id,resource.resource_id,generation,resource.status,resource.revision_id,observed))
    # Never infer historical-revision permission from the current provider ACL. Microsoft activations also need each
    # person's live consent; a Slack activation has no consent broker (provider_binding constraint, 0064).
    cur.execute('UPDATE revision_access_grants SET revoked_at=clock_timestamp() WHERE organization_id=%s AND source_id=%s AND revoked_at IS NULL',(org,source))
    if resource.status=='active' and resource.subjects:
        _grant(cur,org,source,resource.revision_id,observed,connection_id,issuer,resource.subjects)
    _attachments(connection,cur,org,connection_id,workspace,issuer,observed,resource,parts if resource.status=='active' else ())


def sync_one(connection, *, organization_id,connection_id,adapter,lease_valid=lambda: True,object_store=None):
    """Fetch outside transaction, then fence by generation; failed pages never advance cursor."""
    _idle(connection)
    if not lease_valid():
        return False
    row=connection.execute('''SELECT workspace_id,provider,collection_id,identity_issuer,cursor,generation,status,clock_timestamp()
        FROM connector_connections WHERE organization_id=%s AND id=%s''',(organization_id,connection_id)).fetchone()
    if not row or row[6] not in ('active','degraded') or (adapter.provider,adapter.collection_id)!=row[1:3] or getattr(adapter,'identity_issuer',None) not in (None,row[3]):
        raise ConnectorRejected('Connection unavailable')
    workspace,_,_,issuer,cursor,generation,_,observed=row
    try:
        page=adapter.fetch_page(cursor)
        if not isinstance(page,ChangePage):
            raise ConnectorRejected('Invalid page')
        prepared=[(_prepare(connection,organization_id,connection_id,r,object_store),
                   _prepare_parts(connection,organization_id,connection_id,r,object_store)) for r in page.resources]
    except AccessRevoked:
        with connection.transaction(),connection.cursor() as cur:
            cur.execute('SELECT id FROM connector_connections WHERE organization_id=%s AND id=%s FOR UPDATE',(organization_id,connection_id))
            if not lease_valid():
                return False
            cur.execute("""UPDATE connector_connections SET status='access_revoked',generation=generation+1
                WHERE organization_id=%s AND id=%s AND generation=%s RETURNING id""",(organization_id,connection_id,generation))
            if cur.fetchone():
                _revoke(cur,organization_id,connection_id)
        return False
    except ConnectorThrottled:
        raise
    except Exception:
        with connection.transaction(),connection.cursor() as cur:
            cur.execute('SELECT id FROM connector_connections WHERE organization_id=%s AND id=%s FOR UPDATE',(organization_id,connection_id))
            if lease_valid():
                cur.execute("""UPDATE connector_connections SET status='degraded' WHERE organization_id=%s AND id=%s AND generation=%s""",
                            (organization_id,connection_id,generation))
        raise ConnectorRejected('Provider synchronization failed') from None
    with connection.transaction(),connection.cursor() as cur:
        cur.execute('''SELECT generation,status FROM connector_connections WHERE organization_id=%s AND id=%s FOR UPDATE''',(organization_id,connection_id))
        current=cur.fetchone()
        if not current or current[0]!=generation or current[1] not in ('active','degraded') or not lease_valid():
            return False
        # A slow page cannot mint fresh authorization from an old observation.
        cur.execute("SELECT clock_timestamp()<%s::timestamptz+interval '15 minutes'",(observed,))
        if not cur.fetchone()[0]:
            raise ConnectorRejected('Expired page observation')
        for resource,(reference,parts) in zip(page.resources,prepared):
            _snapshot(connection,cur,organization_id,connection_id,workspace,issuer,observed,generation+1,resource,reference,parts)
        cur.execute("""UPDATE connector_connections SET cursor=%s,generation=generation+1,status='active',last_success_at=clock_timestamp()
            WHERE organization_id=%s AND id=%s""",(page.next_cursor,organization_id,connection_id))
        return True


def refresh_one(connection, *, organization_id,connection_id,adapter,lease_valid=lambda: True,object_store=None):
    """Refresh oldest due known resource without changing the delta cursor."""
    _idle(connection)
    if not lease_valid():
        return False
    row=connection.execute('''SELECT workspace_id,provider,collection_id,identity_issuer,generation,status,clock_timestamp()
        FROM connector_connections WHERE organization_id=%s AND id=%s''',(organization_id,connection_id)).fetchone()
    if not row or row[5] not in ('active','degraded') or (adapter.provider,adapter.collection_id)!=row[1:3] or getattr(adapter,'identity_issuer',None) not in (None,row[3]):
        raise ConnectorRejected('Connection unavailable')
    workspace,_,_,issuer,generation,_,observed=row
    # A thread someone just wrote in (signalled by the Teams bot) goes first; otherwise the oldest observation.
    resource=connection.execute("""SELECT provider_resource_id FROM connector_resources WHERE organization_id=%s AND connection_id=%s
        AND status<>'deleted' AND (observed_at<=%s::timestamptz-interval '5 minutes' OR refresh_requested_at>observed_at)
        ORDER BY (refresh_requested_at>observed_at) IS NOT TRUE,observed_at,provider_resource_id LIMIT 1""",
        (organization_id,connection_id,observed)).fetchone()
    if resource is None:
        return False
    throttled=None
    reference=None
    parts=[]
    try:
        snapshot=adapter.refresh_resource(resource[0])
        if not isinstance(snapshot,ResourceSnapshot) or snapshot.resource_id!=resource[0]:
            raise ConnectorRejected('Invalid refresh snapshot')
        reference=_prepare(connection,organization_id,connection_id,snapshot,object_store)
        parts=_prepare_parts(connection,organization_id,connection_id,snapshot,object_store)
    except AccessRevoked:
        with connection.transaction(),connection.cursor() as cur:
            cur.execute('SELECT id FROM connector_connections WHERE organization_id=%s AND id=%s FOR UPDATE',(organization_id,connection_id))
            if not lease_valid():
                return False
            cur.execute("""UPDATE connector_connections SET status='access_revoked',generation=generation+1
                WHERE organization_id=%s AND id=%s AND generation=%s RETURNING id""",(organization_id,connection_id,generation))
            if cur.fetchone():
                _revoke(cur,organization_id,connection_id)
        return False
    except ConnectorThrottled as exc:
        throttled=exc
        snapshot=ResourceSnapshot(resource[0],'access_revoked')
    except Exception:
        # Never renew grants on an uncertain refresh. Revoke this resource if the generation is current.
        snapshot=ResourceSnapshot(resource[0],'access_revoked')
    with connection.transaction(),connection.cursor() as cur:
        cur.execute('SELECT generation,status FROM connector_connections WHERE organization_id=%s AND id=%s FOR UPDATE',(organization_id,connection_id))
        current=cur.fetchone()
        if not current or current[0]!=generation or current[1] not in ('active','degraded') or not lease_valid():
            return False
        cur.execute("SELECT clock_timestamp()<%s::timestamptz+interval '15 minutes'",(observed,))
        if not cur.fetchone()[0]:
            snapshot=ResourceSnapshot(resource[0],'access_revoked')
        _snapshot(connection,cur,organization_id,connection_id,workspace,issuer,observed,generation+1,snapshot,
                  reference if snapshot.status=='active' else None,parts if snapshot.status=='active' else ())
        cur.execute('UPDATE connector_connections SET generation=generation+1 WHERE organization_id=%s AND id=%s',(organization_id,connection_id))
    if throttled is not None:
        raise throttled
    return True
