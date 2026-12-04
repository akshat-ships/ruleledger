"""Embedding index maintenance: every published rule version gets an embedding for the configured model.

Run by the worker. Versions are embedded regardless of who may read them: the vector table is only ever searched
through the same evidence, time and applicability predicate as lexical search (hybrid.search_vectors), so an
embedding grants no access. Erased versions are skipped and are never embedded again. The model call happens
outside any transaction; the row is written only if the version still has the same statement and is not erased.
"""

from hashlib import sha256

from ruleledger.ai.embeddings import vector_parameter

# Erasure and indexing must not interleave, or an embedding of erased text could be written after the purge
# deleted embeddings. A row lock (FOR SHARE) would need UPDATE on claim_versions, which the worker role must not
# have, so both sides use a transaction-level advisory lock per organization instead.
EMBEDDING_LOCK_SHARED = "SELECT pg_advisory_xact_lock_shared(hashtext('ruleledger.embeddings'), hashtext(%s))"
EMBEDDING_LOCK_EXCLUSIVE = "SELECT pg_advisory_xact_lock(hashtext('ruleledger.embeddings'), hashtext(%s))"


def index_pending(connection, organization_id, *, model, limit=10) -> int:
    """Embed up to `limit` versions that have no embedding for this model. Returns how many were written."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Invalid indexing batch')
    if not connection.autocommit or connection.info.transaction_status.name != 'IDLE':
        raise ValueError('Indexing requires a fresh autocommit connection')
    pending = connection.execute('''SELECT v.workspace_id, v.id, v.statement FROM claim_versions v
        WHERE v.organization_id=%s AND v.purged_at IS NULL AND NOT EXISTS (
            SELECT 1 FROM claim_embeddings e WHERE e.organization_id=v.organization_id AND e.workspace_id=v.workspace_id
              AND e.version_id=v.id AND e.model_id=%s)
        ORDER BY v.recorded_at, v.id LIMIT %s''', (organization_id, model.model_id, limit)).fetchall()
    written = 0
    for workspace_id, version_id, statement in pending:
        vector = vector_parameter(model.embed(statement))  # metered by the governed model; no transaction open
        digest = sha256(statement.encode()).hexdigest()
        with connection.transaction():
            connection.execute(EMBEDDING_LOCK_SHARED, (organization_id,))
            unchanged = connection.execute('''SELECT 1 FROM claim_versions WHERE organization_id=%s AND workspace_id=%s AND id=%s
                AND statement=%s AND purged_at IS NULL''', (organization_id, workspace_id, version_id, statement)).fetchone()
            if unchanged is None:
                continue
            written += connection.execute('''INSERT INTO claim_embeddings (organization_id,workspace_id,version_id,model_id,statement_digest,embedding)
                VALUES (%s,%s,%s,%s,%s,%s::vector) ON CONFLICT DO NOTHING''',
                (organization_id, workspace_id, version_id, model.model_id, digest, vector)).rowcount
    return written


def index_governed(connection, organization_id, *, approved_routes, models, limit=10) -> int:
    """Worker entry point: the embedding call goes through the approved route and the usage ledger."""
    from ruleledger.ai.governance import GovernedModel
    from ruleledger.persistence.inference_usage import UsageLedger
    model = GovernedModel(models['embedding'], approved_routes['embedding'], 'embedding', UsageLedger(connection, organization_id))
    return index_pending(connection, organization_id, model=model, limit=limit)
