"""Transactional initial publication for trusted, internal callers.

No HTTP endpoint or verified identity adapter exists yet. Do not use this
function as a standalone authorization boundary for real customer data.
"""

from hashlib import sha256
import json
from uuid import uuid4

from ruleledger.domain.temporal import utc_instant
from ruleledger.persistence.authorization import evidence_accessible


class PublicationRejected(ValueError):
    """Candidate does not satisfy the initial publication contract."""


def _review_snapshot(cur, scope, candidate_id, reviewer_id):
    cur.execute("""SELECT claim_id, statement, valid_from, valid_to, submitted_by, replaces_version_id
        FROM candidates WHERE organization_id=%s AND workspace_id=%s AND id=%s FOR UPDATE""",
        (*scope, candidate_id))
    candidate = cur.fetchone()
    if candidate is None or candidate[4] == reviewer_id:
        raise PublicationRejected("Candidate or independent reviewer unavailable")
    cur.execute("""SELECT 1 FROM workspace_memberships m JOIN principals p
        ON p.organization_id=m.organization_id AND p.id=m.principal_id
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s
        AND m.active AND p.active AND m.role IN ('owner','reviewer') FOR SHARE OF m,p""", (*scope, reviewer_id))
    if cur.fetchone() is None:
        raise PublicationRejected("Reviewer unavailable")
    cur.execute("SELECT applicability FROM claims WHERE organization_id=%s AND workspace_id=%s AND id=%s FOR UPDATE",
                (*scope, candidate[0]))
    applicability = cur.fetchone()[0]
    cur.execute("""SELECT source_id,revision_id,locator FROM candidate_evidence
        WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s
        ORDER BY source_id,revision_id,locator FOR SHARE""", (*scope, candidate_id))
    evidence = cur.fetchall()
    if not evidence:
        raise PublicationRejected("Evidence required")
    if not evidence_accessible(cur, scope[0], reviewer_id, evidence):
        raise PublicationRejected("Review evidence unavailable")
    claim_id, statement, start, end, submitter, target = candidate
    kind, typed_value = _typed(cur, scope, candidate_id)
    payload = [*scope, candidate_id, reviewer_id, claim_id, statement,
               utc_instant(start).isoformat(), utc_instant(end).isoformat() if end else None,
               submitter, target, applicability, evidence, kind, typed_value]
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return candidate, evidence, digest, applicability


def _jsonb(value):
    if value is None:
        return None
    from psycopg.types.json import Jsonb
    return Jsonb(value)


def _typed(cur, scope, candidate_id):
    """Kind and typed value are part of what a reviewer approves (bound into the digest)."""
    cur.execute("SELECT kind,typed_value FROM candidates WHERE organization_id=%s AND workspace_id=%s AND id=%s",
                (*scope, candidate_id))
    return cur.fetchone()


def review_candidate(connection, *, organization_id: str, workspace_id: str,
                     candidate_id: str, reviewer_id: str):
    """Internal preview of the exact candidate, evidence and approval digest."""
    with connection.transaction(), connection.cursor() as cur:
        return _review_snapshot(cur, (organization_id, workspace_id), candidate_id, reviewer_id)


def _insert_version(cur, scope, claim_id, publication_id, statement, start, end,
                    recorded_at, evidence, predecessor=None, kind='rule', typed_value=None):
    version_id = str(uuid4())
    cur.execute("""INSERT INTO claim_versions (organization_id,workspace_id,id,claim_id,publication_id,
        statement,valid_from,valid_to,recorded_at,predecessor_version_id,kind,typed_value)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (*scope,version_id,claim_id,publication_id,statement,start,end,recorded_at,predecessor,kind,
         _jsonb(typed_value)))
    cur.executemany("""INSERT INTO version_evidence (organization_id,workspace_id,version_id,source_id,revision_id,locator)
        VALUES (%s,%s,%s,%s,%s,%s)""", [(*scope,version_id,*item) for item in evidence])


def publish_candidate(connection, *, organization_id: str, workspace_id: str,
                      candidate_id: str, reviewer_id: str, reviewed_digest: str) -> str:
    return _publish_candidate(connection,organization_id=organization_id,workspace_id=workspace_id,
                              candidate_id=candidate_id,reviewer_id=reviewer_id,reviewed_digest=reviewed_digest)


def _publish_candidate(connection, *, organization_id, workspace_id, candidate_id, reviewer_id,
                       reviewed_digest, governed=False):
    """Publish one candidate atomically, assuming a verified internal actor.

    An explicit target allows replacement within one current business interval.
    Unaffected intervals retain the original statement, approval and evidence.
    """
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        candidate, evidence, digest, _ = _review_snapshot(cur, scope, candidate_id, reviewer_id)
        cur.execute('SELECT reviewer_id,status FROM candidate_reviews WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s FOR UPDATE',(*scope,candidate_id))
        assignment = cur.fetchone()
        if assignment is not None and (not governed or assignment!=(reviewer_id,'pending')):
            raise PublicationRejected('Use assigned review workflow')
        if digest != reviewed_digest:
            raise PublicationRejected("Candidate changed; review again")
        claim_id, statement, valid_from, valid_to, _, target = candidate
        cur.execute(
            """SELECT id, approved_by, review_digest FROM publications
               WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s""",
            (*scope, candidate_id),
        )
        existing = cur.fetchone()
        if existing is not None:
            if existing[1:] != (reviewer_id, reviewed_digest):
                raise PublicationRejected("Candidate already published")
            return existing[0]
        old = None
        old_evidence = []
        if target is not None:
            cur.execute("""SELECT publication_id,statement,valid_from,valid_to,recorded_at,kind,typed_value
                FROM claim_versions WHERE organization_id=%s AND workspace_id=%s AND id=%s
                AND claim_id=%s AND retracted_at IS NULL FOR UPDATE""", (*scope,target,claim_id))
            old = cur.fetchone()
            if old is None:
                raise PublicationRejected("Replacement target is no longer current")
            _, _, old_start, old_end, _, _, _ = old
            retiring = _typed(cur, scope, candidate_id)[0] == 'retirement'
            if not retiring and (valid_from < old_start or (old_end is not None and (valid_to is None or valid_to > old_end))):
                raise PublicationRejected("Replacement must be contained in one target interval")
            cur.execute("""SELECT source_id,revision_id,locator FROM version_evidence
                WHERE organization_id=%s AND workspace_id=%s AND version_id=%s FOR SHARE""", (*scope,target))
            old_evidence = cur.fetchall()
            if not evidence_accessible(cur, scope[0], reviewer_id, old_evidence):
                raise PublicationRejected("Replacement evidence unavailable")
        kind, typed_value = _typed(cur, scope, candidate_id)
        if kind == 'retirement':
            # Ends the target from valid_from: it must start before that and not already end by then.
            if old is None or not (old[2] < valid_from and (old[3] is None or valid_from < old[3])) or valid_to is not None:
                raise PublicationRejected("Retirement date must fall inside the rule's current validity")
        publication_id = str(uuid4())
        cur.execute("SELECT clock_timestamp()")
        recorded_at = cur.fetchone()[0]
        if old is not None and recorded_at <= old[4]:
            raise PublicationRejected("Publication clock is not later than target")
        cur.execute(
            """INSERT INTO publications (organization_id,workspace_id,id,candidate_id,approved_by,recorded_at,review_digest)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (*scope, publication_id, candidate_id, reviewer_id, recorded_at, reviewed_digest),
        )
        if kind == 'retirement':
            old_publication, old_statement, old_start, old_end, _, old_kind, old_value = old
            cur.execute("""UPDATE claim_versions SET retracted_at=%s WHERE organization_id=%s
                AND workspace_id=%s AND id=%s AND retracted_at IS NULL""", (recorded_at,*scope,target))
            # The same rule, now ending: recorded by this publication so it appears as a change.
            _insert_version(cur,scope,claim_id,publication_id,old_statement,old_start,valid_from,recorded_at,old_evidence,target,old_kind,old_value)
            return publication_id
        if old is not None:
            old_publication, old_statement, old_start, old_end, _, old_kind, old_value = old
            cur.execute("""UPDATE claim_versions SET retracted_at=%s WHERE organization_id=%s
                AND workspace_id=%s AND id=%s AND retracted_at IS NULL""", (recorded_at,*scope,target))
            if old_start < valid_from:
                _insert_version(cur,scope,claim_id,old_publication,old_statement,old_start,valid_from,recorded_at,old_evidence,target,old_kind,old_value)
            if valid_to is not None and (old_end is None or valid_to < old_end):
                _insert_version(cur,scope,claim_id,old_publication,old_statement,valid_to,old_end,recorded_at,old_evidence,target,old_kind,old_value)
        _insert_version(cur,scope,claim_id,publication_id,statement,valid_from,valid_to,recorded_at,evidence,target,kind,typed_value)
        return publication_id
