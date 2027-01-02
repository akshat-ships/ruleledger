"""Owner-authorized durable extraction pipeline; proposals are never published automatically."""

from dataclasses import dataclass
from uuid import uuid4

from ruleledger.ai.governance import BudgetDenied, GovernedModel, RateLimited
from ruleledger.ingestion.extraction import EvidenceChanged, ExtractionRejected
from ruleledger.ingestion.proposals import extract_revision
from ruleledger.persistence.human_review import _actor
from ruleledger.persistence.inference_usage import UsageLedger
from ruleledger.persistence.source_inventory import source_names
from ruleledger.persistence.triage import triage_revision


def _idle(connection):
    if not connection.autocommit or connection.info.transaction_status.name!='IDLE':
        raise ExtractionRejected('Extraction queue requires idle autocommit connection')


def configure(connection, *, organization_id,workspace_id,identity,model_id,enabled):
    if type(enabled) is not bool or not isinstance(model_id,str) or not model_id.strip() or len(model_id)>512:
        raise ExtractionRejected('Invalid extraction policy')
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        owner=_actor(cur,scope,identity,('owner',))
        cur.execute('''INSERT INTO extraction_policies VALUES (%s,%s,%s,%s,%s,%s,%s,1)
            ON CONFLICT (organization_id,workspace_id) DO UPDATE SET owner_id=EXCLUDED.owner_id,issuer=EXCLUDED.issuer,
            subject=EXCLUDED.subject,model_id=EXCLUDED.model_id,enabled=EXCLUDED.enabled,generation=extraction_policies.generation+1
            RETURNING generation''',(*scope,owner,identity.issuer,identity.subject,model_id,enabled))
        generation=cur.fetchone()[0]
        cur.execute("""UPDATE extraction_jobs SET status='superseded',lease_token=NULL,lease_until=NULL
            WHERE organization_id=%s AND workspace_id=%s AND policy_generation<>%s AND status IN ('queued','running')""",(*scope,generation))
        return generation


# Eligibility is current identity, active owner membership and current source ACL.
_OWNER='''JOIN identity_bindings i ON (i.organization_id,i.issuer,i.subject,i.principal_id)=(p.organization_id,p.issuer,p.subject,p.owner_id)
    JOIN principals u ON (u.organization_id,u.id)=(p.organization_id,p.owner_id)
    JOIN workspace_memberships m ON (m.organization_id,m.workspace_id,m.principal_id)=(p.organization_id,p.workspace_id,p.owner_id)'''
_ACTIVE='p.enabled AND i.active AND u.active AND m.active AND m.role=\'owner\''


def discover(connection,organization_id):
    _idle(connection)
    # An owner relabelled a message after the revision was extracted: extract it again.
    requeued=connection.execute('''UPDATE extraction_jobs j SET status='queued',attempts=0,run_id=NULL,available_at=clock_timestamp()
        WHERE j.organization_id=%s AND j.status IN ('ready','needs_review') AND EXISTS (SELECT 1 FROM message_triage t
            WHERE (t.organization_id,t.workspace_id,t.source_id,t.revision_id)=(j.organization_id,j.workspace_id,j.source_id,j.revision_id)
            AND t.method='owner' AND t.decided_at>j.available_at-interval '10 seconds')''',(organization_id,)).rowcount  # finish sets available_at 10 s ahead
    return requeued+connection.execute('''INSERT INTO extraction_jobs (organization_id,workspace_id,source_id,revision_id,policy_generation)
        SELECT p.organization_id,p.workspace_id,j.source_id,j.revision_id,p.generation FROM extraction_policies p '''+_OWNER+'''
        JOIN workspace_sources s ON (s.organization_id,s.workspace_id)=(p.organization_id,p.workspace_id)
        JOIN ingestion_jobs j ON (j.organization_id,j.source_id)=(s.organization_id,s.source_id)
        JOIN revision_access_grants g ON (g.organization_id,g.source_id,g.revision_id,g.principal_id)=(j.organization_id,j.source_id,j.revision_id,p.owner_id)
        WHERE p.organization_id=%s AND '''+_ACTIVE+''' AND j.status='parsed' AND g.revoked_at IS NULL AND g.expires_at>statement_timestamp()
        AND NOT EXISTS (SELECT 1 FROM extraction_jobs x WHERE (x.organization_id,x.workspace_id,x.source_id,x.revision_id,x.policy_generation)
            =(p.organization_id,p.workspace_id,j.source_id,j.revision_id,p.generation))
        ORDER BY j.available_at,p.workspace_id,j.source_id,j.revision_id LIMIT 50 ON CONFLICT DO NOTHING''',(organization_id,)).rowcount


@dataclass(frozen=True,slots=True)
class Lease:
    organization_id: str
    workspace_id: str
    source_id: str
    revision_id: str
    generation: int
    token: str
    owner_id: str
    model_id: str

    @property
    def key(self):
        return (self.organization_id,self.workspace_id,self.source_id,self.revision_id,self.generation)


_KEY='organization_id=%s AND workspace_id=%s AND source_id=%s AND revision_id=%s AND policy_generation=%s'


def claim(connection,organization_id):
    _idle(connection)
    with connection.transaction(),connection.cursor() as cur:
        cur.execute("""UPDATE extraction_jobs SET status='failed',lease_token=NULL,lease_until=NULL WHERE organization_id=%s
            AND status='running' AND attempts>=3 AND lease_until<=clock_timestamp()""",(organization_id,))
        cur.execute('''SELECT j.workspace_id,j.source_id,j.revision_id,j.policy_generation,p.owner_id,p.model_id FROM extraction_jobs j
            JOIN extraction_policies p ON (p.organization_id,p.workspace_id,p.generation)=(j.organization_id,j.workspace_id,j.policy_generation) '''+_OWNER+'''
            WHERE j.organization_id=%s AND '''+_ACTIVE+''' AND j.attempts<3 AND
            ((j.status='queued' AND j.available_at<=clock_timestamp()) OR (j.status='running' AND j.lease_until<=clock_timestamp()))
            ORDER BY j.available_at,j.workspace_id,j.source_id,j.revision_id FOR UPDATE OF j SKIP LOCKED LIMIT 1''',(organization_id,))
        row=cur.fetchone()
        if row is None:
            return None
        lease=Lease(organization_id,*row[:4],str(uuid4()),*row[4:])
        cur.execute("UPDATE extraction_jobs SET status='running',attempts=attempts+1,lease_token=%s,lease_until=clock_timestamp()+interval '5 minutes' WHERE "+_KEY,(lease.token,*lease.key))
        return lease


def active(cur,lease):
    cur.execute('''SELECT 1 FROM extraction_policies p '''+_OWNER+''' WHERE p.organization_id=%s AND p.workspace_id=%s
        AND p.generation=%s AND p.owner_id=%s AND p.model_id=%s AND '''+_ACTIVE+' FOR SHARE OF p,i,u,m',
        (lease.organization_id,lease.workspace_id,lease.generation,lease.owner_id,lease.model_id))
    if not cur.fetchone():
        return False
    cur.execute("SELECT 1 FROM extraction_jobs WHERE "+_KEY+" AND status='running' AND lease_token=%s AND lease_until>clock_timestamp() FOR UPDATE",(*lease.key,lease.token))
    return cur.fetchone() is not None


def wait_for_capacity(connection,lease):
    """The per-minute AI call limit was reached (M51): try again in a minute, without using up one of the three attempts."""
    _idle(connection)
    with connection.transaction(),connection.cursor() as cur:
        if not active(cur,lease):
            return False
        cur.execute("""UPDATE extraction_jobs SET status='queued',attempts=greatest(attempts-1,0),lease_token=NULL,lease_until=NULL,
            available_at=clock_timestamp()+interval '60 seconds' WHERE organization_id=%s AND workspace_id=%s AND source_id=%s
            AND revision_id=%s AND policy_generation=%s""",lease.key)
        return True


def finish(connection,lease,status,run_id=None):
    _idle(connection)
    if status not in ('queued','ready','needs_review','failed') or (status=='ready')!=(run_id is not None):
        raise ExtractionRejected('Invalid extraction outcome')
    with connection.transaction(),connection.cursor() as cur:
        if not active(cur,lease):
            return False
        cur.execute("""UPDATE extraction_jobs SET status=CASE WHEN %s='queued' AND attempts>=3 THEN 'failed' ELSE %s END,
            run_id=%s,lease_token=NULL,lease_until=NULL,available_at=clock_timestamp()+interval '10 seconds' WHERE """+_KEY,
            (status,status,run_id,*lease.key))
        if status=='ready':
            from ruleledger.persistence.proposal_updates import nothing_found
            nothing_found(cur,(lease.organization_id,lease.workspace_id),lease.source_id,run_id)  # tell the sender (M58)
        return True


def process_one(connection,organization_id,*,route,model):
    """One job, with model calls metered and authorization checked before and after."""
    lease=claim(connection,organization_id)
    if lease is None:
        return False
    if route.model_id!=lease.model_id:
        return finish(connection,lease,'failed')
    try:
        governed=GovernedModel(model,route,'extract',UsageLedger(connection,organization_id))
        where=dict(organization_id=organization_id,workspace_id=lease.workspace_id,source_id=lease.source_id,
            revision_id=lease.revision_id,actor_id=lease.owner_id,model=governed,request_active=lambda cur:active(cur,lease))
        triage_revision(connection,**where)  # communications only; metered under the extraction route
        run=extract_revision(connection,**where)
    except RateLimited:
        return wait_for_capacity(connection,lease)
    except BudgetDenied:
        return finish(connection,lease,'failed')
    except EvidenceChanged:
        return finish(connection,lease,'queued')
    except ExtractionRejected:
        return finish(connection,lease,'needs_review')
    except Exception:
        return finish(connection,lease,'queued')
    return finish(connection,lease,'ready',run)


def pending_proposals(connection,*,organization_id,workspace_id,identity):
    """Current owner and source authorization; no cross-workspace proposal disclosure.

    One entry per change: proposals in the same open change case are grouped under the earliest mention the owner
    may read, with the others listed as `mentions` (each with its relation: supports, restates or contradicts).
    Proposals in a case that was already staged are not listed again.
    """
    with connection.transaction(),connection.cursor() as cur:
        owner=_actor(cur,(organization_id,workspace_id),identity,('owner',))
        cur.execute('''SELECT p.id,p.kind,p.statement,p.source_id,p.revision_id,p.locator,p.quote,p.effective_date_hint,
            p.effective_phrase,p.effective_basis,p.effective_note,p.effective_reference,p.case_id,p.case_relation,c.first_mention_at,p.warnings,
            (SELECT b.ocr_confidence FROM canonical_blocks b WHERE (b.organization_id,b.source_id,b.revision_id,b.locator)=(p.organization_id,p.source_id,p.revision_id,p.locator))
            FROM extraction_proposals p JOIN revision_access_grants g ON (g.organization_id,g.source_id,g.revision_id)=(p.organization_id,p.source_id,p.revision_id)
            LEFT JOIN change_cases c ON (c.organization_id,c.workspace_id,c.id)=(p.organization_id,p.workspace_id,p.case_id)
            WHERE p.organization_id=%s AND p.workspace_id=%s AND p.candidate_id IS NULL AND g.principal_id=%s
            AND g.revoked_at IS NULL AND g.expires_at>statement_timestamp() AND (c.id IS NULL OR c.status='open')
            ORDER BY COALESCE(c.first_mention_at,p.effective_reference),p.effective_reference,p.id LIMIT 300''',(organization_id,workspace_id,owner))
        fields=('proposal_id','kind','statement','source_id','revision_id','locator','quote','effective_date_hint',
                'effective_phrase','effective_basis','effective_note','effective_reference','case_id','case_relation','first_mention_at','warnings','ocr_confidence')
        entries,cases=[],{}
        for row in cur.fetchall():
            item=dict(zip(fields,row))
            case=item['case_id']
            if case is None:
                entries.append(item|{'mentions':[]})
            elif case not in cases:
                cases[case]=item|{'mentions':[]}
                entries.append(cases[case])
            else:
                cases[case]['mentions'].append({k:item[k] for k in ('proposal_id','statement','source_id','revision_id','locator','quote',
                    'case_relation','effective_date_hint','effective_phrase','effective_reference','warnings','ocr_confidence')})
                cases[case]['case_warnings']=sorted(set(cases[case].get('case_warnings') or cases[case]['warnings'])|set(item['warnings']))
        # Only sources the owner holds a live grant for reach this point (the join above), so naming them reveals nothing new.
        names=source_names(cur,organization_id,workspace_id,[e['source_id'] for e in entries]+[m['source_id'] for e in entries for m in e['mentions']])
        for entry in entries:
            entry['source_title']=names.get(entry['source_id'])
            for m in entry['mentions']:
                m['source_title']=names.get(m['source_id'])
            entry['contradictions']=sum(m['case_relation']=='contradicts' for m in entry['mentions'])
            entry['warnings']=sorted(set(entry.pop('case_warnings',None) or entry['warnings']))  # any mention's warning shows on the change
        return entries[:100]
