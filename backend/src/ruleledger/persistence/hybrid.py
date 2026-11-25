"""Internal hybrid retrieval; authorization precedes vector ranking."""

from hashlib import sha256

from ruleledger.ai.embeddings import vector_parameter
from ruleledger.domain.retrieval import fuse_rankings
from ruleledger.persistence.knowledge_read import _EVIDENCE,_ELIGIBLE,_parameters,read_claim,search_claims


def index_claim(connection, *, model,organization_id,workspace_id,identity,claim_id,valid_at,known_at,context):
    """Index one authorized published version using a trusted writer connection."""
    if not connection.autocommit or connection.info.transaction_status.name!='IDLE':
        raise ValueError('Indexing requires a fresh autocommit connection')
    args=dict(organization_id=organization_id,workspace_id=workspace_id,identity=identity,
              claim_id=claim_id,valid_at=valid_at,known_at=known_at,context=context)
    hit=read_claim(connection,**args)
    if hit is None:
        return False
    digest=sha256(hit['statement'].encode()).hexdigest()
    scope=(organization_id,workspace_id,hit['version_id'],model.model_id)
    existing=connection.execute('SELECT statement_digest FROM claim_embeddings WHERE organization_id=%s AND workspace_id=%s AND version_id=%s AND model_id=%s',scope).fetchone()
    if existing is not None:
        return existing[0]==digest
    vector=vector_parameter(model.embed(hit['statement']))
    with connection.transaction():
        current=read_claim(connection,**args)
        if current!=hit:
            return False
        connection.execute("""INSERT INTO claim_embeddings (organization_id,workspace_id,version_id,model_id,statement_digest,embedding)
            VALUES (%s,%s,%s,%s,%s,%s::vector) ON CONFLICT DO NOTHING""",(*scope,digest,vector))
        return True


def search_vectors(connection, *, organization_id,workspace_id,identity,valid_at,known_at,context,
                   model_id,query_vector,limit=6,max_distance=0.7):
    """Exact cosine retrieval; threshold is an uncalibrated synthetic default."""
    if type(limit) is not int or not 1<=limit<=10 or not 0<=max_distance<=2 or not model_id:
        raise ValueError('Invalid vector search settings')
    vector=vector_parameter(query_vector)
    parameters=_parameters(organization_id,workspace_id,identity,valid_at,known_at,context)
    eligible=_ELIGIBLE.replace('FROM claim_versions v','FROM claim_versions v JOIN claim_embeddings ve ON (ve.organization_id,ve.workspace_id,ve.version_id)=(v.organization_id,v.workspace_id,v.id)',1)
    with connection.cursor() as cur:
        cur.execute('SELECT v.claim_id,v.id,v.statement,v.valid_from,v.valid_to,v.recorded_at,c.applicability,'+_EVIDENCE+
            ',ve.embedding <=> %s::vector AS distance '+eligible+
            " AND ve.model_id=%s AND ve.statement_digest=encode(sha256(convert_to(v.statement,'UTF8')),'hex')"
            ' AND ve.embedding <=> %s::vector <= %s ORDER BY distance,v.claim_id,v.id LIMIT %s',
            (vector,*parameters,model_id,vector,max_distance,limit))
        return [dict(zip(('claim_id','version_id','statement','valid_from','valid_to','recorded_at','applicability','evidence','distance'),row)) for row in cur.fetchall()]


def hybrid_search(connection, *, question,query_vector,model_id,limit=6,**scope):
    """Fuse separate channels, then recheck exact selected versions before returning."""
    lexical=search_claims(connection,question=question,limit=10,**scope)
    semantic=search_vectors(connection,model_id=model_id,query_vector=query_vector,limit=10,**scope)
    ranked=fuse_rankings(lexical,semantic,limit=limit)
    eligible=[]
    for hit in ranked:
        current=read_claim(connection,claim_id=hit['claim_id'],**scope)
        if current is not None and current['version_id']==hit['version_id'] and current['statement']==hit['statement'] and current['evidence']==hit['evidence']:
            eligible.append(hit)
    return eligible
