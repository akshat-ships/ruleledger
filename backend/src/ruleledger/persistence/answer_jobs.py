"""Internal durable jobs. Identity must originate from a verified server adapter."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from uuid import uuid4

from ruleledger.domain.knowledge import Applicability
from ruleledger.ai.governance import BudgetDenied, ProviderFailure, QuotaReached, RateLimited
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


LEASE_SECONDS = 90  # renewed by _live; was a fixed 5 minutes (crash drill, M9b)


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
            lease_until=clock_timestamp()+make_interval(secs=>%s) WHERE organization_id=%s AND id=%s""", (token,LEASE_SECONDS,organization_id,row[0]))
        return Lease(organization_id,row[0],token)


def _live(connection, lease):
    """Still ours? Checked before every model call, and each check renews the lease, so a crashed worker's question
    is picked up within LEASE_SECONDS rather than minutes later; that outlasts the longest model call (5 s connect + 45 s read)."""
    return connection.execute("""UPDATE answer_jobs SET lease_until=clock_timestamp()+make_interval(secs=>%s)
        WHERE organization_id=%s AND id=%s AND lease_token=%s AND status='running' AND lease_until>clock_timestamp()
        RETURNING workspace_id,principal_id,issuer,subject,question,valid_at,known_at,context""",
        (LEASE_SECONDS,lease.organization_id,lease.job_id,lease.token)).fetchone()


def _scope(org,row):
    workspace,principal,issuer,subject,question,valid_at,known_at,context = row[:8]
    return dict(organization_id=org,workspace_id=workspace,identity=IdentityReference(issuer,subject),valid_at=valid_at,known_at=known_at,context=context)


def _digest(hit):
    fields = ('version_id','statement','valid_from','valid_to','recorded_at','applicability','evidence')
    payload = {k: utc_instant(hit[k]).isoformat() if isinstance(hit[k],datetime) else hit[k] for k in fields}
    return sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def _finish(connection, lease, status, result=None, manifest=None, not_covered=None, failure=None, wait_seconds=10):
    """`failure` says why an attempt failed (ADR-122); it is kept when the attempts run out and cleared on success."""
    _idle(connection)
    return connection.execute("""UPDATE answer_jobs SET status=CASE WHEN %s='queued' AND attempts>=3 THEN 'failed' ELSE %s END,
        result=%s::jsonb,manifest=%s::jsonb,not_covered=CASE WHEN %s='needs_review' THEN %s::jsonb END,failure=%s,
        lease_token=NULL,lease_until=NULL,available_at=clock_timestamp()+make_interval(secs=>%s)
        WHERE organization_id=%s AND id=%s AND status='running' AND lease_token=%s AND lease_until>clock_timestamp()""",
        (status,status,json.dumps(result,default=str) if result is not None else None,
         json.dumps(manifest) if manifest is not None else None,status,
         json.dumps(not_covered,default=str) if not_covered is not None else None,failure,wait_seconds,
         lease.organization_id,lease.job_id,lease.token)).rowcount == 1


def _catalog(connection, organization_id, workspace_id):
    """Calculators of the capabilities an owner enabled in this workspace."""
    from ruleledger.capabilities import REGISTRY, load
    names = [r[0] for r in connection.execute('SELECT capability FROM workspace_capabilities WHERE organization_id=%s AND workspace_id=%s',
                                              (organization_id, workspace_id)).fetchall() if r[0] in REGISTRY]
    modules = {name: load(name) for name in names}
    catalog = {name: {calc: {'description': m.DESCRIPTIONS[calc], 'inputs': m.INPUTS[calc]} for calc in m.DESCRIPTIONS}
               for name, m in modules.items()}
    roles = {key: role for m in modules.values() for key, role in getattr(m, 'ROLES', {}).items()}
    return catalog, roles


def _calculation_readable(connection, organization_id, workspace_id, principal, version_id):
    from ruleledger.persistence.authorization import evidence_accessible
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('SELECT source_id,revision_id,locator FROM version_evidence WHERE organization_id=%s AND workspace_id=%s AND version_id=%s',
                    (organization_id, workspace_id, version_id))
        return evidence_accessible(cur, organization_id, principal, cur.fetchall())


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
    from ruleledger.domain.answer_card import answered_card, calculation_card, not_covered_card
    from ruleledger.domain.routing import route_question, route_role
    from ruleledger.persistence.answer_card import enrich
    question, principal = row[4], row[1]
    card_scope = dict(organization_id=organization_id, workspace_id=row[0], principal_id=principal,
                      as_of=scope['valid_at'], known_at=scope['known_at'])
    try:
        catalog, roles = _catalog(connection, organization_id, row[0])
        route = route_question(models['reranker'], question, catalog) if catalog and active() else None
        if route is not None:
            from ruleledger.persistence.capabilities import calculate
            calc = calculate(connection, organization_id=organization_id, workspace_id=row[0], identity=scope['identity'],
                             capability=route['capability'], calculator=route['calculator'], inputs=route['inputs'],
                             valid_at=scope['valid_at'], known_at=scope['known_at'])
            if calc['status'] == 'calculated' and active():
                versions = [c['version_id'] for c in calc['citations']]
                card = calculation_card(question=question, as_of=scope['valid_at'], known_at=scope['known_at'],
                                        calculation=calc, enrichment=enrich(connection, version_ids=versions, **card_scope))
                return _finish(connection,lease,'answered',{'status':'calculated','card':card},
                               [{'version_id': v, 'kind': 'calculation'} for v in versions])
        result,hits = answer_with_manifest(connection,question=question,request_active=active,**scope,**models)
        if result['status'] != 'model_verified' or not active():
            card = not_covered_card(question=question, as_of=scope['valid_at'], route=route_role(roles, question))
            return _finish(connection,lease,'needs_review',not_covered=card)
        manifest = [{'claim_id': h['claim_id'], 'digest': _digest(h)} for h in hits]
        cited = [c['version_id'] for s in result['sentences'] for c in s['citations']]
        result = {**result, 'card': answered_card(question=question, as_of=scope['valid_at'], known_at=scope['known_at'],
                                                   composition=result, enrichment=enrich(connection, version_ids=cited, **card_scope))}
    except RateLimited:  # too many calls this minute: wait, then try again
        return _finish(connection,lease,'queued',failure='ai_busy',wait_seconds=60)
    except QuotaReached:  # the monthly limit: retrying can't help
        return _finish(connection,lease,'failed',failure='ai_limit')
    except BudgetDenied:  # AI not set up or switched off
        return _finish(connection,lease,'failed',failure='ai_off')
    except ProviderFailure:  # the model provider didn't answer: retried, then failed, and never shown as "not covered"
        return _finish(connection,lease,'queued',failure='ai_unavailable',wait_seconds=20)
    except Exception:
        return _finish(connection,lease,'queued',failure='error')
    return _finish(connection,lease,'answered',result,manifest)


def process_governed(connection, organization_id, *, approved_routes, models):
    """Deployment worker entry point; raw process_one remains an internal test seam."""
    from ruleledger.ai.governance import answer_models
    from ruleledger.persistence.inference_usage import UsageLedger
    return process_one(connection,organization_id,**answer_models(
        ledger=UsageLedger(connection,organization_id),approved_routes=approved_routes,models=models))


DELAYED_SECONDS = 120  # a question nobody has started on for two minutes means the answering service isn't running


def service_status(connection, *, organization_id, workspace_id, identity):
    """Whether answers can be prepared right now, from this workspace's own recent questions (ADR-122). Counts only.

    `limit` and `off` stop answering until someone acts; `unavailable` means the AI provider is failing (questions are
    retried); `delayed` means questions are waiting and nothing has picked them up. Each holds only until a later
    question is answered."""
    _idle(connection)
    if _principal(connection,organization_id,workspace_id,identity) is None:
        return None
    row = connection.execute("""WITH recent AS (SELECT status,failure,created_at,attempts,available_at FROM answer_jobs
            WHERE organization_id=%s AND workspace_id=%s AND created_at>clock_timestamp()-interval '15 minutes')
        SELECT max(created_at) FILTER (WHERE status IN ('answered','needs_review')),
               max(created_at) FILTER (WHERE failure='ai_limit'), max(created_at) FILTER (WHERE failure='ai_off'),
               max(created_at) FILTER (WHERE failure IN ('ai_unavailable','ai_busy')),
               extract(epoch FROM clock_timestamp()-min(available_at) FILTER (WHERE status='queued' AND attempts=0))
        FROM recent""", (organization_id,workspace_id)).fetchone()
    delivered, limit, off, failing, waiting = row
    after = lambda t: t is not None and (delivered is None or t > delivered)  # noqa: E731
    for state, at in (('limit',limit),('off',off),('unavailable',failing)):
        if after(at):
            return {'state': state, 'since': at}
    if waiting is not None and float(waiting) > DELAYED_SECONDS:
        return {'state': 'delayed', 'waiting_seconds': round(float(waiting))}
    return {'state': 'ok'}


def get_result(connection, *, organization_id, workspace_id, identity, job_id):
    """Missing or inaccessible jobs are indistinguishable; never return raw manifests."""
    _idle(connection)
    principal = _principal(connection,organization_id,workspace_id,identity)
    if principal is None:
        return None
    row = connection.execute('''SELECT workspace_id,principal_id,issuer,subject,question,valid_at,known_at,context,status,result,manifest,not_covered
        FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s AND issuer=%s AND subject=%s AND id=%s''',
        (organization_id,workspace_id,principal,identity.issuer,identity.subject,job_id)).fetchone()
    if row is None:
        return None
    if row[8] in ('queued','running','failed'):
        failure = connection.execute('SELECT failure,attempts FROM answer_jobs WHERE organization_id=%s AND id=%s',
                                     (organization_id,job_id)).fetchone()
        if row[8] == 'failed':
            return {'status': 'failed', 'reason': failure[0] or 'error'}
        if failure[0]:  # an earlier attempt failed and it will be tried again
            return {'status': row[8], 'retrying': failure[0], 'attempts': failure[1]}
    if row[8] == 'needs_review' and row[11] is not None:
        return {'status': 'needs_review', 'not_covered': row[11]}  # who to ask; never rule content
    if row[8] != 'answered':
        return {'status': row[8]}
    scope = _scope(organization_id,row)
    if not row[10]:
        return {'status': 'unavailable'}
    for item in row[10]:
        if item.get('kind') == 'calculation':  # parameters read at a fixed known_at; recheck access only
            if not _calculation_readable(connection,organization_id,workspace_id,principal,item['version_id']):
                return {'status': 'unavailable'}
            continue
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


FEEDBACK_CHANNELS = ('web', 'teams', 'agent')


def record_feedback(connection, *, organization_id, workspace_id, identity, job_id, helpful, channel):
    """The asker marks their own answer helpful or not; a later click replaces the earlier one."""
    _idle(connection)
    if type(helpful) is not bool or channel not in FEEDBACK_CHANNELS or not isinstance(job_id, str) or not 0 < len(job_id) <= 200:
        raise ValueError('Invalid feedback')
    with connection.transaction():
        principal = _principal(connection, organization_id, workspace_id, identity)
        if principal is None:
            raise JobUnavailable('Unavailable workspace')
        row = connection.execute('''SELECT 1 FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s AND id=%s AND principal_id=%s
            AND issuer=%s AND subject=%s AND status IN ('answered','needs_review')''',
            (organization_id, workspace_id, job_id, principal, identity.issuer, identity.subject)).fetchone()
        if row is None:
            raise JobUnavailable('Answer unavailable')
        connection.execute('''INSERT INTO answer_feedback (organization_id,workspace_id,job_id,issuer,subject,helpful,channel)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,job_id)
            DO UPDATE SET helpful=EXCLUDED.helpful,channel=EXCLUDED.channel,recorded_at=clock_timestamp()''',
            (organization_id, workspace_id, job_id, identity.issuer, identity.subject, helpful, channel))
