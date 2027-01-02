"""Authenticated owner/reviewer routes; no direct publication endpoint."""

from datetime import date, datetime, time
from base64 import b64decode
from binascii import Error as Base64Error
from typing import Annotated, Literal
from types import SimpleNamespace
import re

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import Field, StrictBool, ValidationError, model_validator
from psycopg import IntegrityError
from starlette.concurrency import run_in_threadpool

from ruleledger.domain import dates
from ruleledger.ingestion.extraction import ExtractionRejected
from ruleledger.ingestion.proposals import stage_candidate
from ruleledger.persistence import answer_trust, approval_chains, my_proposals, proposal_updates, people, value, approval_delivery, connections as connection_requests, inbound_email, knowledge_scan, lead_time, source_audience
from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.approval_chains import ChainUnavailable
from ruleledger.persistence.catalog import register_catalog_claim,mapping_hints
from ruleledger.persistence.connector_scheduler import health
from ruleledger.persistence.connector_onboarding import request_microsoft_collection,list_microsoft_requests,list_admin_reviews,decide_admin_review
from ruleledger.persistence.extraction_jobs import pending_proposals
from ruleledger.persistence.human_review import (assign_candidate,preview_candidate,decide_candidate,corroborate_candidate,list_pending,
    escalate_question,preview_question,close_question)
from ruleledger.persistence.publication import PublicationRejected
from ruleledger.persistence.source_inventory import list_revisions
from ruleledger.persistence.quarantine import submit_upload,submit_binary_upload,list_uploads,list_upload_reservations,UploadConflict,UploadLimit
from ruleledger.persistence.quarantine_review import assign_upload_review,preview_upload_review,decide_upload_review,list_upload_reviews,download_review_original
from ruleledger.persistence.quarantine_release import release_upload
from ruleledger.api.request_models import Body,Id,Reason
from ruleledger.api.release_database import release_connection
from ruleledger.api.upload_stream import parse_metadata,read_binary_stream,read_bounded_body
from ruleledger.persistence.multipart import start_upload,upload_status,put_part,complete_upload,PART_SIZE


class CatalogRequest(Body):
    topic: Annotated[str,Field(min_length=1,max_length=200)]
    label: Annotated[str,Field(min_length=1,max_length=200)]
    applicability: dict[str,str]=Field(default_factory=dict,max_length=32)


class Assignment(Body):
    reviewer_id: Id
    rationale: Reason
    # The owner's statement that only the wording changes (ADR-120); refused if the value, kind or end date differs.
    wording_only: StrictBool=False


class MicrosoftConnectionRequest(Body):
    collection_id: Annotated[str,Field(pattern=r'^[A-Za-z0-9_!.-]{1,512}$')]
    authorized: StrictBool
    provider: Literal['microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox','slack-channel']='microsoft-drive'


SenderDomain=Annotated[str,Field(min_length=3,max_length=253)]


class ConnectionRequest(Body):
    provider: Literal['microsoft-drive','microsoft-teams-channel','microsoft-teams-transcripts','microsoft-mailbox','slack-channel',
                      'google-drive','gmail-label']
    label: Annotated[str,Field(min_length=1,max_length=80)]
    link: Annotated[str|None,Field(max_length=2000)]=None
    collection_id: Annotated[str|None,Field(pattern=r'^[A-Za-z0-9_!.-]{1,512}$')]=None
    authorized: StrictBool
    # Mailbox kinds only: read mail from these domains (subdomains included) and nothing else. Empty: every sender.
    sender_domains: Annotated[list[SenderDomain],Field(max_length=50)]=[]


class ConnectionSenders(Body):
    domains: Annotated[list[SenderDomain],Field(max_length=50)]


class InboundAddressRequest(Body):
    label: Annotated[str,Field(min_length=1,max_length=80)]
    allowed_domains: Annotated[list[Annotated[str,Field(min_length=3,max_length=253)]],Field(min_length=1,max_length=20)]
    audience: Literal['workspace','reviewers','owners']


class SourceAudience(Body):
    audience: Literal['workspace','reviewers','owners']
    reason: Annotated[str,Field(min_length=3,max_length=500)]


class FindingDecision(Body):
    dismiss: StrictBool
    rationale: Annotated[str,Field(min_length=3,max_length=2000)]


class FindingRetirement(Body):
    version_id: Annotated[str,Field(min_length=1,max_length=200)]
    retire_on: date  # first day the rule no longer applies, in the workspace's time zone
    reviewer_id: Annotated[str,Field(min_length=1,max_length=200)]
    rationale: Annotated[str,Field(min_length=3,max_length=2000)]


class ConnectionPause(Body):
    paused: StrictBool


class ConnectionDisconnect(Body):
    expected_rules: Annotated[int,Field(ge=0,le=1_000_000)]
    reason: Annotated[str,Field(min_length=3,max_length=500)]


class MicrosoftAdminDecision(Body):
    approved: StrictBool
    consent_verified: StrictBool
    collection_verified: StrictBool
    identity_mapping_verified: StrictBool


class CandidateRequest(Assignment):
    claim_id: Id
    confirmed_statement: Reason
    valid_from: datetime | None=None
    # A calendar date is read as the start of that day in the workspace's time zone (midnight in India by default).
    valid_from_date: date | None=None
    valid_to: datetime | None=None
    replaces_version_id: Id | None=None

    @model_validator(mode='after')
    def _one_start(self):
        if (self.valid_from is None)==(self.valid_from_date is None):
            raise ValueError('Give exactly one of valid_from and valid_from_date')
        return self


class ChainStep(Body):
    position: Annotated[int,Field(ge=1,le=8)]
    name: Annotated[str,Field(min_length=1,max_length=60)]
    members: Annotated[list[Id],Field(min_length=1,max_length=20)]
    required: Annotated[int,Field(ge=1,le=20)]=1
    deadline_days: Annotated[int,Field(ge=1,le=30)]=1
    escalate_to: Id | None=None
    external: StrictBool=False
    share_evidence: StrictBool=False
    # Who approves: these people ('fixed'), or from the organisation, with `members` as the fallback (M38).
    members_from: Literal['fixed','manager','skip_manager','department']='fixed'


class BaselineRequest(Body):
    before: Annotated[float,Field(ge=0,le=100000)]
    basis: Annotated[str,Field(min_length=1,max_length=500)]
    measured_on: date
    now_value: Annotated[float,Field(ge=0,le=100000)]|None=None
    now_measured_on: date|None=None


class ChainRequest(Body):
    name: Annotated[str,Field(min_length=1,max_length=80)]
    steps: Annotated[list[ChainStep],Field(min_length=1,max_length=8)]
    # Which changes go through it (ADR-120); the others need only the final review.
    applies_to: Annotated[list[Literal['new','change','wording','retirement']],Field(min_length=1,max_length=4)]=['new','change','wording','retirement']


class RetireChain(Body):
    rationale: Reason


class ApprovalVote(Body):
    step: Annotated[str,Field(min_length=1,max_length=60)]
    decision_digest: Annotated[str,Field(pattern='^[0-9a-f]{64}$')]
    approve: StrictBool
    rationale: Reason


class ClientApprover(Body):
    display_name: Annotated[str,Field(min_length=1,max_length=120)]
    company: Annotated[str,Field(min_length=1,max_length=120)]
    email: Annotated[str,Field(min_length=3,max_length=320)]


class LinkRequest(Body):
    step: Annotated[str,Field(min_length=1,max_length=60)]
    principal_id: Id


class ApprovalDelegation(Body):
    step: Annotated[str,Field(min_length=1,max_length=60)]
    delegate_id: Id
    rationale: Reason


class Decision(Body):
    decision_digest: Annotated[str,Field(pattern='^[0-9a-f]{64}$')]
    approve: StrictBool
    rationale: Reason


class Corroboration(Body):
    decision_digest: Annotated[str,Field(pattern='^[0-9a-f]{64}$')]
    version_id: Id
    rationale: Reason


class Escalation(Body):
    reviewer_id: Id
    consent: StrictBool


class Resolution(Body):
    resolved: StrictBool
    rationale: Reason


class UploadRequest(Body):
    title: Annotated[str,Field(min_length=1,max_length=200)]
    media_type: Annotated[str,Field(min_length=1,max_length=32)]
    content: Annotated[str,Field(min_length=1,max_length=65536)]
    request_key: Annotated[str,Field(min_length=1,max_length=128)]
    authorized: StrictBool


class UploadReviewAssignment(Body):
    reviewer_id: Id
    authorized: StrictBool


class UploadReviewDecision(Body):
    approved: StrictBool
    rationale: Reason
    reviewed_original: StrictBool=False


class BinaryUpload(Body):
    title: Annotated[str,Field(min_length=1,max_length=200)]
    media_type: Annotated[str,Field(min_length=1,max_length=128)]
    payload_base64: Annotated[str,Field(min_length=1,max_length=22369624)]  # base64 of MAX_BINARY_BYTES (16 MiB)
    request_key: Annotated[str,Field(min_length=1,max_length=128)]
    authorized: StrictBool


class UploadRelease(Body):
    receipt_id: Id
    authorized: StrictBool
    reviewer_access: StrictBool


def _catalog(conn,*,organization_id,workspace_id,identity,**data):
    with conn.transaction(),conn.cursor() as cur:
        owner=workspace_actor(cur,(organization_id,workspace_id),identity,('owner',))
        return register_catalog_claim(conn,organization_id=organization_id,workspace_id=workspace_id,owner_id=owner,**data)


def _hints(conn,*,organization_id,workspace_id,identity,proposal_id):
    with conn.transaction(),conn.cursor() as cur:
        owner=workspace_actor(cur,(organization_id,workspace_id),identity,('owner',))
        return mapping_hints(conn,organization_id=organization_id,workspace_id=workspace_id,owner_id=owner,proposal_id=proposal_id)


def start_of_day(cur,scope,day):
    """Midnight at the start of a calendar day in the workspace's time zone."""
    cur.execute('SELECT time_zone FROM workspaces WHERE organization_id=%s AND id=%s',scope)
    return datetime.combine(day,time(0),tzinfo=dates.time_zone(cur.fetchone()[0]))


def _stage_and_assign(conn,*,organization_id,workspace_id,identity,proposal_id,reviewer_id,rationale,wording_only=False,**data):
    """Atomic mapping and independent assignment: no externally created unassigned candidate."""
    with conn.transaction(),conn.cursor() as cur:
        owner=workspace_actor(cur,(organization_id,workspace_id),identity,('owner',))
        day=data.pop('valid_from_date',None)
        if day is not None:
            data['valid_from']=start_of_day(cur,(organization_id,workspace_id),day)
        candidate=stage_candidate(conn,organization_id=organization_id,workspace_id=workspace_id,proposal_id=proposal_id,owner_id=owner,**data)
        assign_candidate(conn,organization_id=organization_id,workspace_id=workspace_id,identity=identity,candidate_id=candidate,
                         reviewer_id=reviewer_id,rationale=rationale,wording_only=wording_only)
        return candidate


def _retire_and_assign(conn,*,organization_id,workspace_id,identity,finding_id,version_id,retire_on,reviewer_id,rationale):
    """A retirement candidate and its independent reviewer, atomically (same as staging a proposal)."""
    with conn.transaction(),conn.cursor() as cur:
        retire_at=start_of_day(cur,(organization_id,workspace_id),retire_on)
        result=knowledge_scan.propose_retirement(conn,organization_id=organization_id,workspace_id=workspace_id,identity=identity,
            finding_id=finding_id,version_id=version_id,retire_at=retire_at,rationale=rationale)
        assign_candidate(conn,organization_id=organization_id,workspace_id=workspace_id,identity=identity,
                         candidate_id=result['candidate_id'],reviewer_id=reviewer_id,rationale=rationale)
        return result


def _reviewers(conn,*,organization_id,workspace_id,identity):
    """Reviewers and owners, with their names and departments; people in the caller's department first."""
    with conn.transaction(),conn.cursor() as cur:
        actor=workspace_actor(cur,(organization_id,workspace_id),identity,('owner','reviewer','employee'))
        found=people.search_members(cur,(organization_id,workspace_id),actor,limit=100)
        return [{'reviewer_id':p['principal_id'],'role':p['role'],'name':p['name'],'department':p['department'],'job_title':p['job_title']}
                for p in found]


def _people(conn,*,organization_id,workspace_id,identity,text,department,roles):
    """A picker's search: workspace members by name, email or job title, optionally one department."""
    with conn.transaction(),conn.cursor() as cur:
        actor=workspace_actor(cur,(organization_id,workspace_id),identity,('owner','reviewer','employee'))
        scope=(organization_id,workspace_id)
        return {'people':people.search_members(cur,scope,actor,text=text,department=department,roles=roles),
                'departments':people.departments(cur,scope)}


def _names(conn,*,organization_id,workspace_id,identity,ids):
    """Names for principal IDs shown on screen (members and client approvers of this workspace only)."""
    with conn.transaction(),conn.cursor() as cur:
        workspace_actor(cur,(organization_id,workspace_id),identity,('owner','reviewer','employee'))
        cur.execute('''SELECT principal_id FROM workspace_memberships WHERE organization_id=%s AND workspace_id=%s AND principal_id=ANY(%s)
            UNION SELECT principal_id FROM external_approvers WHERE organization_id=%s AND workspace_id=%s AND principal_id=ANY(%s)''',
                    (organization_id,workspace_id,ids,organization_id,workspace_id,ids))
        known=[r[0] for r in cur.fetchall()]
        return {'names':people.names(cur,organization_id,workspace_id,known)}


def _approval_routes(router,invoke,verified_identity):
    """Approval chains, votes, client approvers and what happened to your own proposals."""
    @router.get('/approval-chains')
    def chains(workspace_id:str,identity=Depends(verified_identity)):
        return {'chains':invoke(approval_chains.current_chains,workspace_id,identity)}

    @router.put('/approval-chains/{risk}')
    def define(workspace_id:str,risk:Literal['normal','high'],body:ChainRequest,identity=Depends(verified_identity)):
        steps=[s.model_dump() for s in body.steps]
        return {'chain_id':invoke(approval_chains.define_chain,workspace_id,identity,risk=risk,name=body.name,steps=steps,applies_to=body.applies_to)}

    @router.post('/approval-chains/{risk}/retirement')
    def retire(workspace_id:str,risk:Literal['normal','high'],body:RetireChain,identity=Depends(verified_identity)):
        invoke(approval_chains.retire_chain,workspace_id,identity,risk=risk,rationale=body.rationale)
        return {'status':'retired'}

    @router.get('/approvals')
    def approvals(workspace_id:str,identity=Depends(verified_identity)):
        return {'approvals':invoke(approval_chains.my_approvals,workspace_id,identity)}

    @router.get('/my-proposals')
    def my_proposals_list(workspace_id:str,identity=Depends(verified_identity)):
        """What happened to what I sent in, and to the changes I put forward (M49). Any member; their own items only."""
        return invoke(my_proposals.my_proposals,workspace_id,identity)

    @router.get('/my-proposals/unseen')
    def my_proposals_unseen(workspace_id:str,identity=Depends(verified_identity)):
        """How many of my items have news I haven't looked at (M53), for the Capture badge."""
        return invoke(proposal_updates.unseen_count,workspace_id,identity)

    @router.post('/my-proposals/seen')
    def my_proposals_seen(workspace_id:str,identity=Depends(verified_identity)):
        return invoke(proposal_updates.mark_seen,workspace_id,identity)

    @router.get('/approvals/{candidate_id}')
    def approval_preview(workspace_id:str,candidate_id:str,identity=Depends(verified_identity)):
        return invoke(approval_chains.preview_approval,workspace_id,identity,candidate_id=candidate_id)

    @router.post('/approvals/{candidate_id}/vote')
    def approval_vote(workspace_id:str,candidate_id:str,body:ApprovalVote,identity=Depends(verified_identity)):
        return {'chain_status':invoke(approval_chains.vote,workspace_id,identity,candidate_id=candidate_id,**body.model_dump())}

    @router.post('/approvals/{candidate_id}/delegation')
    def approval_delegate(workspace_id:str,candidate_id:str,body:ApprovalDelegation,identity=Depends(verified_identity)):
        invoke(approval_chains.delegate,workspace_id,identity,candidate_id=candidate_id,**body.model_dump())
        return {'status':'delegated'}

    @router.get('/client-approvers')
    def client_approvers(workspace_id:str,identity=Depends(verified_identity)):
        return {'approvers':invoke(approval_delivery.list_client_approvers,workspace_id,identity)}

    @router.post('/client-approvers',status_code=201)
    def add_client_approver(workspace_id:str,body:ClientApprover,identity=Depends(verified_identity)):
        return {'principal_id':invoke(approval_delivery.add_client_approver,workspace_id,identity,**body.model_dump())}

    @router.post('/client-approvers/{principal_id}/removal')
    def remove_client_approver(workspace_id:str,principal_id:str,body:RetireChain,identity=Depends(verified_identity)):
        invoke(approval_delivery.remove_client_approver,workspace_id,identity,principal_id=principal_id,rationale=body.rationale)
        return {'status':'removed'}

    @router.post('/approvals/{candidate_id}/links',status_code=201)
    def share_approval_link(workspace_id:str,candidate_id:str,body:LinkRequest,identity=Depends(verified_identity)):
        # The token is returned once and never stored in clear; the web app puts it after '#' so it is never sent to a server.
        return invoke(approval_delivery.share_link,workspace_id,identity,candidate_id=candidate_id,**body.model_dump())


def _report_routes(router,invoke,verified_identity):
    """Answer trust, value, lead times and approval alerts."""
    @router.get('/answer-trust')
    def answer_trust_report(workspace_id:str,days:Annotated[int,Query(ge=1,le=366)]=90,identity=Depends(verified_identity)):
        return invoke(answer_trust.answer_trust,workspace_id,identity,days=days)

    @router.get('/value')
    def value_page(workspace_id:str,days:Annotated[int,Query(ge=1,le=366)]=90,identity=Depends(verified_identity)):
        """Owner: the funnel, the outcomes and the pilot baseline compared with now (M50)."""
        return invoke(value.value_report,workspace_id,identity,days=days)

    @router.put('/value/baselines/{metric}')
    def value_baseline(workspace_id:str,metric:Literal['lookup_minutes','expert_questions_per_week','decision_to_live_days','rework_per_month'],
                       body:BaselineRequest,identity=Depends(verified_identity)):
        return invoke(value.set_baseline,workspace_id,identity,metric=metric,before=body.before,basis=body.basis,measured_on=body.measured_on,
                      now_value=body.now_value,now_measured_on=body.now_measured_on)

    @router.get('/lead-times')
    def lead_times(workspace_id:str,days:Annotated[int,Query(ge=1,le=366)]=90,identity=Depends(verified_identity)):
        return invoke(lead_time.lead_times,workspace_id,identity,days=days)

    @router.get('/approval-alerts')
    def approval_alerts(workspace_id:str,identity=Depends(verified_identity)):
        return {'alerts':invoke(approval_chains.pending_alerts,workspace_id,identity)}


def _candidate_routes(router,invoke,verified_identity):
    """Proposals, candidates, reviewers and decisions."""
    @router.get('/proposals')
    def proposals(workspace_id:str,identity=Depends(verified_identity)):
        return {'proposals':invoke(pending_proposals,workspace_id,identity)}

    @router.post('/catalog',status_code=201)
    def catalog(workspace_id:str,body:CatalogRequest,identity=Depends(verified_identity)):
        return {'claim_id':invoke(_catalog,workspace_id,identity,**body.model_dump())}

    @router.get('/proposals/{proposal_id}/mapping-hints')
    def hints(workspace_id:str,proposal_id:str,identity=Depends(verified_identity)):
        return {'hints':invoke(_hints,workspace_id,identity,proposal_id=proposal_id)}

    @router.post('/proposals/{proposal_id}/candidate',status_code=201)
    def create_candidate(workspace_id:str,proposal_id:str,body:CandidateRequest,identity=Depends(verified_identity)):
        return {'candidate_id':invoke(_stage_and_assign,workspace_id,identity,proposal_id=proposal_id,**body.model_dump())}

    @router.post('/candidates/{candidate_id}/assignment')
    def assign(workspace_id:str,candidate_id:str,body:Assignment,identity=Depends(verified_identity)):
        invoke(assign_candidate,workspace_id,identity,candidate_id=candidate_id,**body.model_dump())
        return {'status':'assigned'}

    @router.get('/reviewers')
    def reviewers(workspace_id:str,identity=Depends(verified_identity)):
        return {'reviewers':invoke(_reviewers,workspace_id,identity)}

    @router.get('/people')
    def search_people(workspace_id:str,q:Annotated[str|None,Query(max_length=100)]=None,department:Annotated[str|None,Query(max_length=128)]=None,
                      role:Annotated[Literal['approver','any'],Query()]='approver',identity=Depends(verified_identity)):
        roles=('owner','reviewer') if role=='approver' else ('owner','reviewer','employee')
        return invoke(_people,workspace_id,identity,text=(q or '').strip() or None,department=department,roles=roles)

    @router.get('/people/names')
    def people_names(workspace_id:str,ids:Annotated[list[str],Query(max_length=100)],identity=Depends(verified_identity)):
        if len(ids)>100 or any(len(i)>200 for i in ids):
            raise HTTPException(422,'Up to 100 IDs')
        return invoke(_names,workspace_id,identity,ids=sorted(set(ids)))

    @router.get('/pending')
    def pending(workspace_id:str,identity=Depends(verified_identity)):
        return invoke(list_pending,workspace_id,identity)

    @router.get('/candidates/{candidate_id}')
    def preview(workspace_id:str,candidate_id:str,identity=Depends(verified_identity)):
        return invoke(preview_candidate,workspace_id,identity,candidate_id=candidate_id)

    @router.post('/candidates/{candidate_id}/decision')
    def decide(workspace_id:str,candidate_id:str,body:Decision,identity=Depends(verified_identity)):
        publication=invoke(decide_candidate,workspace_id,identity,candidate_id=candidate_id,**body.model_dump())
        return {'status':'approved' if body.approve else 'rejected','publication_id':publication}

    @router.post('/candidates/{candidate_id}/corroboration')
    def corroborate(workspace_id:str,candidate_id:str,body:Corroboration,identity=Depends(verified_identity)):
        """Same rule as a current version: its evidence is added to that version; nothing new is published."""
        version=invoke(corroborate_candidate,workspace_id,identity,candidate_id=candidate_id,**body.model_dump())
        return {'status':'corroborated','version_id':version}


def _source_routes(router,invoke,verified_identity,settings):
    """Connections, forwarding addresses, rule findings and source revisions."""
    @router.get('/connector-health')
    def connector_health(workspace_id:str,identity=Depends(verified_identity)):
        return {'connections':invoke(health,workspace_id,identity)}

    @router.get('/connections')
    def connections(workspace_id:str,identity=Depends(verified_identity)):
        return {'connections':invoke(connection_requests.list_connections,workspace_id,identity)}

    @router.post('/connections',status_code=202)
    def request_connection(workspace_id:str,body:ConnectionRequest,identity=Depends(verified_identity)):
        return invoke(connection_requests.request_connection,workspace_id,identity,**body.model_dump())

    def _with_address(item):
        domain=settings.inbound_email_domain
        return {**item,'address':f"{item['local_part']}@{domain}" if domain else None}

    @router.get('/inbound-addresses')
    def inbound_addresses(workspace_id:str,identity=Depends(verified_identity)):
        items=invoke(inbound_email.list_addresses,workspace_id,identity)
        return {'configured':bool(settings.inbound_email_domain),'addresses':[_with_address(i) for i in items]}

    @router.post('/inbound-addresses',status_code=201)
    def create_inbound_address(workspace_id:str,body:InboundAddressRequest,identity=Depends(verified_identity)):
        if not settings.inbound_email_domain:
            raise HTTPException(409,'Forwarding addresses are not set up for this deployment')
        return _with_address(invoke(inbound_email.create_address,workspace_id,identity,**body.model_dump()))

    @router.post('/inbound-addresses/{address_id}/disable')
    def disable_inbound_address(workspace_id:str,address_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9-]{1,64}$')],identity=Depends(verified_identity)):
        return invoke(inbound_email.disable_address,workspace_id,identity,address_id=address_id)

    @router.put('/sources/{source_id}/audience')
    def source_audience_route(workspace_id:str,source_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9:_.!-]{1,300}$')],body:SourceAudience,identity=Depends(verified_identity)):
        return invoke(source_audience.set_audience,workspace_id,identity,source_id=source_id,**body.model_dump())

    @router.get('/findings')
    def findings(workspace_id:str,status:Literal['open','resolved','dismissed']='open',identity=Depends(verified_identity)):
        return {'findings':invoke(knowledge_scan.list_findings,workspace_id,identity,status=status)}

    @router.post('/findings/{finding_id}/decision')
    def finding_decision(workspace_id:str,finding_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9-]{1,64}$')],body:FindingDecision,identity=Depends(verified_identity)):
        invoke(knowledge_scan.decide_finding,workspace_id,identity,finding_id=finding_id,**body.model_dump())
        return {'status':'dismissed' if body.dismiss else 'resolved'}

    @router.post('/findings/{finding_id}/retirement',status_code=201)
    def finding_retirement(workspace_id:str,finding_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9-]{1,64}$')],body:FindingRetirement,identity=Depends(verified_identity)):
        return invoke(_retire_and_assign,workspace_id,identity,finding_id=finding_id,**body.model_dump())

    @router.post('/rules/retirement',status_code=201)
    def retire_rule(workspace_id:str,body:FindingRetirement,identity=Depends(verified_identity)):
        """Retire a rule directly (for example from an answer's sources), without a finding; review follows as usual."""
        return invoke(_retire_and_assign,workspace_id,identity,finding_id=None,**body.model_dump())

    @router.post('/connections/{request_id}/pause')
    def pause_connection(workspace_id:str,request_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9-]{1,64}$')],body:ConnectionPause,identity=Depends(verified_identity)):
        return invoke(connection_requests.set_paused,workspace_id,identity,request_id=request_id,paused=body.paused)

    @router.put('/connections/{request_id}/sender-domains')
    def connection_senders(workspace_id:str,request_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9-]{1,64}$')],body:ConnectionSenders,identity=Depends(verified_identity)):
        """Owner: read a mailbox connection's mail only from these sender domains; an empty list reads every sender."""
        return invoke(connection_requests.set_sender_domains,workspace_id,identity,request_id=request_id,domains=body.domains)

    @router.get('/connections/{request_id}/disconnect-impact')
    def connection_impact(workspace_id:str,request_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9-]{1,64}$')],identity=Depends(verified_identity)):
        return invoke(connection_requests.disconnect_impact,workspace_id,identity,request_id=request_id)

    @router.post('/connections/{request_id}/disconnect')
    def disconnect_connection(workspace_id:str,request_id:Annotated[str,Path(pattern=r'^[A-Za-z0-9-]{1,64}$')],body:ConnectionDisconnect,identity=Depends(verified_identity)):
        return invoke(connection_requests.disconnect_connection,workspace_id,identity,request_id=request_id,**body.model_dump())

    @router.get('/microsoft-onboarding')
    def microsoft_requests(workspace_id:str,identity=Depends(verified_identity)):
        return {'requests':invoke(list_microsoft_requests,workspace_id,identity)}

    @router.post('/microsoft-onboarding',status_code=202)
    def microsoft_request(workspace_id:str,body:MicrosoftConnectionRequest,identity=Depends(verified_identity)):
        return invoke(request_microsoft_collection,workspace_id,identity,**body.model_dump())

    @router.get('/microsoft-admin-reviews')
    def microsoft_admin_queue(workspace_id:str,identity=Depends(verified_identity)):
        return invoke(list_admin_reviews,workspace_id,identity,admin_subjects=settings.connector_admin_subjects,admin_issuer=settings.issuer)

    @router.post('/microsoft-admin-reviews/{request_id}')
    def microsoft_admin_decision(workspace_id:str,request_id:str,body:MicrosoftAdminDecision,identity=Depends(verified_identity)):
        return invoke(decide_admin_review,workspace_id,identity,request_id=request_id,admin_subjects=settings.connector_admin_subjects,
                      admin_issuer=settings.issuer,**body.model_dump())

    @router.get('/source-revisions')
    def source_revisions(workspace_id:str,limit:Annotated[int,Query(ge=1,le=100)]=50,
                         offset:Annotated[int,Query(ge=0,le=100000)]=0,identity=Depends(verified_identity)):
        return invoke(list_revisions,workspace_id,identity,limit=limit,offset=offset)


def _upload_routes(router,invoke,verified_identity,settings,quarantine_object_store,release_object_store):
    """Uploads: intake, second-person review and release."""
    @router.get('/uploads')
    def uploads(workspace_id:str,identity=Depends(verified_identity)):
        return {'uploads':invoke(list_uploads,workspace_id,identity),'release_enabled':bool(settings.release_database_url),'binary_enabled':settings.enable_binary_uploads}

    @router.get('/upload-reservations')
    def upload_reservations(workspace_id:str,identity=Depends(verified_identity)):
        return {'reservations':invoke(list_upload_reservations,workspace_id,identity),'storage_enabled':quarantine_object_store is not None}

    if settings.enable_binary_uploads:
        @router.post('/uploads/multipart',status_code=202)
        def multipart_start(workspace_id:str,request:Request,identity=Depends(verified_identity)):
            meta=parse_metadata(request.headers.get('x-ruleledger-upload-metadata'))
            return invoke(start_upload,workspace_id,identity,object_store=quarantine_object_store,
                require_object_storage=settings.quarantine_requires_object_storage,**meta.model_dump())

        @router.get('/uploads/multipart/{upload_id}')
        def multipart_status(workspace_id:str,upload_id:str,identity=Depends(verified_identity)):
            return invoke(upload_status,workspace_id,identity,upload_id=upload_id)

        @router.put('/uploads/multipart/{upload_id}/parts/{part_index}')
        async def multipart_part(workspace_id:str,upload_id:str,part_index:int,request:Request,identity=Depends(verified_identity)):
            size=request.headers.get('x-ruleledger-part-bytes','');digest=request.headers.get('x-ruleledger-part-sha256','')
            if not re.fullmatch(r'[0-9]{1,6}',size) or not 1<=int(size)<=PART_SIZE or not re.fullmatch('[a-f0-9]{64}',digest) or not 0<=part_index<=3:
                raise HTTPException(422,'Invalid part metadata')
            payload=await read_binary_stream(request,SimpleNamespace(size_bytes=int(size),content_sha256=digest))
            return await run_in_threadpool(invoke,put_part,workspace_id,identity,upload_id=upload_id,part_index=part_index,payload=payload,content_sha256=digest)

        @router.post('/uploads/multipart/{upload_id}/complete')
        def multipart_complete(workspace_id:str,upload_id:str,identity=Depends(verified_identity)):
            return invoke(complete_upload,workspace_id,identity,upload_id=upload_id,object_store=quarantine_object_store,
                require_object_storage=settings.quarantine_requires_object_storage)

        @router.post('/uploads/stream',status_code=202)
        async def binary_stream(workspace_id:str,request:Request,identity=Depends(verified_identity)):
            meta=parse_metadata(request.headers.get('x-ruleledger-upload-metadata'))
            payload=await read_binary_stream(request,meta)
            body=meta.model_dump(exclude={'size_bytes','content_sha256'})
            return await run_in_threadpool(invoke,submit_binary_upload,workspace_id,identity,payload=payload,
                object_store=quarantine_object_store,require_object_storage=settings.quarantine_requires_object_storage,**body)

        @router.post('/uploads/binary',status_code=202)
        async def binary_upload(workspace_id:str,request:Request,identity=Depends(verified_identity)):
            if request.headers.get('content-type','').split(';')[0].lower()!='application/json' or request.headers.get('content-encoding','identity').lower()!='identity':
                raise HTTPException(415,'Unsupported upload encoding')
            raw=await read_bounded_body(request,22375000)
            try:
                body=BinaryUpload.model_validate_json(raw).model_dump()
                payload=b64decode(body.pop('payload_base64'),validate=True)
            except (ValidationError,ValueError,Base64Error):
                raise HTTPException(422,'Invalid binary upload') from None
            return await run_in_threadpool(invoke,submit_binary_upload,workspace_id,identity,payload=payload,object_store=quarantine_object_store,require_object_storage=settings.quarantine_requires_object_storage,**body)

        @router.get('/uploads/{upload_id}/reviews/{receipt_id}/original')
        def review_original(workspace_id:str,upload_id:str,receipt_id:str,identity=Depends(verified_identity)):
            media,payload=invoke(download_review_original,workspace_id,identity,upload_id=upload_id,receipt_id=receipt_id,object_store=quarantine_object_store)
            suffix={'application/pdf':'pdf','application/vnd.openxmlformats-officedocument.wordprocessingml.document':'docx',
                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':'xlsx',
                'application/vnd.openxmlformats-officedocument.presentationml.presentation':'pptx','text/html':'html',
                'message/rfc822':'eml','text/vtt':'vtt','application/x-subrip':'srt','application/json':'json',
                'image/png':'png','image/jpeg':'jpg','image/tiff':'tif'}[media]
            return Response(payload,media_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="review-original.{suffix}"',
                'X-Content-Type-Options':'nosniff','Cache-Control':'no-store','Content-Security-Policy':'sandbox'})

    if settings.release_database_url:
        @router.post('/uploads/{upload_id}/release')
        def release(workspace_id:str,upload_id:str,body:UploadRelease,identity=Depends(verified_identity)):
            try:
                with release_connection(settings) as conn:
                    return release_upload(conn,organization_id=settings.organization_id,workspace_id=workspace_id,
                                          identity=identity,upload_id=upload_id,object_store=release_object_store,
                                          require_object_storage=settings.release_requires_object_storage,quarantine_store=quarantine_object_store,**body.model_dump())
            except PublicationRejected:
                raise HTTPException(404,'Upload release unavailable') from None
            except IntegrityError:
                raise HTTPException(409,'Upload release conflict') from None
            except ValueError:
                raise HTTPException(422,'Invalid release request') from None
            except Exception:
                raise HTTPException(503,'Release service unavailable') from None

    @router.post('/uploads/{upload_id}/assignment')
    def upload_assignment(workspace_id:str,upload_id:str,body:UploadReviewAssignment,identity=Depends(verified_identity)):
        return invoke(assign_upload_review,workspace_id,identity,upload_id=upload_id,**body.model_dump())

    @router.get('/upload-reviews')
    def upload_reviews(workspace_id:str,identity=Depends(verified_identity)):
        return {'reviews':invoke(list_upload_reviews,workspace_id,identity)}

    @router.get('/uploads/{upload_id}/reviews/{receipt_id}')
    def upload_preview(workspace_id:str,upload_id:str,receipt_id:str,identity=Depends(verified_identity)):
        return invoke(preview_upload_review,workspace_id,identity,upload_id=upload_id,receipt_id=receipt_id,object_store=quarantine_object_store)

    @router.post('/uploads/{upload_id}/reviews/{receipt_id}/decision')
    def upload_decision(workspace_id:str,upload_id:str,receipt_id:str,body:UploadReviewDecision,identity=Depends(verified_identity)):
        return invoke(decide_upload_review,workspace_id,identity,upload_id=upload_id,receipt_id=receipt_id,**body.model_dump())

    @router.post('/uploads',status_code=202)
    async def upload(workspace_id:str,request:Request,identity=Depends(verified_identity)):
        if request.headers.get('content-type','').split(';')[0].lower()!='application/json':
            raise HTTPException(415,'Only JSON text submissions are supported')
        if request.headers.get('content-encoding','identity').lower()!='identity':
            raise HTTPException(415,'Compressed submissions are not supported')
        raw=await read_bounded_body(request,400000)
        try:
            body=UploadRequest.model_validate_json(raw)
        except ValidationError:
            raise HTTPException(422,'Invalid upload request') from None
        return await run_in_threadpool(invoke,submit_upload,workspace_id,identity,object_store=quarantine_object_store,require_object_storage=settings.quarantine_requires_object_storage,**body.model_dump())


def _question_routes(router,invoke,verified_identity):
    """Questions escalated to an expert."""
    @router.post('/questions/{job_id}/escalation',status_code=201)
    def escalate(workspace_id:str,job_id:str,body:Escalation,identity=Depends(verified_identity)):
        invoke(escalate_question,workspace_id,identity,job_id=job_id,**body.model_dump())
        return {'status':'assigned'}

    @router.get('/questions/{job_id}')
    def question(workspace_id:str,job_id:str,identity=Depends(verified_identity)):
        return invoke(preview_question,workspace_id,identity,job_id=job_id)

    @router.post('/questions/{job_id}/resolution')
    def resolve(workspace_id:str,job_id:str,body:Resolution,identity=Depends(verified_identity)):
        invoke(close_question,workspace_id,identity,job_id=job_id,**body.model_dump())
        return {'status':'resolved' if body.resolved else 'dismissed'}


def governance_router(settings,verified_identity,connection_factory,*,release_object_store=None,quarantine_object_store=None):
    router=APIRouter(prefix='/v1/workspaces/{workspace_id}/governance')

    def invoke(fn,workspace_id,identity,**kwargs):
        try:
            with connection_factory(settings) as conn:
                return fn(conn,organization_id=settings.organization_id,workspace_id=workspace_id,identity=identity,**kwargs)
        except ChainUnavailable as exc:
            # Fixed reasons and owner-defined step names only; never rule text or evidence.
            raise HTTPException(409,str(exc)[:300]) from None
        except (PublicationRejected,ExtractionRejected):
            raise HTTPException(404,'Governance action unavailable') from None
        except IntegrityError:
            raise HTTPException(409,'Governance conflict') from None
        except UploadConflict:
            raise HTTPException(409,'Upload key conflict') from None
        except UploadLimit:
            raise HTTPException(429,'Quarantine intake limit reached') from None
        except inbound_email.InboundRejected as exc:
            raise HTTPException(409,str(exc)[:200]) from None  # fixed texts only
        except source_audience.AudienceRejected as exc:
            raise HTTPException(409,str(exc)[:200]) from None  # fixed texts only
        except knowledge_scan.FindingUnavailable as exc:
            raise HTTPException(409,str(exc)[:200]) from None  # fixed texts only
        except connection_requests.ConnectionStateConflict as exc:
            raise HTTPException(409,str(exc)[:200]) from None  # counts and fixed text only
        except connection_requests.ConnectionUnavailable:
            raise HTTPException(404,'Connection unavailable') from None
        except connection_requests.TargetInvalid as exc:
            raise HTTPException(422,str(exc)[:200]) from None  # fixed guidance about the link, never echoing it
        except ValueError:
            raise HTTPException(422,'Invalid governance request') from None
        except Exception:
            raise HTTPException(503,'Governance service unavailable') from None

    # Registration order is part of the published contract (docs/api/openapi.json) and decides which path matches first.
    _approval_routes(router,invoke,verified_identity)
    _report_routes(router,invoke,verified_identity)
    _candidate_routes(router,invoke,verified_identity)
    _source_routes(router,invoke,verified_identity,settings)
    _upload_routes(router,invoke,verified_identity,settings,quarantine_object_store,release_object_store)
    _question_routes(router,invoke,verified_identity)
    return router
