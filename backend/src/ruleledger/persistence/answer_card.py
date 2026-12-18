"""Citation details and older versions for an answer card, access-checked for the asker.

For each cited version: evidence with § labels (ADR-057) and document titles (ADR-058),
scope and validity. Older versions are earlier versions of the same claim that had stopped
applying by `as_of` (valid_to <= as_of), as known at `known_at`, newest first, at most three,
and only when the asker can read their evidence. They are shown labelled, never as current.
"""

from ruleledger.ingestion.structure import citation_label
from ruleledger.persistence.authorization import evidence_accessible

MAX_OLDER = 3


def _evidence(cur, scope, version_id):
    # The uploader's own title beats the inferred one (ADR-109); the worker may read only that column of an upload.
    # An attachment from a connected mailbox falls back to its file name (M54).
    cur.execute("""SELECT e.source_id,e.revision_id,e.locator,b.section_path,COALESCE(u.title,m.value,x.name) FROM version_evidence e
        LEFT JOIN revision_metadata m ON (m.organization_id,m.source_id,m.revision_id,m.field)=(e.organization_id,e.source_id,e.revision_id,'title')
        LEFT JOIN quarantined_uploads u ON u.organization_id=e.organization_id AND u.workspace_id=e.workspace_id AND e.source_id='manual:'||u.id
        LEFT JOIN connector_attachments x ON (x.organization_id,x.source_id)=(e.organization_id,e.source_id)
        LEFT JOIN canonical_blocks b ON (b.organization_id,b.source_id,b.revision_id,b.locator)=(e.organization_id,e.source_id,e.revision_id,e.locator)
        WHERE e.organization_id=%s AND e.workspace_id=%s AND e.version_id=%s ORDER BY e.source_id,e.locator""", (*scope, version_id))
    return [dict(source_id=s, revision_id=r, locator=loc, title=t, citation=citation_label(tuple(sec or ())))
            for s, r, loc, sec, t in cur.fetchall()]


def enrich(connection, *, organization_id, workspace_id, principal_id, version_ids, as_of, known_at):
    """version_id -> details; versions the principal cannot read are omitted entirely."""
    scope = (organization_id, workspace_id)
    out = {}
    with connection.transaction(), connection.cursor() as cur:
        for version_id in dict.fromkeys(version_ids):
            cur.execute("""SELECT v.claim_id,v.valid_from,v.valid_to,c.applicability FROM claim_versions v
                JOIN claims c ON (c.organization_id,c.workspace_id,c.id)=(v.organization_id,v.workspace_id,v.claim_id)
                WHERE v.organization_id=%s AND v.workspace_id=%s AND v.id=%s""", (*scope, version_id))
            row = cur.fetchone()
            if row is None:
                continue
            evidence = _evidence(cur, scope, version_id)
            if not evidence_accessible(cur, organization_id, principal_id, [(e['source_id'], e['revision_id'], '') for e in evidence]):
                continue
            claim_id, valid_from, valid_to, applicability = row
            cur.execute("""SELECT id,statement,valid_from,valid_to FROM claim_versions
                WHERE organization_id=%s AND workspace_id=%s AND claim_id=%s AND id<>%s
                  AND valid_to IS NOT NULL AND valid_to<=%s
                  AND tstzrange(recorded_at,retracted_at,'[)') @> %s::timestamptz
                ORDER BY valid_to DESC,id LIMIT %s""", (*scope, claim_id, version_id, as_of, known_at, MAX_OLDER * 3))
            older = []
            for old_id, statement, old_from, old_to in cur.fetchall():
                old_evidence = _evidence(cur, scope, old_id)
                if len(older) < MAX_OLDER and evidence_accessible(
                        cur, organization_id, principal_id, [(e['source_id'], e['revision_id'], '') for e in old_evidence]):
                    older.append(dict(version_id=old_id, statement=statement, valid_from=old_from, valid_to=old_to,
                                      evidence=old_evidence))
            out[version_id] = dict(evidence=evidence, scope=dict(applicability or {}), valid_from=valid_from,
                                   valid_to=valid_to, older=older)
    return out
