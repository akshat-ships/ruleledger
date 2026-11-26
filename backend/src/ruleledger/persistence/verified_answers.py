"""Internal answer orchestration; not exposed through the public API."""

from ruleledger.domain.verified_answers import compose_answer
from ruleledger.persistence.hybrid import hybrid_search
from ruleledger.persistence.knowledge_read import read_claim


def answer_question(connection, *, question, embedding, reranker, generator, verifier, **scope):
    def require_idle():
        if not connection.autocommit or connection.info.transaction_status.name != 'IDLE':
            raise RuntimeError('Answer inference requires an idle autocommit connection')

    require_idle()
    if not isinstance(question, str) or not question.strip() or len(question) > 1000:
        raise ValueError('Invalid question')
    if generator.model_id == verifier.model_id:
        raise ValueError('Generator and verifier must have distinct model IDs')
    vector = embedding.embed(question)
    require_idle()
    hits = hybrid_search(connection, question=question, query_vector=vector,
                         model_id=embedding.model_id, limit=10, **scope)

    def still_authorized():
        require_idle()
        for hit in hits:
            current = read_claim(connection, claim_id=hit['claim_id'], **scope)
            if current is None or any(current[k] != hit[k] for k in current):
                return False
        return True

    return compose_answer(question=question, hits=hits, reranker=reranker,
                          generator=generator, verifier=verifier, still_authorized=still_authorized)
