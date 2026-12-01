"""Internal owner-managed catalog and advisory conflict inspection."""

import json
from uuid import uuid4

from ruleledger.domain.intelligence import normalize_label, rank_labels
from ruleledger.domain.knowledge import Applicability
from ruleledger.ingestion.proposals import _membership
from ruleledger.persistence.authority import SOURCE_STATUSES, ConflictUnavailable, assess_candidate
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.entities import resolve_client
from ruleledger.persistence.publication import PublicationRejected, _review_snapshot
from ruleledger.persistence.audit import record as audit


def register_catalog_claim(connection, *, organization_id,workspace_id,owner_id,topic,label,applicability):
    """Create a new owner-confirmed stable identity, never a published statement."""
    topic_key,label_key = normalize_label(topic),normalize_label(label)
    scope = (organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        _membership(cur,scope,owner_id,owner=True)
        if 'client' in applicability:  # one canonical client name per scope (aliases resolve to it)
            applicability = {**applicability,'client':resolve_client(cur,scope,applicability['client'])}
        dimensions = Applicability(tuple(applicability.items()))
        scope_key = json.dumps(dict(dimensions.dimensions),sort_keys=True,separators=(',',':'))
        topic_id = str(uuid4())
        cur.execute("""INSERT INTO knowledge_topics (organization_id,workspace_id,id,label,normalized_label,approved_by)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,normalized_label) DO NOTHING""",
            (*scope,topic_id,topic,topic_key,owner_id))
        cur.execute('SELECT id FROM knowledge_topics WHERE organization_id=%s AND workspace_id=%s AND normalized_label=%s FOR UPDATE',(*scope,topic_key))
        topic_id = cur.fetchone()[0]
        cur.execute('SELECT claim_id FROM claim_catalog WHERE organization_id=%s AND workspace_id=%s AND topic_id=%s AND normalized_label=%s AND scope_key=%s',(*scope,topic_id,label_key,scope_key))
        row = cur.fetchone()
        if row:
            return row[0]
        claim_id = str(uuid4())
        cur.execute('INSERT INTO claims VALUES (%s,%s,%s,%s::jsonb)',(*scope,claim_id,scope_key))
        cur.execute('INSERT INTO claim_catalog VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',(*scope,claim_id,topic_id,label,label_key,scope_key,owner_id))
        audit(cur,scope,actor=owner_id,action='register_claim',subject_type='claim',subject_id=claim_id,topic=topic,label=label,scope=scope_key)
        return claim_id


def mapping_hints(connection, *, organization_id,workspace_id,owner_id,proposal_id):
    """Rank only catalog labels whose published evidence is accessible to the owner."""
    scope = (organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        _membership(cur,scope,owner_id,owner=True)
        cur.execute('SELECT statement,source_id,revision_id,locator FROM extraction_proposals WHERE organization_id=%s AND workspace_id=%s AND id=%s',(*scope,proposal_id))
        proposal = cur.fetchone()
        if proposal is None or not evidence_accessible(cur,scope[0],owner_id,[proposal[1:]]):
            raise PublicationRejected('Proposal unavailable')
        cur.execute("""SELECT c.claim_id,c.label FROM claim_catalog c WHERE c.organization_id=%s AND c.workspace_id=%s
            AND EXISTS (SELECT 1 FROM claim_versions v WHERE v.organization_id=c.organization_id AND v.workspace_id=c.workspace_id
              AND v.claim_id=c.claim_id AND v.retracted_at IS NULL
              AND EXISTS (SELECT 1 FROM version_evidence e WHERE e.organization_id=v.organization_id AND e.workspace_id=v.workspace_id AND e.version_id=v.id)
              AND NOT EXISTS (SELECT 1 FROM version_evidence e WHERE e.organization_id=v.organization_id AND e.workspace_id=v.workspace_id AND e.version_id=v.id
                AND NOT EXISTS (SELECT 1 FROM revision_access_grants g WHERE g.organization_id=e.organization_id AND g.source_id=e.source_id
                    AND g.revision_id=e.revision_id AND g.principal_id=%s AND g.revoked_at IS NULL AND g.expires_at>statement_timestamp())))
            ORDER BY c.claim_id LIMIT 1000""",(*scope,owner_id))
        return rank_labels(proposal[0],cur.fetchall())


def set_source_authority(connection, *, organization_id,workspace_id,owner_id,source_id,revision_id,rank,rationale,status='current'):
    """Owner-approved rank (lower = more authoritative) and lifecycle; only current sources win."""
    if type(rank) is not int or not 0<=rank<=100 or not isinstance(rationale,str) or not rationale.strip() or status not in SOURCE_STATUSES:
        raise ValueError('Invalid authority policy')
    scope = (organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        _membership(cur,scope,owner_id,owner=True)
        if not evidence_accessible(cur,scope[0],owner_id,[(source_id,revision_id,'')]):
            raise PublicationRejected('Source evidence unavailable')
        cur.execute("""INSERT INTO source_authority (organization_id,workspace_id,source_id,rank,rationale,approved_by,status)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,source_id)
            DO UPDATE SET rank=EXCLUDED.rank,rationale=EXCLUDED.rationale,approved_by=EXCLUDED.approved_by,approved_at=now(),status=EXCLUDED.status""",
            (*scope,source_id,rank,rationale,owner_id,status))
        audit(cur,scope,actor=owner_id,action='set_source_authority',subject_type='source',subject_id=source_id,rank=rank,status=status,rationale=rationale)


def inspect_candidate_conflicts(connection, *, organization_id,workspace_id,candidate_id,reviewer_id):
    """Return authorized overlapping versions and a deterministic authority recommendation.

    The recommendation (ported MVP resolution: authority beats recency, practice never
    overrides a rule, unranked sources never win) is advice bound into the decision
    digest; the reviewer still decides. Inaccessible evidence prevents comparison.
    """
    scope = (organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        candidate,evidence,digest,applicability = _review_snapshot(cur,scope,candidate_id,reviewer_id)
        claim_id,statement,start,end,_,_ = candidate
        cur.execute("""SELECT id,statement,valid_from,valid_to FROM claim_versions WHERE organization_id=%s AND workspace_id=%s
            AND claim_id=%s AND retracted_at IS NULL AND tstzrange(valid_from,valid_to,'[)') && tstzrange(%s,%s,'[)')
            ORDER BY valid_from LIMIT 21""",(*scope,claim_id,start,end))
        versions = cur.fetchall()
        if len(versions)>20:
            raise PublicationRejected('Comparison unavailable')
        def ranks(items):
            result = []
            for source_id in sorted({item[0] for item in items}):
                cur.execute('SELECT rank FROM source_authority WHERE organization_id=%s AND workspace_id=%s AND source_id=%s',(*scope,source_id))
                row = cur.fetchone()
                result.append((source_id,row[0] if row else None))
            return result
        reviewed = []
        for version_id,prior,prior_start,prior_end in versions:
            cur.execute('SELECT source_id,revision_id,locator FROM version_evidence WHERE organization_id=%s AND workspace_id=%s AND version_id=%s',(*scope,version_id))
            prior_evidence = cur.fetchall()
            if not evidence_accessible(cur,scope[0],reviewer_id,prior_evidence):
                raise PublicationRejected('Comparison unavailable')
            reviewed.append(dict(version_id=version_id,statement=prior,valid_from=prior_start,valid_to=prior_end,
                                 source_ranks=ranks(prior_evidence),relation='equivalent' if statement.strip()==prior.strip() else 'unclear'))
        try:
            recommendation = assess_candidate(cur,scope,candidate=candidate,evidence=evidence,applicability=applicability,
                                              reviewer_id=reviewer_id,candidate_id=candidate_id)
        except ConflictUnavailable as exc:
            raise PublicationRejected('Comparison unavailable') from exc
        return dict(review_digest=digest,proposed_statement=statement,source_ranks=ranks(evidence),overlaps=reviewed,
                    recommendation=recommendation)
