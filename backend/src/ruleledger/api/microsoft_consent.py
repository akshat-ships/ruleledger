"""Opt-in authenticated POST boundary; no unauthenticated OAuth callback route."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee
from ruleledger.persistence.microsoft_sessions import ConsentSessions
from ruleledger.persistence.publication import PublicationRejected


@dataclass(frozen=True,slots=True)
class ConsentBinding:
    coordinator: ConsentSessions
    employee: ApprovedEmployee
    connection_factory: object


class ConsentCallback(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    state: str=Field(min_length=1,max_length=1024)
    code: str=Field(min_length=1,max_length=16384)


def consent_router(settings,verified_identity,resolve_binding):
    if not callable(resolve_binding):
        raise ValueError('Trusted consent binding resolver required')
    router=APIRouter(prefix='/v1/workspaces/{workspace_id}/microsoft-consent/{request_id}')

    def binding(workspace_id,request_id,identity):
        result=resolve_binding(settings.organization_id,workspace_id,str(request_id),identity)
        if not isinstance(result,ConsentBinding) or not isinstance(result.coordinator,ConsentSessions) or not isinstance(result.employee,ApprovedEmployee) or not callable(result.connection_factory):
            raise ConnectorRejected('Consent unavailable')
        reg=result.coordinator.registration
        if (reg.organization_id,reg.workspace_id,reg.request_id,reg.identity_issuer,result.employee.subject)!=(
            settings.organization_id,workspace_id,str(request_id),identity.issuer,identity.subject
        ):
            raise ConnectorRejected('Consent unavailable')
        return result

    @router.get('/availability')
    def availability(workspace_id:str,request_id:UUID,identity=Depends(verified_identity)):
        try:
            binding(workspace_id,request_id,identity)
            return {'available':True}
        except (ConnectorRejected,PublicationRejected):
            raise HTTPException(404,'Consent unavailable') from None
        except Exception:
            raise HTTPException(503,'Consent service unavailable') from None

    @router.post('/sessions',status_code=201)
    def begin(workspace_id:str,request_id:UUID,identity=Depends(verified_identity)):
        try:
            selected=binding(workspace_id,request_id,identity)
            with selected.connection_factory() as conn:
                result=selected.coordinator.begin(conn,employee=selected.employee,identity=identity)
            return {'session_id':result['session_id'],'authorization_url':result['authorization_url']}
        except (ConnectorRejected,PublicationRejected):
            raise HTTPException(404,'Consent unavailable') from None
        except Exception:
            raise HTTPException(503,'Consent service unavailable') from None

    @router.post('/sessions/{session_id}/complete')
    def complete(workspace_id:str,request_id:UUID,session_id:UUID,body:ConsentCallback,identity=Depends(verified_identity)):
        try:
            selected=binding(workspace_id,request_id,identity)
            with selected.connection_factory() as conn:
                selected.coordinator.complete(conn,session_id=str(session_id),identity=identity,
                    response=body.model_dump(),expected_employee=selected.employee)
            return {'status':'consent_recorded'}
        except (ConnectorRejected,PublicationRejected):
            raise HTTPException(404,'Consent unavailable') from None
        except Exception:
            raise HTTPException(503,'Consent service unavailable') from None
    return router
