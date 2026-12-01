"""Parse-time document metadata and owner-reviewed supersession between sources.

`record_revision_metadata` runs inside the parser job's transaction: it stores the inferred
metadata of the new revision and proposes supersession against other sources assigned to
the same workspace (latest parsed revision of each, bounded). Proposals change nothing.
An owner who can read both revisions accepts or rejects; acceptance marks the older
source `superseded` in `source_authority` (so authority resolution stops letting it win)
and gives the newer source the older one's rank if it had none.
"""

from uuid import uuid4

from ruleledger.domain.versions import DocumentIdentity, match
from ruleledger.ingestion.metadata import infer
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.audit import record as audit

MAX_COMPARED = 500


class VersionUnavailable(ValueError):
    pass


def _identity(source_id, revision_id, fields):
    return DocumentIdentity(source_id, revision_id, **{k: fields.get(k) for k in
                            ('title', 'version', 'ref', 'doc_type', 'effective', 'doc_date')})


def record_revision_metadata(cur, *, organization_id, source_id, revision_id, media_type, blocks):
    cur.execute('SELECT origin_uri FROM source_resources WHERE organization_id=%s AND id=%s', (organization_id, source_id))
    origin_uri = cur.fetchone()[0]
    fields = infer(tuple(blocks), media_type=media_type, origin_uri=origin_uri)
    cur.executemany("""INSERT INTO revision_metadata (organization_id,source_id,revision_id,field,value,locator,confidence)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        [(organization_id, source_id, revision_id, name, f.value, f.locator, f.confidence) for name, f in fields.items()])
    mine = _identity(source_id, revision_id, {k: f.value for k, f in fields.items()})
    cur.execute('SELECT workspace_id FROM workspace_sources WHERE organization_id=%s AND source_id=%s ORDER BY workspace_id',
                (organization_id, source_id))
    proposed = 0
    for (workspace_id,) in cur.fetchall():
        # Latest parsed revision of every other source in the workspace, with its metadata.
        cur.execute("""SELECT DISTINCT ON (r.source_id) r.source_id,r.id FROM source_revisions r
            JOIN workspace_sources w ON (w.organization_id,w.source_id)=(r.organization_id,r.source_id)
            JOIN ingestion_jobs j ON (j.organization_id,j.source_id,j.revision_id)=(r.organization_id,r.source_id,r.id)
            WHERE r.organization_id=%s AND w.workspace_id=%s AND r.source_id<>%s AND j.status='parsed'
            ORDER BY r.source_id,r.received_at DESC,r.id LIMIT %s""",
            (organization_id, workspace_id, source_id, MAX_COMPARED))
        for other_source, other_revision in cur.fetchall():
            cur.execute('SELECT field,value FROM revision_metadata WHERE organization_id=%s AND source_id=%s AND revision_id=%s',
                        (organization_id, other_source, other_revision))
            found = match(mine, _identity(other_source, other_revision, dict(cur.fetchall())))
            if found is None:
                continue
            cur.execute("""INSERT INTO source_version_proposals (organization_id,workspace_id,id,newer_source_id,newer_revision_id,
                older_source_id,older_revision_id,basis,reason,effective_from) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT DO NOTHING""",
                (organization_id, workspace_id, str(uuid4()), found.newer.source_id, found.newer.revision_id,
                 found.older.source_id, found.older.revision_id, found.basis, found.reason, found.effective_from))
            proposed += cur.rowcount
    return proposed


def _actor(cur, scope, identity, roles):
    from ruleledger.persistence.human_review import _actor as actor
    return actor(cur, scope, identity, roles)


def _readable(cur, organization_id, actor, *revisions):
    return evidence_accessible(cur, organization_id, actor, [(s, r, '') for s, r in revisions])


def list_version_proposals(connection, *, organization_id, workspace_id, identity, status='pending', limit=100):
    if status not in ('pending', 'accepted', 'rejected') or type(limit) is not int or not 0 < limit <= 100:
        raise VersionUnavailable('Invalid proposal query')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner', 'reviewer'))
        cur.execute("""SELECT id,newer_source_id,newer_revision_id,older_source_id,older_revision_id,basis,reason,
                effective_from,proposed_at,decided_by,rationale
            FROM source_version_proposals WHERE organization_id=%s AND workspace_id=%s AND status=%s
            ORDER BY proposed_at,id LIMIT 500""", (*scope, status))
        out = []
        for row in cur.fetchall():
            if len(out) >= limit:
                break
            if _readable(cur, organization_id, actor, row[1:3], row[3:5]):
                out.append(dict(zip(('id', 'newer_source_id', 'newer_revision_id', 'older_source_id', 'older_revision_id',
                                     'basis', 'reason', 'effective_from', 'proposed_at', 'decided_by', 'rationale'), row)))
        return out


def revision_metadata(connection, *, organization_id, workspace_id, identity, source_id, revision_id):
    """Inferred fields with their evidence locators, for an owner or reviewer who can read the revision."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner', 'reviewer'))
        cur.execute('SELECT 1 FROM workspace_sources WHERE organization_id=%s AND workspace_id=%s AND source_id=%s', (*scope, source_id))
        if cur.fetchone() is None or not _readable(cur, organization_id, actor, (source_id, revision_id)):
            raise VersionUnavailable('Revision unavailable')
        cur.execute("""SELECT field,value,locator,confidence FROM revision_metadata WHERE organization_id=%s AND source_id=%s
            AND revision_id=%s ORDER BY field""", (organization_id, source_id, revision_id))
        return {f: dict(value=v, locator=loc, confidence=float(c)) for f, v, loc, c in cur.fetchall()}


def decide_version_proposal(connection, *, organization_id, workspace_id, identity, proposal_id, accept, rationale):
    if type(accept) is not bool or not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise VersionUnavailable('Explicit decision and rationale required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT newer_source_id,newer_revision_id,older_source_id,older_revision_id,reason FROM source_version_proposals
            WHERE organization_id=%s AND workspace_id=%s AND id=%s AND status='pending' FOR UPDATE""", (*scope, proposal_id))
        row = cur.fetchone()
        if row is None or not _readable(cur, organization_id, actor, row[0:2], row[2:4]):
            raise VersionUnavailable('Proposal unavailable')
        newer, older = row[0], row[2]
        if accept:
            cur.execute('SELECT source_id,rank FROM source_authority WHERE organization_id=%s AND workspace_id=%s AND source_id=ANY(%s) FOR UPDATE',
                        (*scope, [newer, older]))
            ranks = dict(cur.fetchall())
            note = f'Owner accepted supersession: {rationale.strip()}'[:2000]
            cur.execute("""INSERT INTO source_authority (organization_id,workspace_id,source_id,rank,rationale,approved_by,status)
                VALUES (%s,%s,%s,%s,%s,%s,'superseded') ON CONFLICT (organization_id,workspace_id,source_id)
                DO UPDATE SET status='superseded',rationale=EXCLUDED.rationale,approved_by=EXCLUDED.approved_by,approved_at=now()""",
                (*scope, older, ranks.get(older, 100), note, actor))
            if newer not in ranks:  # the new version inherits the predecessor's place in the hierarchy
                cur.execute("""INSERT INTO source_authority (organization_id,workspace_id,source_id,rank,rationale,approved_by,status)
                    VALUES (%s,%s,%s,%s,%s,%s,'current')""", (*scope, newer, ranks.get(older, 100), note, actor))
        cur.execute("""UPDATE source_version_proposals SET status=%s,decided_by=%s,decided_at=clock_timestamp(),rationale=%s
            WHERE organization_id=%s AND workspace_id=%s AND id=%s""",
            ('accepted' if accept else 'rejected', actor, rationale, *scope, proposal_id))
        audit(cur, scope, actor=actor, action='accept_supersession' if accept else 'reject_supersession', subject_type='version_proposal',
              subject_id=proposal_id, newer_source=newer, older_source=older, rationale=rationale)
