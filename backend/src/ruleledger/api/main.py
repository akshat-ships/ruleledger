"""Minimal read-only API. Run only with an explicitly configured trust boundary."""

from datetime import datetime
import logging
import re
import time
from uuid import uuid4
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Response, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from ruleledger.api.authentication import AuthenticationDenied, TokenVerifier
from ruleledger.api.config import Settings
from ruleledger.api.database import read_connection, answer_connection
from ruleledger.api.governance import governance_router
from ruleledger.api.governance_database import governance_connection
from ruleledger.persistence.answer_jobs import submit, get_result, list_jobs, record_feedback, service_status, JobUnavailable, RequestConflict, QueueLimit
from ruleledger.persistence.knowledge_read import read_claim, search_claims
from ruleledger.domain.answers import evidence_response
from ruleledger.observability import event

ACCESS=logging.getLogger('ruleledger.api')
REQUEST_ID=re.compile(r'[A-Za-z0-9-]{8,64}')


class ClaimQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    valid_at: datetime
    known_at: datetime
    context: dict[str, str] = Field(default_factory=dict, max_length=32)


class SearchQuery(ClaimQuery):
    question: str = Field(min_length=1,max_length=1000)
    limit: int = Field(default=6,ge=1,le=10)


class Feedback(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    helpful: bool


class AnswerQuery(ClaimQuery):
    request_key: str = Field(min_length=1,max_length=128)
    question: str = Field(min_length=1,max_length=1000)


def create_app(settings: Settings | None = None, *, connection_factory=read_connection, job_connection_factory=answer_connection,
               governance_connection_factory=governance_connection,release_object_store=None,quarantine_object_store=None,
               microsoft_consent_binding=None,teams_binding=None,entra_keys=None,scim_connection_factory=None,slack_binding=None,
               inbound_email_binding=None,administration_connection_factory=None,directory_factory=None,start_directory_schedule=False):
    settings = settings or Settings.from_environment()
    if settings.release_database_url and settings.release_requires_object_storage and release_object_store is None:
        raise ValueError('Approved release object storage required')
    if settings.governance_database_url and settings.quarantine_requires_object_storage and quarantine_object_store is None:
        raise ValueError('Approved quarantine object storage required')
    if quarantine_object_store is not None and release_object_store is not None and quarantine_object_store.bucket==release_object_store.bucket:
        raise ValueError('Separate quarantine and approved evidence buckets required')
    if settings.entra_tenant_id:
        from ruleledger.api.entra_auth import EntraTokenVerifier
        verifier = EntraTokenVerifier(settings, keys=entra_keys)
    else:
        verifier = TokenVerifier(settings)
    app = FastAPI(title='Ruleledger', version='0.1.0', docs_url=None, redoc_url=None, openapi_url=None)
    bearer = HTTPBearer(auto_error=False)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request,_exc):
        # The default validation response can echo submitted private content.
        return JSONResponse(status_code=422,content={'detail':'Invalid request'},headers={'Cache-Control':'no-store'})

    @app.middleware('http')
    async def no_cache(request,call_next):
        response=await call_next(request)
        if request.url.path.startswith('/v1/'):
            response.headers['Cache-Control']='no-store'
        return response

    @app.middleware('http')
    async def access_log(request,call_next):
        # One event per request: route template (not the path or query string), status and duration. No bodies.
        incoming=request.headers.get('x-request-id','')
        request_id=incoming if REQUEST_ID.fullmatch(incoming) else str(uuid4())
        started=time.perf_counter()
        status=500
        try:
            response=await call_next(request)
            status=response.status_code
            response.headers['X-Request-Id']=request_id
            return response
        finally:
            route=request.scope.get('route')
            event(ACCESS,'http.request',organization_id=settings.organization_id,request_id=request_id,method=request.method,
                  route=getattr(route,'path','unmatched'),status=status,duration_ms=round((time.perf_counter()-started)*1000,1))

    def verified_identity(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        try:
            if credentials is None:
                raise AuthenticationDenied('Invalid access token')
            return verifier.verify(credentials.credentials)
        except AuthenticationDenied:
            raise HTTPException(401, 'Authentication required', headers={'WWW-Authenticate':'Bearer'}) from None

    @app.get('/health/live')
    def live():
        return {'status': 'ok'}

    @app.get('/health/ready')
    def ready():
        # The load balancer's check: the read role can connect and row security is enforced. No details on failure.
        try:
            with connection_factory(settings) as conn:
                conn.execute('SELECT 1')
        except Exception:
            return JSONResponse(status_code=503,content={'status':'unavailable'},headers={'Cache-Control':'no-store'})
        return {'status': 'ready'}

    @app.post('/v1/workspaces/{workspace_id}/claims/{claim_id}/lookup')
    def lookup(workspace_id: str, claim_id: str, query: ClaimQuery, response: Response,
               identity=Depends(verified_identity)):
        response.headers['Cache-Control'] = 'no-store'
        try:
            with connection_factory(settings) as conn:
                result = read_claim(conn, organization_id=settings.organization_id,
                    workspace_id=workspace_id, identity=identity, claim_id=claim_id,
                    valid_at=query.valid_at, known_at=query.known_at, context=query.context)
        except ValueError:
            raise HTTPException(422, 'Invalid query') from None
        except Exception:
            raise HTTPException(503, 'Knowledge service unavailable') from None
        if result is None:
            raise HTTPException(404, 'Knowledge unavailable', headers={'Cache-Control':'no-store'})
        return result

    @app.post('/v1/workspaces/{workspace_id}/search')
    def search(workspace_id: str, query: SearchQuery, response: Response,
               identity=Depends(verified_identity)):
        response.headers['Cache-Control'] = 'no-store'
        try:
            with connection_factory(settings) as conn:
                hits = search_claims(conn,organization_id=settings.organization_id,
                    workspace_id=workspace_id,identity=identity,question=query.question,
                    valid_at=query.valid_at,known_at=query.known_at,context=query.context,limit=query.limit)
        except ValueError:
            raise HTTPException(422,'Invalid search query') from None
        except Exception:
            raise HTTPException(503,'Knowledge service unavailable') from None
        return evidence_response(hits)

    if settings.answer_database_url:
        @app.post('/v1/workspaces/{workspace_id}/answers',status_code=202)
        def create_answer(workspace_id: str,query: AnswerQuery,identity=Depends(verified_identity)):
            try:
                with job_connection_factory(settings,identity,write=True) as conn:
                    job_id=submit(conn,organization_id=settings.organization_id,workspace_id=workspace_id,identity=identity,
                        request_key=query.request_key,question=query.question,valid_at=query.valid_at,known_at=query.known_at,context=query.context)
            except JobUnavailable:
                raise HTTPException(404,'Workspace unavailable') from None
            except RequestConflict:
                raise HTTPException(409,'Request key conflict') from None
            except QueueLimit:
                raise HTTPException(429,'Outstanding question limit') from None
            except ValueError:
                raise HTTPException(422,'Invalid question') from None
            except Exception:
                raise HTTPException(503,'Answer service unavailable') from None
            return {'job_id':job_id}

        @app.get('/v1/workspaces/{workspace_id}/answers')
        def answer_history(workspace_id: str,limit: Annotated[int,Query(ge=1,le=100)]=50,identity=Depends(verified_identity)):
            try:
                with job_connection_factory(settings,identity,write=False) as conn:
                    jobs=list_jobs(conn,organization_id=settings.organization_id,workspace_id=workspace_id,identity=identity,limit=limit)
            except JobUnavailable:
                raise HTTPException(404,'Workspace unavailable') from None
            except Exception:
                raise HTTPException(503,'Answer service unavailable') from None
            return {'jobs':jobs}

        @app.get('/v1/workspaces/{workspace_id}/answer-service')
        def answer_service(workspace_id: str,identity=Depends(verified_identity)):
            """Can answers be prepared right now? Shown on Ask before anyone waits (M51)."""
            try:
                with job_connection_factory(settings,identity,write=False) as conn:
                    status=service_status(conn,organization_id=settings.organization_id,workspace_id=workspace_id,identity=identity)
            except Exception:
                raise HTTPException(503,'Answer service unavailable') from None
            if status is None:
                raise HTTPException(404,'Workspace unavailable')
            return status

        @app.get('/v1/workspaces/{workspace_id}/answers/{job_id}')
        def poll_answer(workspace_id: str,job_id: str,identity=Depends(verified_identity)):
            try:
                with job_connection_factory(settings,identity,write=False) as conn:
                    result=get_result(conn,organization_id=settings.organization_id,workspace_id=workspace_id,identity=identity,job_id=job_id)
            except Exception:
                raise HTTPException(503,'Answer service unavailable') from None
            if result is None or result['status']=='unavailable':
                raise HTTPException(404,'Answer unavailable')
            return result

        @app.post('/v1/workspaces/{workspace_id}/answers/{job_id}/feedback')
        def answer_feedback(workspace_id: str,job_id: str,body: Feedback,identity=Depends(verified_identity)):
            try:
                with job_connection_factory(settings,identity,write=True) as conn:
                    record_feedback(conn,organization_id=settings.organization_id,workspace_id=workspace_id,identity=identity,
                                    job_id=job_id,helpful=body.helpful,channel='web')
            except JobUnavailable:
                raise HTTPException(404,'Answer unavailable') from None
            except ValueError:
                raise HTTPException(422,'Invalid feedback') from None
            except Exception:
                raise HTTPException(503,'Answer service unavailable') from None
            return {'status':'recorded'}

    if settings.governance_database_url:
        app.include_router(governance_router(settings,verified_identity,governance_connection_factory,release_object_store=release_object_store,quarantine_object_store=quarantine_object_store))
        from ruleledger.api.knowledge import knowledge_router
        app.include_router(knowledge_router(settings,verified_identity,governance_connection_factory,quarantine_object_store=quarantine_object_store))
        from ruleledger.api.approval_links import approval_links_router
        app.include_router(approval_links_router(settings,governance_connection_factory))
    if settings.scim_token_sha256:
        from ruleledger.api.scim import scim_router
        from ruleledger.api.scim_database import scim_connection
        app.include_router(scim_router(settings, scim_connection_factory or scim_connection))
    if settings.enable_agent_api:
        from ruleledger.api.agent_mcp import agent_router
        from ruleledger.persistence.changes import change_feed
        app.include_router(agent_router(settings, verifier.verify, connection_factory,
            governance_connection_factory if settings.governance_database_url else None,
            read_claim=read_claim, search_claims=search_claims, change_feed=change_feed if settings.governance_database_url else None))
    if (teams_binding is None)!=(settings.teams_bot_app_id is None):
        raise ValueError('Teams bot needs both its settings and its verifier and client')
    if settings.administration_database_url:
        from ruleledger.api.administration import administration_connection, administration_router
        app.include_router(administration_router(settings,verified_identity,administration_connection_factory or administration_connection))
        from ruleledger.api.directory import directory_reader, directory_router, start_schedule
        from ruleledger.api.scim_database import scim_connection
        people_factory = directory_factory or (lambda: directory_reader(settings))
        app.include_router(directory_router(settings,verified_identity,administration_connection_factory or administration_connection,
                                            scim_connection_factory or scim_connection,people_factory))
        if start_directory_schedule and settings.directory_client_id and settings.directory_sync_minutes:
            import threading
            app.state.directory_stop = threading.Event()
            app.state.directory_thread = start_schedule(settings,scim_connection_factory or scim_connection,people_factory,stop=app.state.directory_stop)
    if inbound_email_binding is not None:
        if not settings.inbound_email_domain:
            raise ValueError('Inbound email needs RULELEDGER_INBOUND_EMAIL_DOMAIN')
        from ruleledger.api.inbound_email import inbound_email_router
        app.include_router(inbound_email_router(settings,inbound_email_binding))
    if slack_binding is not None:
        if not settings.governance_database_url:
            raise ValueError('Slack events need the governance database')
        from ruleledger.api.slack import slack_router
        app.include_router(slack_router(settings,slack_binding,governance_connection_factory=governance_connection_factory))
    if teams_binding is not None:
        from ruleledger.api.teams import teams_router
        app.include_router(teams_router(settings,teams_binding,answer_connection_factory=job_connection_factory,
                                        governance_connection_factory=governance_connection_factory))
    if microsoft_consent_binding is not None:
        from ruleledger.api.microsoft_consent import consent_router
        app.include_router(consent_router(settings,verified_identity,microsoft_consent_binding))
    return app
