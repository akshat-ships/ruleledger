"""Owner-managed entities and aliases, and canonical name resolution.

Owners create entities, add or remove aliases, and merge duplicates (the merged entity's
aliases move to the kept entity; nothing is deleted). Similar existing names are returned
as suggestions when an entity or alias is added, never merged automatically.

`resolve_client` is the canonical-name step used by catalog scopes and rule lookup: an
alias resolves to its (unmerged) entity's canonical name. When a workspace has client
entities, an unrecognised client name raises instead of silently matching nothing.
"""

from uuid import uuid4

from ruleledger.domain.entities import KINDS, SUGGEST, normalize_name, similarity
from ruleledger.persistence.audit import record as audit


class EntityUnavailable(ValueError):
    pass


class UnknownClient(ValueError):
    pass


def _owner(cur, scope, identity):
    from ruleledger.persistence.human_review import _actor
    return _actor(cur, scope, identity, ('owner',))


def _normalized(name):
    try:
        return normalize_name(name)
    except ValueError as exc:
        raise EntityUnavailable('Invalid name') from exc


def _similar(cur, scope, kind, name, exclude=None):
    cur.execute("""SELECT DISTINCT e.id,e.canonical_name,a.alias FROM entity_aliases a JOIN entities e
            ON (e.organization_id,e.workspace_id,e.id)=(a.organization_id,a.workspace_id,a.entity_id)
        WHERE a.organization_id=%s AND a.workspace_id=%s AND a.kind=%s AND a.removed_at IS NULL AND e.merged_into IS NULL""",
        (*scope, kind))
    best = {}
    for entity_id, canonical, alias in cur.fetchall():
        score = similarity(name, alias)
        if entity_id != exclude and score >= SUGGEST and score > best.get(entity_id, (0, ''))[0]:
            best[entity_id] = (score, canonical)
    return [dict(entity_id=e, canonical_name=c, similarity=round(s, 3)) for e, (s, c) in sorted(best.items(), key=lambda x: -x[1][0])][:5]


def _add_alias(cur, scope, entity_id, kind, alias, actor):
    normalized = _normalized(alias)
    cur.execute("""SELECT entity_id FROM entity_aliases WHERE organization_id=%s AND workspace_id=%s AND kind=%s AND normalized=%s
        AND removed_at IS NULL""", (*scope, kind, normalized))
    row = cur.fetchone()
    if row is not None:
        if row[0] == entity_id:
            return
        raise EntityUnavailable('This name already belongs to another entity')
    cur.execute("""INSERT INTO entity_aliases (organization_id,workspace_id,entity_id,kind,alias,normalized,added_by) VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (organization_id,workspace_id,entity_id,normalized) DO UPDATE SET alias=EXCLUDED.alias,added_by=EXCLUDED.added_by,
        added_at=clock_timestamp(),removed_by=NULL,removed_at=NULL""", (*scope, entity_id, kind, alias.strip(), normalized, actor))


def create_entity(connection, *, organization_id, workspace_id, identity, kind, canonical_name, aliases=()):
    """Returns (entity_id, similar existing entities to review)."""
    if kind not in KINDS or not isinstance(canonical_name, str) or len(aliases) > 50:
        raise EntityUnavailable('Invalid entity')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        similar = _similar(cur, scope, kind, canonical_name)
        entity_id = str(uuid4())
        cur.execute('INSERT INTO entities (organization_id,workspace_id,id,kind,canonical_name,created_by) VALUES (%s,%s,%s,%s,%s,%s)',
                    (*scope, entity_id, kind, canonical_name.strip(), owner))
        for name in (canonical_name, *aliases):
            _add_alias(cur, scope, entity_id, kind, name, owner)
        audit(cur, scope, actor=owner, action='create_entity', subject_type='entity', subject_id=entity_id, kind=kind,
              name=canonical_name.strip(), aliases=list(aliases))
        return entity_id, similar


def _entity(cur, scope, entity_id):
    cur.execute('SELECT kind,merged_into FROM entities WHERE organization_id=%s AND workspace_id=%s AND id=%s FOR UPDATE', (*scope, entity_id))
    row = cur.fetchone()
    if row is None or row[1] is not None:
        raise EntityUnavailable('Entity unavailable')
    return row[0]


def add_alias(connection, *, organization_id, workspace_id, identity, entity_id, alias):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        kind = _entity(cur, scope, entity_id)
        similar = _similar(cur, scope, kind, alias, exclude=entity_id)
        _add_alias(cur, scope, entity_id, kind, alias, owner)
        audit(cur, scope, actor=owner, action='add_alias', subject_type='entity', subject_id=entity_id, alias=alias)
        return similar


def remove_alias(connection, *, organization_id, workspace_id, identity, entity_id, alias):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        _entity(cur, scope, entity_id)
        cur.execute("""UPDATE entity_aliases SET removed_by=%s,removed_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s
            AND entity_id=%s AND normalized=%s AND removed_at IS NULL""", (owner, *scope, entity_id, _normalized(alias)))
        if cur.rowcount != 1:
            raise EntityUnavailable('Alias unavailable')
        cur.execute("""SELECT count(*) FROM entity_aliases WHERE organization_id=%s AND workspace_id=%s AND entity_id=%s AND removed_at IS NULL""",
                    (*scope, entity_id))
        if cur.fetchone()[0] == 0:
            raise EntityUnavailable('An entity keeps at least one name')
        audit(cur, scope, actor=owner, action='remove_alias', subject_type='entity', subject_id=entity_id, alias=alias)


def merge_entities(connection, *, organization_id, workspace_id, identity, keep_id, merge_id, rationale):
    """Owner merges a duplicate into the kept entity; aliases move, history stays."""
    if keep_id == merge_id or not isinstance(rationale, str) or not rationale.strip():
        raise EntityUnavailable('Two entities and a rationale required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        kind_keep, kind_merge = _entity(cur, scope, keep_id), _entity(cur, scope, merge_id)
        if kind_keep != kind_merge:
            raise EntityUnavailable('Only entities of the same kind merge')
        cur.execute("""SELECT alias,normalized FROM entity_aliases WHERE organization_id=%s AND workspace_id=%s AND entity_id=%s
            AND removed_at IS NULL""", (*scope, merge_id))
        moving = cur.fetchall()
        cur.execute("""UPDATE entity_aliases SET removed_by=%s,removed_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s
            AND entity_id=%s AND removed_at IS NULL""", (owner, *scope, merge_id))
        for alias, _ in moving:
            _add_alias(cur, scope, keep_id, kind_keep, alias, owner)
        cur.execute("""UPDATE entities SET merged_into=%s,merged_by=%s,merged_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s
            AND id=%s""", (keep_id, owner, *scope, merge_id))
        audit(cur, scope, actor=owner, action='merge_entities', subject_type='entity', subject_id=keep_id, merged=merge_id,
              rationale=rationale, moved_aliases=[a for a, _ in moving])


def list_entities(connection, *, organization_id, workspace_id, identity, kind):
    if kind not in KINDS:
        raise EntityUnavailable('Invalid kind')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        from ruleledger.persistence.human_review import _actor
        _actor(cur, scope, identity, ('owner', 'reviewer', 'employee'))
        cur.execute("""SELECT e.id,e.canonical_name,array_agg(a.alias ORDER BY a.alias) FROM entities e JOIN entity_aliases a
                ON (a.organization_id,a.workspace_id,a.entity_id)=(e.organization_id,e.workspace_id,e.id) AND a.removed_at IS NULL
            WHERE e.organization_id=%s AND e.workspace_id=%s AND e.kind=%s AND e.merged_into IS NULL
            GROUP BY e.id,e.canonical_name ORDER BY e.canonical_name""", (*scope, kind))
        return [dict(id=i, canonical_name=c, aliases=a) for i, c, a in cur.fetchall()]


def resolve_client(cur, scope, name):
    """Canonical client name for `name`; the name itself when the workspace defines no clients."""
    if name is None:
        return None
    cur.execute("""SELECT e.canonical_name FROM entity_aliases a JOIN entities e
            ON (e.organization_id,e.workspace_id,e.id)=(a.organization_id,a.workspace_id,a.entity_id)
        WHERE a.organization_id=%s AND a.workspace_id=%s AND a.kind='client' AND a.normalized=%s AND a.removed_at IS NULL
          AND e.merged_into IS NULL""", (*scope, _normalized(name)))
    row = cur.fetchone()
    if row is not None:
        return row[0]
    cur.execute("SELECT 1 FROM entities WHERE organization_id=%s AND workspace_id=%s AND kind='client' LIMIT 1", scope)
    if cur.fetchone() is not None:
        raise UnknownClient(f'Unknown client "{name}"; ask an owner to add it or an alias')
    return name.strip()
