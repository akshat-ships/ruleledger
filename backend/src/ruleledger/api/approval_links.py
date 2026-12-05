"""Public routes for client approvers: no sign-in, the single-change link is the only credential.

The token travels in the JSON body, never in the URL, so it is not written to access logs or proxies; the web
page reads it from the URL fragment, which browsers do not send. Every failure about the link itself gives the
same answer, so the endpoint cannot be used to learn whether a token ever existed.
"""

from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ruleledger.persistence import approval_delivery
from ruleledger.persistence.approval_chains import ChainUnavailable
from ruleledger.persistence.approval_delivery import LinkUnavailable

Token = Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]{43}$')]
GONE = 'This approval link is not valid any more. Ask the person who sent it for a new one.'


class LinkBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    token: Token


class LinkDecision(LinkBody):
    decision_digest: Annotated[str, Field(pattern='^[0-9a-f]{64}$')]
    approve: StrictBool
    rationale: Annotated[str, Field(min_length=1, max_length=2000)]


def approval_links_router(settings, connection_factory):
    router = APIRouter(prefix='/v1/approval-links')

    def invoke(fn, **kwargs):
        try:
            with connection_factory(settings) as conn:
                return fn(conn, organization_id=settings.organization_id, **kwargs)
        except LinkUnavailable:
            raise HTTPException(404, GONE) from None
        except ChainUnavailable as exc:
            raise HTTPException(409, str(exc)[:300]) from None
        except Exception:
            raise HTTPException(503, 'Approvals are unavailable at the moment') from None

    @router.post('/preview')
    def preview(body: LinkBody):
        return invoke(approval_delivery.link_preview, token=body.token)

    @router.post('/decision')
    def decision(body: LinkDecision):
        return {'chain_status': invoke(approval_delivery.link_decide, token=body.token, decision_digest=body.decision_digest,
                                       approve=body.approve, rationale=body.rationale)}

    return router
