"""Record owner intent without creating a provider connection or access grant."""
import re
from uuid import uuid4

from ruleledger.persistence.human_review import _actor
from ruleledger.persistence.publication import PublicationRejected


def _status(approved):
    return 'awaiting_admin_validation' if approved is None else 'awaiting_broker_validation' if approved else 'rejected'


def request_microsoft_drive(connection, *, organization_id, workspace_id, identity, collection_id, authorized):
    if authorized is not True or not re.fullmatch(r'[A-Za-z0-9_!.-]{1,512}', collection_id) or collection_id in ('.', '..'):
        raise ValueError('Explicit authorization and a collection identifier required')
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, (organization_id, workspace_id), identity, ('owner',))
        cur.execute('''INSERT INTO connector_onboarding_requests (organization_id,workspace_id,id,collection_id,requested_by)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,collection_id) DO NOTHING''',
            (organization_id,workspace_id,str(uuid4()),collection_id,owner))
        cur.execute('''SELECT r.id,d.approved,c.status FROM connector_onboarding_requests r LEFT JOIN connector_admin_reviews d
            ON (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id)
            LEFT JOIN connector_activations a ON (a.organization_id,a.workspace_id,a.request_id)=(r.organization_id,r.workspace_id,r.id)
            LEFT JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE r.organization_id=%s AND r.workspace_id=%s AND r.collection_id=%s''',
                    (organization_id,workspace_id,collection_id))
        row=cur.fetchone()
        return {'request_id':row[0],'status':row[2] or _status(row[1])}


def list_microsoft_requests(connection, *, organization_id, workspace_id, identity):
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, (organization_id,workspace_id), identity, ('owner',))
        cur.execute('''SELECT r.id,r.collection_id,r.requested_by,r.requested_at,d.reviewed_at,d.approved,c.id,c.status
            FROM connector_onboarding_requests r LEFT JOIN connector_admin_reviews d
            ON (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id)
            LEFT JOIN connector_activations a ON (a.organization_id,a.workspace_id,a.request_id)=(r.organization_id,r.workspace_id,r.id)
            LEFT JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
            WHERE r.organization_id=%s AND r.workspace_id=%s ORDER BY r.requested_at DESC,r.id LIMIT 100''', (organization_id,workspace_id))
        return [dict(zip(('request_id','collection_id','requested_by','requested_at','reviewed_at'),row[:5]),
                     connection_id=row[6],status=row[7] or _status(row[5])) for row in cur.fetchall()]


def list_admin_reviews(connection, *, organization_id,workspace_id,identity,admin_subjects,admin_issuer):
    if identity.issuer!=admin_issuer or identity.subject not in admin_subjects:
        return {'enabled':False,'requests':[]}
    with connection.transaction(),connection.cursor() as cur:
        actor=_actor(cur,(organization_id,workspace_id),identity,('owner','reviewer'))
        cur.execute('''SELECT r.id,r.collection_id,r.requested_by,r.requested_at FROM connector_onboarding_requests r
            WHERE r.organization_id=%s AND r.workspace_id=%s AND r.requested_by<>%s AND NOT EXISTS
            (SELECT 1 FROM connector_admin_reviews d WHERE (d.organization_id,d.workspace_id,d.request_id)=(r.organization_id,r.workspace_id,r.id))
            ORDER BY r.requested_at,r.id LIMIT 100''',(organization_id,workspace_id,actor))
        return {'enabled':True,'requests':[dict(zip(('request_id','collection_id','requested_by','requested_at'),row)) for row in cur.fetchall()]}


def decide_admin_review(connection, *, organization_id,workspace_id,identity,admin_subjects,admin_issuer,request_id,approved,
                        consent_verified,collection_verified,identity_mapping_verified):
    if identity.issuer!=admin_issuer or identity.subject not in admin_subjects:
        raise PublicationRejected('Connector review unavailable')
    if type(approved) is not bool or any(type(v) is not bool for v in (consent_verified,collection_verified,identity_mapping_verified)):
        raise ValueError('Explicit checklist required')
    if approved and not all((consent_verified,collection_verified,identity_mapping_verified)):
        raise ValueError('Complete the external verification checklist')
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=_actor(cur,scope,identity,('owner','reviewer'))
        cur.execute('''SELECT r.requested_by FROM connector_onboarding_requests r JOIN workspace_memberships m
            ON (m.organization_id,m.workspace_id,m.principal_id)=(r.organization_id,r.workspace_id,r.requested_by)
            JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
            WHERE r.organization_id=%s AND r.workspace_id=%s AND r.id=%s AND m.active AND p.active AND m.role='owner'
            FOR SHARE OF m,p''',(*scope,request_id))
        row=cur.fetchone()
        if not row or row[0]==actor:
            raise PublicationRejected('Connector review unavailable')
        cur.execute('''INSERT INTO connector_admin_reviews (organization_id,workspace_id,request_id,reviewed_by,approved)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',(*scope,request_id,actor,approved))
        cur.execute('''SELECT reviewed_by,approved FROM connector_admin_reviews WHERE organization_id=%s AND workspace_id=%s AND request_id=%s''',(*scope,request_id))
        if cur.fetchone()!=(actor,approved):
            raise PublicationRejected('Connector review already decided')
        return {'request_id':request_id,'status':_status(approved)}
