"""Internal identity mapping and evidence authorization.

Issuer/subject must come from a future server-side verified identity adapter,
never directly from a request. This module does not validate bearer tokens.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IdentityReference:
    issuer: str
    subject: str

    def __post_init__(self):
        if not self.issuer.strip() or not self.subject.strip():
            raise ValueError("Identity issuer and subject are required")


def evidence_accessible(cur, organization_id, principal_id, evidence):
    """Require a current explicit grant for every referenced evidence revision.

    Locks grant rows until the surrounding publication transaction completes.
    Missing, revoked and expired grants deny access.
    """
    if not evidence:
        return False
    for source_id, revision_id in sorted({(e[0], e[1]) for e in evidence}):
        cur.execute("""SELECT 1 FROM revision_access_grants
            WHERE organization_id=%s AND source_id=%s AND revision_id=%s AND principal_id=%s
              AND revoked_at IS NULL AND expires_at > statement_timestamp() FOR SHARE""",
            (organization_id, source_id, revision_id, principal_id))
        if cur.fetchone() is None:
            return False
    return True
