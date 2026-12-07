"""Background scan of published knowledge for outdated and disagreeing rules.

Ported in spirit from the legacy MVP's conflict scan (`app/graph/conflicts.py`), adapted to
Ruleledger, where one catalog claim per (topic, label, scope) already prevents two current
versions of one rule. What remains to find:

1. `outdated_source`: a version in force now (or later) whose every evidence source has been
   marked superseded by an owner (for example after a v4.0 supersession was accepted) - an
   old rule still answering questions until someone re-confirms or retires it.
2. `value_disagreement`: two current versions of *different* claims that are nearest
   neighbours by embedding (same embedding model, cosine distance within a threshold), apply
   to the same scope, overlap in valid time, and whose typed values deterministically differ.
   Only each version's few nearest neighbours are compared, never the whole knowledge base;
   wording-only differences are not reported (no model judgement here).

The scan runs as a trusted service and is idempotent: findings seen again refresh
`last_seen`; open findings not seen again are `cleared`. Listing and decisions are
access-checked: an owner sees a finding only if they can read the evidence on both sides.
"""

from datetime import datetime
import json
from uuid import uuid4

from ruleledger.domain.temporal import utc_instant
from ruleledger.domain.values import compare_values
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.audit import record as audit

NEIGHBOURS = 4
MAX_DISTANCE = 0.15  # cosine distance; near-paraphrases of one rule
MAX_VERSIONS = 5000


class FindingUnavailable(ValueError):
    pass


def _scope_key(applicability) -> str:
    return json.dumps(dict(sorted((applicability or {}).items())), sort_keys=True, separators=(',', ':'))


def _current_versions(cur, scope, now):
    cur.execute("""SELECT v.id,v.claim_id,v.statement,v.valid_from,v.valid_to,v.typed_value,v.kind,c.applicability
        FROM claim_versions v JOIN claims c ON (c.organization_id,c.workspace_id,c.id)=(v.organization_id,v.workspace_id,v.claim_id)
        WHERE v.organization_id=%s AND v.workspace_id=%s AND v.retracted_at IS NULL AND (v.valid_to IS NULL OR v.valid_to>%s)
        ORDER BY v.id LIMIT %s""", (*scope, now, MAX_VERSIONS + 1))
    rows = cur.fetchall()
    if len(rows) > MAX_VERSIONS:
        raise FindingUnavailable('Workspace exceeds the scan bound; scan by topic')
    return rows


def _outdated(cur, scope, versions):
    found = []
    cur.execute("""SELECT v.id FROM claim_versions v JOIN publications p ON (p.organization_id,p.workspace_id,p.id)=(v.organization_id,v.workspace_id,v.publication_id)
        JOIN candidates k ON (k.organization_id,k.workspace_id,k.id)=(p.organization_id,p.workspace_id,p.candidate_id)
        WHERE v.organization_id=%s AND v.workspace_id=%s AND v.retracted_at IS NULL AND k.kind='retirement'""", scope)
    retiring = {row[0] for row in cur.fetchall()}  # an ending is already decided and published
    for version_id, *_ in versions:
        if version_id in retiring:
            continue
        cur.execute("""SELECT e.source_id,a.status,r.origin_uri FROM version_evidence e
            LEFT JOIN source_authority a ON (a.organization_id,a.workspace_id,a.source_id)=(e.organization_id,e.workspace_id,e.source_id)
            JOIN source_resources r ON (r.organization_id,r.id)=(e.organization_id,e.source_id)
            WHERE e.organization_id=%s AND e.workspace_id=%s AND e.version_id=%s ORDER BY e.source_id""", (*scope, version_id))
        sources = cur.fetchall()
        if sources and all(status == 'superseded' for _, status, _ in sources):
            names = ', '.join(sorted({uri for _, _, uri in sources}))[:500]
            found.append(('outdated_source', version_id, '',
                          f'Still in force, but every source for it is superseded ({names}). '
                          'Confirm it from the current source or retire it.'))
    return found


def _disagreements(cur, scope, versions):
    by_id = {v[0]: v for v in versions}
    found, seen = [], set()
    for version_id, claim_id, statement, start, end, value, kind, applicability in versions:
        if not value or kind == 'practice':
            continue
        cur.execute("""SELECT n.version_id FROM claim_embeddings mine JOIN claim_embeddings n
                ON (n.organization_id,n.workspace_id,n.model_id)=(mine.organization_id,mine.workspace_id,mine.model_id)
                AND n.version_id<>mine.version_id
            WHERE mine.organization_id=%s AND mine.workspace_id=%s AND mine.version_id=%s
              AND (n.embedding <=> mine.embedding) <= %s
            ORDER BY n.embedding <=> mine.embedding, n.version_id LIMIT %s""", (*scope, version_id, MAX_DISTANCE, NEIGHBOURS))
        for (other_id,) in cur.fetchall():
            other = by_id.get(other_id)
            pair = tuple(sorted((version_id, other_id)))
            if other is None or pair in seen or other[1] == claim_id or other[6] == 'practice':
                continue
            seen.add(pair)
            o_start, o_end = other[3], other[4]
            overlaps = (end is None or o_start < end) and (o_end is None or start < o_end)
            if overlaps and _scope_key(applicability) == _scope_key(other[7]) and compare_values(value, other[5]) == 'different':
                found.append(('value_disagreement', pair[0], pair[1],
                              f'Two current rules read as the same rule but set different values: '
                              f'"{by_id[pair[0]][2][:160]}" vs "{by_id[pair[1]][2][:160]}".'))
    return found


def scan_workspace(connection, *, organization_id, workspace_id, now: datetime | None = None):
    """Trusted service scan; returns counts of open, new and cleared findings."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        cur.execute('SELECT clock_timestamp()')
        scanned_at = cur.fetchone()[0]
        now = utc_instant(now) if now is not None else scanned_at
        versions = _current_versions(cur, scope, now)
        found = _outdated(cur, scope, versions) + _disagreements(cur, scope, versions)
        new = 0
        for kind, version_id, other_id, reason in found:
            cur.execute("""INSERT INTO knowledge_findings (organization_id,workspace_id,id,kind,version_id,other_version_id,reason,
                    first_seen,last_seen) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (organization_id,workspace_id,kind,version_id,other_version_id) DO UPDATE
                SET last_seen=EXCLUDED.last_seen,reason=EXCLUDED.reason,
                    status=CASE WHEN knowledge_findings.status='cleared' THEN 'open' ELSE knowledge_findings.status END
                RETURNING (xmax = 0)""", (*scope, str(uuid4()), kind, version_id, other_id, reason, scanned_at, scanned_at))
            new += cur.fetchone()[0]
        cur.execute("""UPDATE knowledge_findings SET status='cleared' WHERE organization_id=%s AND workspace_id=%s
            AND status='open' AND last_seen<%s""", (*scope, scanned_at))
        cleared = cur.rowcount
        return dict(findings=len(found), new=new, cleared=cleared)


def scan_organization(connection, *, organization_id):
    """Scan every workspace of one organization, each in its own transaction."""
    workspaces = [row[0] for row in connection.execute(
        'SELECT DISTINCT workspace_id FROM workspace_sources WHERE organization_id=%s ORDER BY 1', (organization_id,)).fetchall()]
    return {ws: scan_workspace(connection, organization_id=organization_id, workspace_id=ws) for ws in workspaces}


def _actor(cur, scope, identity, roles):
    from ruleledger.persistence.human_review import _actor as actor
    return actor(cur, scope, identity, roles)


def _evidence(cur, scope, *version_ids):
    items = []
    for version_id in version_ids:
        if version_id:
            cur.execute('SELECT source_id,revision_id,locator FROM version_evidence WHERE organization_id=%s AND workspace_id=%s AND version_id=%s',
                        (*scope, version_id))
            items += cur.fetchall()
    return items


def list_findings(connection, *, organization_id, workspace_id, identity, status='open', limit=100):
    if status not in ('open', 'cleared', 'resolved', 'dismissed') or type(limit) is not int or not 0 < limit <= 100:
        raise FindingUnavailable('Invalid finding query')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner', 'reviewer'))
        cur.execute("""SELECT f.id,f.kind,f.version_id,f.other_version_id,f.reason,f.first_seen,f.last_seen,v.claim_id,v.statement,f.rationale,
                v.valid_from,v.valid_to,v.retracted_at IS NULL,o.statement,o.valid_from,o.valid_to,o.retracted_at IS NULL,
                (SELECT c.label FROM claim_catalog c WHERE (c.organization_id,c.workspace_id,c.claim_id)=(v.organization_id,v.workspace_id,v.claim_id))
            FROM knowledge_findings f JOIN claim_versions v ON (v.organization_id,v.workspace_id,v.id)=(f.organization_id,f.workspace_id,f.version_id)
            LEFT JOIN claim_versions o ON (o.organization_id,o.workspace_id,o.id)=(f.organization_id,f.workspace_id,f.other_version_id)
            WHERE f.organization_id=%s AND f.workspace_id=%s AND f.status=%s ORDER BY f.first_seen,f.id LIMIT 500""", (*scope, status))
        out = []
        for row in cur.fetchall():
            if len(out) >= limit:
                break
            if evidence_accessible(cur, organization_id, actor, _evidence(cur, scope, row[2], row[3])):
                item = dict(zip(('id', 'kind', 'version_id', 'other_version_id', 'reason', 'first_seen', 'last_seen',
                                 'claim_id', 'statement', 'rationale', 'valid_from', 'valid_to', 'current', 'other_statement',
                                 'other_valid_from', 'other_valid_to', 'other_current', 'label'), row))
                if not item['other_version_id']:
                    item.update(other_version_id=None, other_statement=None, other_valid_from=None, other_valid_to=None, other_current=None)
                out.append(item)
        return out


def propose_retirement(connection, *, organization_id, workspace_id, identity, finding_id, version_id, retire_at, rationale):
    """Owner: a retirement candidate for one rule, from a finding or (finding_id None) directly; review follows as usual.

    The candidate ends that version from `retire_at` (it keeps answering for earlier dates). Its evidence is the
    version's own evidence, so the reviewer sees exactly what is being ended. The finding is resolved with a
    rationale naming the candidate.
    """
    if not isinstance(rationale, str) or not 3 <= len(rationale.strip()) <= 2000:
        raise FindingUnavailable('Say why the rule should end')
    retire_at = utc_instant(retire_at)
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner',))
        if finding_id is None:
            row = (version_id, None)
            if not evidence_accessible(cur, organization_id, actor, _evidence(cur, scope, version_id)):
                raise FindingUnavailable('Rule unavailable')
        else:
            cur.execute("""SELECT version_id,other_version_id FROM knowledge_findings WHERE organization_id=%s AND workspace_id=%s
                AND id=%s AND status IN ('open','cleared') FOR UPDATE""", (*scope, finding_id))
            row = cur.fetchone()
            if row is None or version_id not in (row[0], row[1] or None) or not evidence_accessible(cur, organization_id, actor, _evidence(cur, scope, *row)):
                raise FindingUnavailable('Finding unavailable')
        if cur.execute("""SELECT 1 FROM candidates k JOIN candidate_reviews r
                ON (r.organization_id,r.workspace_id,r.candidate_id)=(k.organization_id,k.workspace_id,k.id)
                WHERE k.organization_id=%s AND k.workspace_id=%s AND k.replaces_version_id=%s AND k.kind='retirement' AND r.status='pending'""",
                       (*scope, version_id)).fetchone():
            raise FindingUnavailable('A retirement of this rule is already waiting for review')
        cur.execute("""SELECT claim_id,statement,valid_from,valid_to FROM claim_versions WHERE organization_id=%s AND workspace_id=%s
            AND id=%s AND retracted_at IS NULL FOR SHARE""", (*scope, version_id))
        version = cur.fetchone()
        if version is None:
            raise FindingUnavailable('That rule has changed since this was found; look again')
        claim_id, statement, start, end = version
        if not (start < retire_at and (end is None or retire_at < end)):
            raise FindingUnavailable('The end date must fall while the rule is in force')
        candidate_id = str(uuid4())
        cur.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,valid_to,submitted_by,submitted_at,
            replaces_version_id,kind) VALUES (%s,%s,%s,%s,%s,%s,NULL,%s,clock_timestamp(),%s,'retirement')""",
            (*scope, candidate_id, claim_id, statement, retire_at, actor, version_id))
        cur.execute("""INSERT INTO candidate_evidence SELECT organization_id,workspace_id,%s,source_id,revision_id,locator
            FROM version_evidence WHERE organization_id=%s AND workspace_id=%s AND version_id=%s""", (candidate_id, *scope, version_id))
        if finding_id is not None:
            note = f'Retirement proposed (candidate {candidate_id}): {rationale.strip()}'[:2000]
            cur.execute("""UPDATE knowledge_findings SET status='resolved',decided_by=%s,decided_at=clock_timestamp(),rationale=%s
                WHERE organization_id=%s AND workspace_id=%s AND id=%s""", (actor, note, *scope, finding_id))
        audit(cur, scope, actor=actor, action='propose_retirement', subject_type='finding' if finding_id else 'version',
              subject_id=finding_id or version_id, candidate_id=candidate_id, version_id=version_id, retire_at=retire_at.isoformat(),
              rationale=rationale.strip())
        return dict(candidate_id=candidate_id)


def decide_finding(connection, *, organization_id, workspace_id, identity, finding_id, dismiss, rationale):
    """Owner records how a finding was handled. Changing knowledge still goes through candidate review."""
    if type(dismiss) is not bool or not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise FindingUnavailable('Explicit decision and rationale required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        actor = _actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT version_id,other_version_id FROM knowledge_findings WHERE organization_id=%s AND workspace_id=%s
            AND id=%s AND status IN ('open','cleared') FOR UPDATE""", (*scope, finding_id))
        row = cur.fetchone()
        if row is None or not evidence_accessible(cur, organization_id, actor, _evidence(cur, scope, *row)):
            raise FindingUnavailable('Finding unavailable')
        cur.execute("""UPDATE knowledge_findings SET status=%s,decided_by=%s,decided_at=clock_timestamp(),rationale=%s
            WHERE organization_id=%s AND workspace_id=%s AND id=%s""",
            ('dismissed' if dismiss else 'resolved', actor, rationale, *scope, finding_id))
        audit(cur, scope, actor=actor, action='dismiss_finding' if dismiss else 'resolve_finding', subject_type='finding',
              subject_id=finding_id, rationale=rationale)
