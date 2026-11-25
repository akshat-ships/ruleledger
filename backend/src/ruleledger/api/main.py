"""Minimal read-only API. Run only with an explicitly configured trust boundary."""

from datetime import datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from ruleledger.api.authentication import AuthenticationDenied, TokenVerifier
from ruleledger.api.config import Settings
from ruleledger.api.database import read_connection
from ruleledger.persistence.knowledge_read import read_claim, search_claims
from ruleledger.domain.answers import evidence_response


class ClaimQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    valid_at: datetime
    known_at: datetime
    context: dict[str, str] = Field(default_factory=dict, max_length=32)


class SearchQuery(ClaimQuery):
    question: str = Field(min_length=1,max_length=1000)
    limit: int = Field(default=6,ge=1,le=10)


def create_app(settings: Settings | None = None, *, connection_factory=read_connection):
    settings = settings or Settings.from_environment()
    verifier = TokenVerifier(settings)
    app = FastAPI(title='Ruleledger', version='0.1.0', docs_url=None, redoc_url=None, openapi_url=None)
    bearer = HTTPBearer(auto_error=False)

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

    return app
