"""Transactional initial publication for trusted, internal callers.

No HTTP endpoint or verified identity adapter exists yet. Do not use this
function as a standalone authorization boundary for real customer data.
"""

from uuid import uuid4


class PublicationRejected(ValueError):
    """Candidate does not satisfy the initial publication contract."""


def publish_candidate(connection, *, organization_id: str, workspace_id: str,
                      candidate_id: str, reviewer_id: str) -> str:
    """Publish one candidate atomically, assuming a verified internal actor.

    Current slice supports initial/disjoint business intervals only. The DB
    rejects overlaps; supersession and retroactive correction are later work.
    """
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        cur.execute(
            """SELECT claim_id, statement, valid_from, valid_to, submitted_by
               FROM candidates WHERE organization_id=%s AND workspace_id=%s AND id=%s
               FOR UPDATE""", (*scope, candidate_id),
        )
        candidate = cur.fetchone()
        if candidate is None:
            raise PublicationRejected("Candidate unavailable")
        claim_id, statement, valid_from, valid_to, submitted_by = candidate
        if reviewer_id == submitted_by:
            raise PublicationRejected("Independent review required")
        cur.execute(
            """SELECT 1 FROM workspace_memberships m JOIN principals p
               ON p.organization_id=m.organization_id AND p.id=m.principal_id
               WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s
               AND m.active AND p.active AND m.role IN ('owner','reviewer') FOR SHARE OF m,p""",
            (*scope, reviewer_id),
        )
        if cur.fetchone() is None:
            raise PublicationRejected("Reviewer unavailable")
        cur.execute(
            """SELECT id, approved_by FROM publications
               WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s""",
            (*scope, candidate_id),
        )
        existing = cur.fetchone()
        if existing is not None:
            if existing[1] != reviewer_id:
                raise PublicationRejected("Candidate already published")
            return existing[0]
        cur.execute(
            """SELECT source_id, revision_id, locator FROM candidate_evidence
               WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s FOR SHARE""",
            (*scope, candidate_id),
        )
        evidence = cur.fetchall()
        if not evidence:
            raise PublicationRejected("Evidence required")
        publication_id, version_id = str(uuid4()), str(uuid4())
        cur.execute("SELECT clock_timestamp()")
        recorded_at = cur.fetchone()[0]
        cur.execute(
            """INSERT INTO publications (organization_id,workspace_id,id,candidate_id,approved_by,recorded_at)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (*scope, publication_id, candidate_id, reviewer_id, recorded_at),
        )
        cur.execute(
            """INSERT INTO claim_versions (organization_id,workspace_id,id,claim_id,publication_id,
               statement,valid_from,valid_to,recorded_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (*scope, version_id, claim_id, publication_id, statement, valid_from, valid_to, recorded_at),
        )
        cur.executemany(
            """INSERT INTO version_evidence (organization_id,workspace_id,version_id,source_id,revision_id,locator)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            [(*scope, version_id, *item) for item in evidence],
        )
        return publication_id
