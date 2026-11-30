"""Record owner intent without creating a provider connection or access grant."""
import re
from uuid import uuid4

from ruleledger.persistence.human_review import _actor


def request_microsoft_drive(connection, *, organization_id, workspace_id, identity, collection_id, authorized):
    if authorized is not True or not re.fullmatch(r'[A-Za-z0-9_!.-]{1,512}', collection_id) or collection_id in ('.', '..'):
        raise ValueError('Explicit authorization and a collection identifier required')
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, (organization_id, workspace_id), identity, ('owner',))
        cur.execute('''INSERT INTO connector_onboarding_requests (organization_id,workspace_id,id,collection_id,requested_by)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,collection_id) DO NOTHING''',
            (organization_id,workspace_id,str(uuid4()),collection_id,owner))
        cur.execute('''SELECT id FROM connector_onboarding_requests WHERE organization_id=%s AND workspace_id=%s AND collection_id=%s''',
                    (organization_id,workspace_id,collection_id))
        return {'request_id':cur.fetchone()[0],'status':'awaiting_admin_validation'}


def list_microsoft_requests(connection, *, organization_id, workspace_id, identity):
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, (organization_id,workspace_id), identity, ('owner',))
        cur.execute('''SELECT id,collection_id,requested_by,requested_at FROM connector_onboarding_requests
            WHERE organization_id=%s AND workspace_id=%s ORDER BY requested_at DESC,id LIMIT 100''', (organization_id,workspace_id))
        return [dict(zip(('request_id','collection_id','requested_by','requested_at'),row),status='awaiting_admin_validation') for row in cur.fetchall()]
