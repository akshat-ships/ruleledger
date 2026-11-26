"""Internal durable jobs. Identity must originate from a verified server adapter."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from uuid import uuid4

from ruleledger.domain.knowledge import Applicability
from ruleledger.ai.governance import BudgetDenied
from ruleledger.domain.temporal import utc_instant
from ruleledger.persistence.authorization import IdentityReference
from ruleledger.persistence.knowledge_read import read_claim
from ruleledger.persistence.verified_answers import answer_with_manifest


def _idle(connection):
    if not connection.autocommit or connection.info.transaction_status.name != 'IDLE':
        raise ValueError('Jobs require idle autocommit connections')


class JobUnavailable(ValueError):
    pass


class RequestConflict(ValueError):
    pass


class QueueLimit(ValueError):
    pass


def _principal(connection, organization_id, workspace_id, identity):
    row = connection.execute('''SELECT p.id FROM identity_bindings i JOIN principals p
        ON (p.organization_id,p.id)=(i.organization_id,i.principal_id) JOIN workspace_memberships m
        ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
        WHERE i.organization_id=%s AND m.workspace_id=%s AND i.issuer=%s AND i.subject=%s
        AND i.active AND p.active AND m.active''', (organization_id, workspace_id, identity.issuer, identity.subject)).fetchone()
    return row[0] if row else None


def submit(connection, *, organization_id, workspace_id, identity, request_key, question, valid_at, known_at, context):
    _idle(connection)
    if not isinstance(question,str) or not question.strip() or len(question)>1000 or not isinstance(request_key,str) or not request_key.strip() or len(request_key)>128:
        raise ValueError('Invalid job request')
    context = dict(Applicability(tuple(context.items())).dimensions)
    payload = json.dumps(context, sort_keys=True)
    if len(payload)>4000:
        raise ValueError('Context limit')
    valid_at, known_at = utc_instant(valid_at), utc_instant(known_at)
    with connection.transaction():
        principal = _principal(connection, organization_id, workspace_id, identity)
        if principal is None:
            raise JobUnavailable('Unavailable workspace')
        # Serialize admission per verified identity across workspaces; no principal UPDATE privilege needed.
        lock_key=json.dumps([organization_id,identity.issuer,identity.subject],separators=(',',':'))
        connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(lock_key,))
        if _principal(connection,organization_id,workspace_id,identity)!=principal:
            raise JobUnavailable('Unavailable workspace')
        key = (organization_id,workspace_id,principal,identity.issuer,identity.subject,request_key)
        existing=connection.execute('''SELECT id,question,valid_at,known_at,context FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s
            AND principal_id=%s AND issuer=%s AND subject=%s AND request_key=%s''',key).fetchone()
        if existing is not None:
            if existing[1:]!=(question,valid_at,known_at,context):
                raise RequestConflict('Request key conflict')
            return existing[0]
        queued=connection.execute("""SELECT count(*) FROM answer_jobs WHERE organization_id=%s AND issuer=%s AND subject=%s
            AND status IN ('queued','running')""",(organization_id,identity.issuer,identity.subject)).fetchone()[0]
        if queued>=20:
            raise QueueLimit('Outstanding question limit')
        connection.execute('''INSERT INTO answer_jobs (organization_id,workspace_id,principal_id,issuer,subject,request_key,id,question,valid_at,known_at,context)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''', (*key,str(uuid4()),question,valid_at,known_at,payload))
        row = connection.execute('''SELECT id,question,valid_at,known_at,context FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s
            AND principal_id=%s AND issuer=%s AND subject=%s AND request_key=%s''', key).fetchone()
        if row[1:] != (question,valid_at,known_at,context):
            raise RequestConflict('Request key conflict')
        return row[0]


@dataclass(frozen=True, slots=True)
class Lease:
    organization_id: str
    job_id: str
    token: str


def claim(connection, organization_id):
    _idle(connection)
    token = str(uuid4())
    with connection.transaction():
        connection.execute("""UPDATE answer_jobs SET status='failed',lease_token=NULL,lease_until=NULL
            WHERE organization_id=%s AND status='running' AND lease_until<=clock_timestamp() AND attempts>=3""", (organization_id,))
        row = connection.execute("""SELECT id FROM answer_jobs WHERE organization_id=%s AND attempts<3 AND
            ((status='queued' AND available_at<=clock_timestamp()) OR (status='running' AND lease_until<=clock_timestamp()))
            ORDER BY available_at,id FOR UPDATE SKIP LOCKED LIMIT 1""", (organization_id,)).fetchone()
        if not row:
            return None
        connection.execute("""UPDATE answer_jobs SET status='running',attempts=attempts+1,lease_token=%s,
            lease_until=clock_timestamp()+interval '5 minutes' WHERE organization_id=%s AND id=%s""", (token,organization_id,row[0]))
        return Lease(organization_id,row[0],token)


def _live(connection, lease):
    return connection.execute("""SELECT workspace_id,principal_id,issuer,subject,question,valid_at,known_at,context FROM answer_jobs
        WHERE organization_id=%s AND id=%s AND lease_token=%s AND status='running' AND lease_until>clock_timestamp()""",
        (lease.organization_id,lease.job_id,lease.token)).fetchone()


def _scope(org,row):
    workspace,principal,issuer,subject,question,valid_at,known_at,context = row[:8]
    return dict(organization_id=org,workspace_id=workspace,identity=IdentityReference(issuer,subject),valid_at=valid_at,known_at=known_at,context=context)


def _digest(hit):
    fields = ('version_id','statement','valid_from','valid_to','recorded_at','applicability','evidence')
    payload = {k: utc_instant(hit[k]).isoformat() if isinstance(hit[k],datetime) else hit[k] for k in fields}
    return sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def _finish(connection, lease, status, result=None, manifest=None):
    _idle(connection)
    return connection.execute("""UPDATE answer_jobs SET status=CASE WHEN %s='queued' AND attempts>=3 THEN 'failed' ELSE %s END,
        result=%s::jsonb,manifest=%s::jsonb,lease_token=NULL,lease_until=NULL,available_at=clock_timestamp()+interval '10 seconds'
        WHERE organization_id=%s AND id=%s AND status='running' AND lease_token=%s AND lease_until>clock_timestamp()""",
        (status,status,json.dumps(result) if result is not None else None,json.dumps(manifest) if manifest is not None else None,
         lease.organization_id,lease.job_id,lease.token)).rowcount == 1


def process_one(connection, organization_id, **models):
    lease = claim(connection, organization_id)
    if lease is None:
        return False
    row = _live(connection,lease)
    if row is None:
        return False
    scope = _scope(organization_id,row)
    def active():
        return _live(connection,lease) is not None and _principal(connection,organization_id,row[0],scope['identity']) == row[1]
    try:
        result,hits = answer_with_manifest(connection,question=row[4],request_active=active,**scope,**models)
        if result['status'] != 'model_verified' or not active():
            return _finish(connection,lease,'needs_review')
        manifest = [{'claim_id': h['claim_id'], 'digest': _digest(h)} for h in hits]
    except BudgetDenied:
        return _finish(connection,lease,'failed')
    except Exception:
        return _finish(connection,lease,'queued')
    return _finish(connection,lease,'answered',result,manifest)


def process_governed(connection, organization_id, *, approved_routes, models):
    """Deployment worker entry point; raw process_one remains an internal test seam."""
    from ruleledger.ai.governance import answer_models
    from ruleledger.persistence.inference_usage import UsageLedger
    return process_one(connection,organization_id,**answer_models(
        ledger=UsageLedger(connection,organization_id),approved_routes=approved_routes,models=models))


def get_result(connection, *, organization_id, workspace_id, identity, job_id):
    """Missing or inaccessible jobs are indistinguishable; never return raw manifests."""
    _idle(connection)
    principal = _principal(connection,organization_id,workspace_id,identity)
    if principal is None:
        return None
    row = connection.execute('''SELECT workspace_id,principal_id,issuer,subject,question,valid_at,known_at,context,status,result,manifest
        FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s AND issuer=%s AND subject=%s AND id=%s''',
        (organization_id,workspace_id,principal,identity.issuer,identity.subject,job_id)).fetchone()
    if row is None:
        return None
    if row[8] != 'answered':
        return {'status': row[8]}
    scope = _scope(organization_id,row)
    if not row[10]:
        return {'status': 'unavailable'}
    for item in row[10]:
        current = read_claim(connection,claim_id=item['claim_id'],**scope)
        if current is None or _digest(current) != item['digest']:
            return {'status': 'unavailable'}
    if _principal(connection,organization_id,workspace_id,identity) != principal:
        return None
    return {'status': 'answered','answer': row[9]}


def list_jobs(connection, *, organization_id,workspace_id,identity,limit=50):
    """Own submitted questions and status only; answer text requires fresh get_result checks."""
    _idle(connection)
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError('Invalid history limit')
    principal=_principal(connection,organization_id,workspace_id,identity)
    if principal is None:
        raise JobUnavailable('Unavailable workspace')
    rows=connection.execute('''SELECT id,question,valid_at,known_at,created_at,status FROM answer_jobs
        WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s AND issuer=%s AND subject=%s
        ORDER BY created_at DESC,id DESC LIMIT %s''',(organization_id,workspace_id,principal,identity.issuer,identity.subject,limit)).fetchall()
    if _principal(connection,organization_id,workspace_id,identity)!=principal:
        raise JobUnavailable('Unavailable workspace')
    return [dict(zip(('job_id','question','valid_at','known_at','created_at','status'),row)) for row in rows]
