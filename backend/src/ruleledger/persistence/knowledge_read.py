"""Permission-aware single-claim lookup. Not an external API or full retriever."""

import json
import re

from ruleledger.domain.knowledge import Applicability
from ruleledger.domain.temporal import utc_instant
from ruleledger.persistence.authorization import IdentityReference


# Reused by exact lookup and search so they cannot diverge on authorization.
_EVIDENCE = """(SELECT jsonb_agg(jsonb_build_object('source_id',e.source_id,
                        'revision_id',e.revision_id,'locator',e.locator)
                        ORDER BY e.source_id,e.revision_id,e.locator)
                     FROM version_evidence e WHERE e.organization_id=v.organization_id
                       AND e.workspace_id=v.workspace_id AND e.version_id=v.id)"""
_ELIGIBLE = """FROM claim_versions v
            JOIN claims c ON (c.organization_id,c.workspace_id,c.id)=(v.organization_id,v.workspace_id,v.claim_id)
            JOIN identity_bindings i ON i.organization_id=v.organization_id AND i.issuer=%s AND i.subject=%s AND i.active
            JOIN principals p ON p.organization_id=i.organization_id AND p.id=i.principal_id AND p.active
            JOIN workspace_memberships m ON m.organization_id=v.organization_id AND m.workspace_id=v.workspace_id
                AND m.principal_id=p.id AND m.active
            WHERE v.organization_id=%s AND v.workspace_id=%s
              AND tstzrange(v.valid_from,v.valid_to,'[)') @> %s::timestamptz
              AND tstzrange(v.recorded_at,v.retracted_at,'[)') @> %s::timestamptz
              AND c.applicability <@ %s::jsonb
              AND EXISTS (SELECT 1 FROM version_evidence e WHERE e.organization_id=v.organization_id
                  AND e.workspace_id=v.workspace_id AND e.version_id=v.id)
              AND NOT EXISTS (SELECT 1 FROM version_evidence e WHERE e.organization_id=v.organization_id
                  AND e.workspace_id=v.workspace_id AND e.version_id=v.id
                  AND NOT EXISTS (SELECT 1 FROM revision_access_grants g
                     WHERE g.organization_id=e.organization_id AND g.source_id=e.source_id
                       AND g.revision_id=e.revision_id AND g.principal_id=p.id
                       AND g.revoked_at IS NULL AND g.expires_at > statement_timestamp()))"""


def _parameters(organization_id,workspace_id,identity,valid_at,known_at,context):
    dimensions = Applicability(tuple(context.items()))
    return (identity.issuer,identity.subject,organization_id,workspace_id,utc_instant(valid_at),
            utc_instant(known_at),json.dumps(dict(dimensions.dimensions)))


def read_claim(connection, *, organization_id: str, workspace_id: str,
               identity: IdentityReference, claim_id: str, valid_at, known_at,
               context: dict[str, str]):
    """Read only when identity, membership and all evidence grants are current.

    Return None for absent or unavailable knowledge. Dates affect knowledge
    selection, not authorization. Use a fresh READ COMMITTED transaction; caller
    must recheck before asynchronous delivery, not reuse an old database snapshot.
    """
    parameters = _parameters(organization_id,workspace_id,identity,valid_at,known_at,context)
    with connection.cursor() as cur:
        cur.execute('SELECT v.id,v.statement,v.valid_from,v.valid_to,v.recorded_at,c.applicability,'+_EVIDENCE+' '+_ELIGIBLE+' AND v.claim_id=%s',(*parameters,claim_id))
        row = cur.fetchone()
        if row is None:
            return None
        return dict(zip(("version_id", "statement", "valid_from", "valid_to", "recorded_at", "applicability", "evidence"), row))


def search_claims(connection, *, organization_id,workspace_id,identity,question,valid_at,known_at,context,limit=6):
    """Bounded lexical retrieval of already-published eligible claims, not an answer verdict."""
    if not isinstance(question,str) or not question.strip() or len(question)>1000 or type(limit) is not int or not 1<=limit<=10:
        raise ValueError('Invalid search query')
    tokens = list(dict.fromkeys(re.findall(r'[^\W_]+',question.casefold())))
    if len(tokens)>64:
        raise ValueError('Too many search terms')
    parameters = _parameters(organization_id,workspace_id,identity,valid_at,known_at,context)
    if not tokens:
        return []
    query = ' OR '.join(tokens)
    vector = "to_tsvector('english',v.statement)"
    tsquery = "websearch_to_tsquery('english',%s)"
    with connection.cursor() as cur:
        cur.execute('SELECT v.claim_id,v.id,v.statement,v.valid_from,v.valid_to,v.recorded_at,c.applicability,'+_EVIDENCE+
                    ',ts_rank_cd('+vector+','+tsquery+') AS score '+_ELIGIBLE+
                    ' AND '+vector+' @@ '+tsquery+' ORDER BY score DESC,v.claim_id,v.id LIMIT %s',
                    (query,*parameters,query,limit))
        return [dict(zip(('claim_id','version_id','statement','valid_from','valid_to','recorded_at','applicability','evidence','score'),row))
                for row in cur.fetchall()]
