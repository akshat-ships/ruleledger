"""Deterministic authority recommendations and owner-visible conflict records.

Bridges the published knowledge store to `ruleledger.domain.authority` (ported from the
legacy MVP). A recommendation is advice bound into the reviewer's decision digest; it
never publishes, retracts or decides anything by itself (authority beats recency, but a
named human still approves). Only statements whose evidence the reviewer can access are
compared, and only the candidate's claim plus the general rule for the same catalog
label are fetched, never the whole knowledge base.
"""

import json
from uuid import uuid4

from ruleledger.domain.temporal import utc_instant
from ruleledger.domain.authority import GENERAL, Assertion, recommend
from ruleledger.domain.values import compare_values
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.audit import record as audit

MAX_RELATED = 20
SOURCE_STATUSES = frozenset({'current', 'superseded', 'draft'})


class ConflictUnavailable(ValueError):
    pass


def _scope_key(applicability) -> str:
    return json.dumps(dict(sorted((applicability or {}).items())), sort_keys=True, separators=(',', ':'))


def _source_policy(cur, scope, evidence):
    """Best owner-approved (rank, status) across a statement's evidence sources."""
    sources = sorted({item[0] for item in evidence})
    policies = []
    for source_id in sources:
        cur.execute('SELECT rank,status FROM source_authority WHERE organization_id=%s AND workspace_id=%s AND source_id=%s',
                    (*scope, source_id))
        row = cur.fetchone()
        if row:
            policies.append((row[1] != 'current', row[0], row[1], source_id))
    if not policies:
        return None, 'unknown', sources[0]
    _, rank, status, label = min(policies)
    return rank, status, label


def _related_claims(cur, scope, claim_id, candidate_scope):
    """The candidate's claim, plus the general claim with the same catalog label."""
    cur.execute('SELECT topic_id,normalized_label FROM claim_catalog WHERE organization_id=%s AND workspace_id=%s AND claim_id=%s',
                (*scope, claim_id))
    row = cur.fetchone()
    claims = {claim_id: candidate_scope}
    if row is not None and candidate_scope != GENERAL:
        cur.execute("""SELECT claim_id,scope_key FROM claim_catalog WHERE organization_id=%s AND workspace_id=%s
            AND topic_id=%s AND normalized_label=%s AND scope_key='{}'""", (*scope, *row))
        claims.update(dict(cur.fetchall()))
    return claims


def assess_candidate(cur, scope, *, candidate, evidence, applicability, reviewer_id, candidate_id):
    """Recommendation for one reviewed candidate, inside the caller's transaction.

    `candidate`, `evidence` and `applicability` come from the review snapshot, so the
    reviewer's access has already been checked for the candidate itself.
    """
    claim_id, statement, start, end, _, _ = candidate
    cur.execute('SELECT kind,typed_value FROM candidates WHERE organization_id=%s AND workspace_id=%s AND id=%s',
                (*scope, candidate_id))
    kind, typed_value = cur.fetchone()
    if kind == 'retirement':  # ends one named rule; nothing to compare values with
        rank, status, label = _source_policy(cur, scope, evidence)
        target = candidate[5]
        return dict(basis='deterministic', action='retire',
                    reason=f'Ends the current rule from {utc_instant(start).date().isoformat()}; it stays on record and answers for earlier dates.',
                    replaces_version_id=target, candidate_source=dict(source_id=label, rank=rank, status=status),
                    assessments=[], conflicts=[])
    candidate_scope = _scope_key(applicability)
    claims = _related_claims(cur, scope, claim_id, candidate_scope)
    cur.execute("""SELECT id,claim_id,statement,valid_from,valid_to,kind,typed_value FROM claim_versions
        WHERE organization_id=%s AND workspace_id=%s AND claim_id=ANY(%s) AND retracted_at IS NULL
        AND tstzrange(valid_from,valid_to,'[)') && tstzrange(%s,%s,'[)')
        ORDER BY valid_from,id LIMIT %s""", (*scope, list(claims), start, end, MAX_RELATED + 1))
    versions = cur.fetchall()
    if len(versions) > MAX_RELATED:
        raise ConflictUnavailable('Too many overlapping statements; narrow the validity first')
    rank, status, label = _source_policy(cur, scope, evidence)
    mine = Assertion('candidate', claim_id, candidate_scope, typed_value, kind, statement, label, label,
                     status, rank, start, end)
    published = []
    for version_id, version_claim, text, v_start, v_end, v_kind, v_value in versions:
        cur.execute('SELECT source_id,revision_id,locator FROM version_evidence WHERE organization_id=%s AND workspace_id=%s AND version_id=%s',
                    (*scope, version_id))
        v_evidence = cur.fetchall()
        if not evidence_accessible(cur, scope[0], reviewer_id, v_evidence):
            raise ConflictUnavailable('Comparison unavailable')
        v_rank, v_status, v_label = _source_policy(cur, scope, v_evidence)
        published.append(Assertion(version_id, claim_id, claims[version_claim], v_value, v_kind, text, v_label,
                                   v_label, v_status, v_rank, v_start, v_end))
    rec = recommend(mine, published, lambda a, b: compare_values(a.value, b.value))
    conflicts = []
    for c in rec.conflicts:
        other = c.other_key if c.authoritative_key == 'candidate' else c.authoritative_key
        conflicts.append(dict(kind=c.kind, version_id=other, reason=c.reason,
                              authoritative='candidate' if c.authoritative_key == 'candidate' else 'version'))
    return dict(
        basis='deterministic', action=rec.action, reason=rec.reason,
        replaces_version_id=rec.replaces_key if rec.replaces_key and rec.replaces_key != 'candidate' else None,
        candidate_source=dict(source_id=label, rank=rank, status=status),
        assessments=[dict(version_id=p.key, status=p.status, reason=p.reason) for p in published],
        conflicts=conflicts,
    )


def record_conflicts(cur, scope, *, claim_id, candidate_id, actor, recommendation, decided_rationale=None):
    """Persist the recommendation's conflicts; decided when recorded with a review decision."""
    for c in recommendation.get('conflicts', ()):
        decided = decided_rationale is not None
        cur.execute("""INSERT INTO knowledge_conflicts (organization_id,workspace_id,id,claim_id,candidate_id,version_id,kind,
            authoritative,reason,opened_by,status,decided_by,decided_at,rationale)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN clock_timestamp() END,%s)
            ON CONFLICT (organization_id,workspace_id,candidate_id,version_id,kind) DO UPDATE SET
              status=EXCLUDED.status,decided_by=EXCLUDED.decided_by,decided_at=EXCLUDED.decided_at,rationale=EXCLUDED.rationale
            WHERE knowledge_conflicts.status='open' AND EXCLUDED.status<>'open'""",
            (*scope, str(uuid4()), claim_id, candidate_id, c['version_id'], c['kind'], c['authoritative'], c['reason'],
             actor, 'resolved' if decided else 'open', actor if decided else None, decided, decided_rationale))


def _actor(cur, scope, identity, roles):
    from ruleledger.persistence.human_review import _actor as actor
    return actor(cur, scope, identity, roles)


def _conflict_evidence(cur, scope, candidate_id, version_id):
    cur.execute('SELECT source_id,revision_id,locator FROM candidate_evidence WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s',
                (*scope, candidate_id))
    items = cur.fetchall()
    cur.execute('SELECT source_id,revision_id,locator FROM version_evidence WHERE organization_id=%s AND workspace_id=%s AND version_id=%s',
                (*scope, version_id))
    return items + cur.fetchall()


def flag_candidate_conflicts(connection, *, organization_id, workspace_id, identity, candidate_id):
    """Record a candidate's conflicts as open for the process owner without deciding it."""
    from ruleledger.persistence.publication import _review_snapshot
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner', 'reviewer'))
        candidate, evidence, _, applicability = _review_snapshot(cur, scope, candidate_id, actor)
        rec = assess_candidate(cur, scope, candidate=candidate, evidence=evidence, applicability=applicability,
                               reviewer_id=actor, candidate_id=candidate_id)
        record_conflicts(cur, scope, claim_id=candidate[0], candidate_id=candidate_id, actor=actor, recommendation=rec)
        audit(cur, scope, actor=actor, action='flag_conflicts', subject_type='candidate', subject_id=candidate_id, count=len(rec['conflicts']))
        return len(rec['conflicts'])


def list_conflicts(connection, *, organization_id, workspace_id, identity, status='open', limit=100):
    """Conflicts whose evidence on both sides the owner or reviewer may currently read."""
    if status not in ('open', 'resolved', 'dismissed') or type(limit) is not int or not 0 < limit <= 100:
        raise ConflictUnavailable('Invalid conflict query')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner', 'reviewer'))
        cur.execute("""SELECT k.id,k.claim_id,k.candidate_id,k.version_id,k.kind,k.authoritative,k.reason,k.opened_at,
                c.statement,v.statement,k.decided_by,k.rationale
            FROM knowledge_conflicts k
            JOIN candidates c ON (c.organization_id,c.workspace_id,c.id)=(k.organization_id,k.workspace_id,k.candidate_id)
            JOIN claim_versions v ON (v.organization_id,v.workspace_id,v.id)=(k.organization_id,k.workspace_id,k.version_id)
            WHERE k.organization_id=%s AND k.workspace_id=%s AND k.status=%s ORDER BY k.opened_at,k.id LIMIT 500""",
            (*scope, status))
        out = []
        for row in cur.fetchall():
            if len(out) >= limit:
                break
            if evidence_accessible(cur, scope[0], actor, _conflict_evidence(cur, scope, row[2], row[3])):
                out.append(dict(zip(('id', 'claim_id', 'candidate_id', 'version_id', 'kind', 'authoritative', 'reason',
                                     'opened_at', 'candidate_statement', 'version_statement', 'decided_by', 'rationale'), row)))
        return out


def decide_conflict(connection, *, organization_id, workspace_id, identity, conflict_id, dismiss, rationale):
    """Owner closes an open conflict. Changing knowledge still goes through candidate review."""
    if type(dismiss) is not bool or not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise ConflictUnavailable('Explicit decision and rationale required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT candidate_id,version_id FROM knowledge_conflicts WHERE organization_id=%s AND workspace_id=%s
            AND id=%s AND status='open' FOR UPDATE""", (*scope, conflict_id))
        row = cur.fetchone()
        if row is None or not evidence_accessible(cur, scope[0], actor, _conflict_evidence(cur, scope, *row)):
            raise ConflictUnavailable('Conflict unavailable')
        cur.execute("""UPDATE knowledge_conflicts SET status=%s,decided_by=%s,decided_at=clock_timestamp(),rationale=%s
            WHERE organization_id=%s AND workspace_id=%s AND id=%s""",
            ('dismissed' if dismiss else 'resolved', actor, rationale, *scope, conflict_id))
        audit(cur, scope, actor=actor, action='dismiss_conflict' if dismiss else 'resolve_conflict', subject_type='conflict',
              subject_id=conflict_id, rationale=rationale)
