"""Who may read an uploaded document, kept in step with workspace membership (M21, ADR-099).

An owner records the audience of a non-connector source (an upload, a forwarded email): everyone in the workspace,
reviewers and owners, or owners only. Answers quote a rule only to people who may read every passage it cites, so
this decision is what lets processors get answers from an SOP. It is audited and can be narrowed at any time.

The worker (`refresh`) turns the audience into per-person, per-revision grants that expire after two days and are
renewed while the person still belongs: new joiners gain access within minutes, people who leave or change role
lose it at the next pass (and immediately in answers, which also check active membership). Connector sources are
excluded: their audience is the provider's own access (channel members, consenting people).
"""

from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.audit import record

AUDIENCES = {'workspace': ('owner', 'reviewer', 'employee'), 'reviewers': ('owner', 'reviewer'), 'owners': ('owner',)}
GRANT_DAYS = 2
RENEW_WITHIN_HOURS = 24


class AudienceRejected(ValueError):
    pass


def set_audience(connection, *, organization_id, workspace_id, identity, source_id, audience, reason):
    """Owner. Takes effect at the worker's next pass (within minutes)."""
    if audience not in AUDIENCES:
        raise AudienceRejected('Unknown audience')
    if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 500:
        raise AudienceRejected('Say why these people may read it')
    if not isinstance(source_id, str) or source_id.startswith('connector:'):
        raise AudienceRejected('Connected sources follow their own access; change it in the channel or mailbox')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, scope, identity, ('owner',))
        cur.execute('SELECT 1 FROM workspace_sources WHERE organization_id=%s AND workspace_id=%s AND source_id=%s', (*scope, source_id))
        if cur.fetchone() is None:
            raise AudienceRejected('Source unavailable')
        cur.execute('SELECT audience FROM source_audiences WHERE organization_id=%s AND workspace_id=%s AND source_id=%s FOR UPDATE',
                    (*scope, source_id))
        previous = cur.fetchone()
        cur.execute("""INSERT INTO source_audiences (organization_id,workspace_id,source_id,audience,set_by,reason)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,source_id) DO UPDATE
            SET audience=EXCLUDED.audience,set_by=EXCLUDED.set_by,set_at=clock_timestamp(),reason=EXCLUDED.reason""",
                    (*scope, source_id, audience, owner, reason.strip()))
        record(cur, scope, actor=owner, action='set_source_audience', subject_type='source', subject_id=source_id,
               audience=audience, previous=previous[0] if previous else None, reason=reason.strip())
    return dict(source_id=source_id, audience=audience)


def audiences(connection, *, organization_id, workspace_id):
    """Audience by source for the workspace (callers check the owner)."""
    rows = connection.execute('SELECT source_id,audience,set_by,set_at FROM source_audiences WHERE organization_id=%s AND workspace_id=%s',
                              (organization_id, workspace_id)).fetchall()
    return {s: dict(audience=a, set_by=b, set_at=t) for s, a, b, t in rows}


def refresh(connection, organization_id, *, limit=2000):
    """Worker: bring grants for audience-managed sources in line with current membership. Returns grants changed."""
    changed = 0
    with connection.transaction(), connection.cursor() as cur:
        # Uploads nobody has decided on yet stay with the owners, renewed instead of lapsing after 24 hours
        # (nothing is taken away from them: a reviewer's 24-hour release access runs its course).
        cur.execute("""SELECT w.workspace_id,w.source_id,'owners',false FROM workspace_sources w
            WHERE w.organization_id=%s AND w.source_id LIKE 'manual:%%' AND NOT EXISTS (SELECT 1 FROM source_audiences a
                WHERE (a.organization_id,a.workspace_id,a.source_id)=(w.organization_id,w.workspace_id,w.source_id))
            UNION ALL
            SELECT a.workspace_id,a.source_id,a.audience,true FROM source_audiences a WHERE a.organization_id=%s
            ORDER BY 1,2 LIMIT %s""", (organization_id, organization_id, limit))
        for workspace_id, source_id, audience, decided in cur.fetchall():
            roles = list(AUDIENCES[audience])
            # Give or renew: every active member in the audience, for every revision of the source.
            cur.execute("""INSERT INTO revision_access_grants (organization_id,source_id,revision_id,principal_id,expires_at)
                SELECT r.organization_id,r.source_id,r.id,m.principal_id,clock_timestamp()+make_interval(days=>%s)
                FROM source_revisions r
                JOIN workspace_memberships m ON m.organization_id=r.organization_id AND m.workspace_id=%s AND m.active AND m.role=ANY(%s)
                JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id) AND p.active
                WHERE r.organization_id=%s AND r.source_id=%s
                ON CONFLICT (organization_id,source_id,revision_id,principal_id) DO UPDATE
                SET expires_at=EXCLUDED.expires_at,revoked_at=NULL
                WHERE revision_access_grants.revoked_at IS NOT NULL
                   OR revision_access_grants.expires_at<clock_timestamp()+make_interval(hours=>%s)""",
                        (GRANT_DAYS, workspace_id, roles, organization_id, source_id, RENEW_WITHIN_HOURS))
            changed += cur.rowcount
            if not decided:
                continue
            # Take away: anyone holding a grant who is no longer an active member in the audience.
            cur.execute("""UPDATE revision_access_grants g SET revoked_at=clock_timestamp()
                WHERE g.organization_id=%s AND g.source_id=%s AND g.revoked_at IS NULL AND NOT EXISTS (
                    SELECT 1 FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
                    WHERE m.organization_id=g.organization_id AND m.workspace_id=%s AND m.principal_id=g.principal_id
                      AND m.active AND p.active AND m.role=ANY(%s))""", (organization_id, source_id, workspace_id, roles))
            changed += cur.rowcount
    return changed
