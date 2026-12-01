"""Per-workspace capabilities: enablement, parameter bindings, rule lookup and calculations.

The core never knows what a capability computes. It enables a registered capability only
when an owner asks (disabled by default), lets an owner bind each capability parameter to a
catalog rule (topic + label), and gives calculators a `Rules` lookup that returns the rule
version in force for the requested scope and date:

- scope: the client-specific claim (`{"client": X}`) when one exists, otherwise the general
  claim (`{}`) - but never silently the general rule when the client rule exists and the
  asker cannot read its evidence;
- time: valid at the business date asked about (a date means noon UTC on that day, inside
  the Indian business day), as known at the transaction instant (default: now);
- access: the asker must currently be able to read every evidence revision of the version.

A missing binding, rule, value or permission raises `RuleNotFound`; there is no default.
Each successful calculation is logged with the exact rule versions it used.
"""

from datetime import UTC, datetime, time
import json
from uuid import uuid4

from ruleledger.capabilities import REGISTRY, load
from ruleledger.capabilities.base import InvalidInput, RuleNotFound, RuleValue
from ruleledger.domain.intelligence import normalize_label
from ruleledger.domain.temporal import utc_instant
from ruleledger.ingestion.structure import citation_label
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.entities import UnknownClient, resolve_client
from ruleledger.persistence.audit import record as audit

NUMERIC = frozenset({'percentage', 'money', 'days', 'number'})


class CapabilityUnavailable(ValueError):
    pass


def _actor(cur, scope, identity, roles):
    from ruleledger.persistence.human_review import _actor as actor
    return actor(cur, scope, identity, roles)


def _capability(name):
    if name not in REGISTRY:
        raise CapabilityUnavailable('Unknown capability')
    return load(name)


def _enabled(cur, scope, name):
    cur.execute('SELECT 1 FROM workspace_capabilities WHERE organization_id=%s AND workspace_id=%s AND capability=%s',
                (*scope, name))
    if cur.fetchone() is None:
        raise CapabilityUnavailable('Capability is not enabled for this workspace')


def enable_capability(connection, *, organization_id, workspace_id, identity, capability):
    _capability(capability)
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        cur.execute("""INSERT INTO workspace_capabilities (organization_id,workspace_id,capability,enabled_by)
            VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (*scope, capability, owner))
        if cur.rowcount == 1:
            audit(cur, scope, actor=owner, action='enable_capability', subject_type='capability', subject_id=capability)


def bind_parameter(connection, *, organization_id, workspace_id, identity, capability, parameter, topic, label):
    """Owner maps a capability parameter to a catalog rule identity (all its scopes)."""
    module = _capability(capability)
    if parameter not in module.PARAMETERS:
        raise CapabilityUnavailable('Unknown parameter')
    try:
        topic_key, label_key = normalize_label(topic), normalize_label(label)
    except ValueError as exc:
        raise CapabilityUnavailable('Invalid topic or label') from exc
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        _enabled(cur, scope, capability)
        cur.execute("""SELECT t.id FROM knowledge_topics t WHERE t.organization_id=%s AND t.workspace_id=%s AND t.normalized_label=%s
            AND EXISTS (SELECT 1 FROM claim_catalog c WHERE (c.organization_id,c.workspace_id,c.topic_id)=(t.organization_id,t.workspace_id,t.id)
              AND c.normalized_label=%s)""", (*scope, topic_key, label_key))
        row = cur.fetchone()
        if row is None:
            raise CapabilityUnavailable('No catalog rule with this topic and label')
        cur.execute("""INSERT INTO capability_bindings (organization_id,workspace_id,capability,parameter,topic_id,normalized_label,bound_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (organization_id,workspace_id,capability,parameter)
            DO UPDATE SET topic_id=EXCLUDED.topic_id,normalized_label=EXCLUDED.normalized_label,bound_by=EXCLUDED.bound_by,
                bound_at=clock_timestamp()""", (*scope, capability, parameter, row[0], label_key, owner))
        audit(cur, scope, actor=owner, action='bind_parameter', subject_type='capability_parameter', subject_id=f'{capability}:{parameter}',
              topic=topic, label=label)


def binding_status(connection, *, organization_id, workspace_id, identity, capability):
    """Every parameter with its binding (or None), for the owner's setup screen."""
    module = _capability(capability)
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        _actor(cur, scope, identity, ('owner', 'reviewer'))
        _enabled(cur, scope, capability)
        cur.execute("""SELECT b.parameter,t.label,b.normalized_label FROM capability_bindings b
            JOIN knowledge_topics t ON (t.organization_id,t.workspace_id,t.id)=(b.organization_id,b.workspace_id,b.topic_id)
            WHERE b.organization_id=%s AND b.workspace_id=%s AND b.capability=%s""", (*scope, capability))
        bound = {p: dict(topic=t, label=lbl) for p, t, lbl in cur.fetchall()}
        return {p: dict(spec, binding=bound.get(p)) for p, spec in module.PARAMETERS.items()}


def _instant(as_of):
    if isinstance(as_of, datetime):
        return utc_instant(as_of)
    return datetime.combine(as_of, time(12, 0), tzinfo=UTC)  # inside the business day in India


class DatabaseRules:
    """`Rules` for calculators, bound to one transaction, asker, workspace and capability."""

    def __init__(self, cur, scope, *, principal, capability, valid_at, known_at):
        self.cur, self.scope, self.principal = cur, scope, principal
        self.module, self.capability = load(capability), capability
        self.valid_at, self.known_at = valid_at, known_at
        self.used: list[str] = []

    def get(self, parameter, client=None, as_of=None):
        spec = self.module.PARAMETERS.get(parameter)
        if spec is None:
            raise RuleNotFound(f'{parameter} is not a parameter of this capability')
        cur = self.cur
        cur.execute("""SELECT topic_id,normalized_label FROM capability_bindings WHERE organization_id=%s AND workspace_id=%s
            AND capability=%s AND parameter=%s""", (*self.scope, self.capability, parameter))
        binding = cur.fetchone()
        if binding is None:
            raise RuleNotFound(f'{parameter} is not bound to a rule in this workspace')
        instant = _instant(as_of) if as_of is not None else self.valid_at
        try:
            client = resolve_client(cur, self.scope, client)  # "NW" or "Northwind Pvt Ltd" -> the canonical client
        except UnknownClient as exc:
            raise RuleNotFound(str(exc)) from exc
        scopes = ([json.dumps({'client': client}, separators=(',', ':'))] if client else []) + ['{}']
        for scope_key in scopes:
            cur.execute("""SELECT v.id,v.claim_id,v.statement,v.typed_value,v.valid_from,v.valid_to,c.applicability
                FROM claim_catalog k JOIN claim_versions v ON (v.organization_id,v.workspace_id,v.claim_id)=(k.organization_id,k.workspace_id,k.claim_id)
                JOIN claims c ON (c.organization_id,c.workspace_id,c.id)=(v.organization_id,v.workspace_id,v.claim_id)
                WHERE k.organization_id=%s AND k.workspace_id=%s AND k.topic_id=%s AND k.normalized_label=%s AND k.scope_key=%s
                  AND v.kind<>'practice'
                  AND tstzrange(v.valid_from,v.valid_to,'[)') @> %s::timestamptz
                  AND tstzrange(v.recorded_at,v.retracted_at,'[)') @> %s::timestamptz""",
                (*self.scope, *binding, scope_key, instant, self.known_at))
            row = cur.fetchone()
            if row is None:
                continue
            version_id, claim_id, statement, value, valid_from, valid_to, applicability = row
            # Source named by its inferred title; source_resources stays outside this role's boundary.
            cur.execute("""SELECT e.source_id,e.revision_id,e.locator,b.section_path,m.value FROM version_evidence e
                LEFT JOIN revision_metadata m ON (m.organization_id,m.source_id,m.revision_id,m.field)=(e.organization_id,e.source_id,e.revision_id,'title')
                LEFT JOIN canonical_blocks b ON (b.organization_id,b.source_id,b.revision_id,b.locator)=(e.organization_id,e.source_id,e.revision_id,e.locator)
                WHERE e.organization_id=%s AND e.workspace_id=%s AND e.version_id=%s ORDER BY e.source_id,e.locator""",
                (*self.scope, version_id))
            evidence = cur.fetchall()
            if not evidence or not evidence_accessible(cur, self.scope[0], self.principal, [e[:3] for e in evidence]):
                raise RuleNotFound(f'{parameter}: the rule in force is not available to you')  # never fall back
            value = value or {'type': 'text', 'text': statement}
            if spec['value_type'] in NUMERIC and value.get('number') is None and not value.get('text'):
                raise RuleNotFound(f'{parameter}: the rule in force has no value')
            self.used.append(version_id)
            return RuleValue(parameter=parameter, version_id=version_id, claim_id=claim_id, statement=statement, value=value,
                             scope=dict(applicability or {}), valid_from=valid_from, valid_to=valid_to,
                             evidence=tuple(dict(source_id=s, revision_id=r, locator=loc, title=title,
                                                 citation=citation_label(tuple(section or ()))) for s, r, loc, section, title in evidence))
        raise RuleNotFound(f'{parameter}: no rule in force' + (f' for {client} or in general' if client else ''))


def calculate(connection, *, organization_id, workspace_id, identity, capability, calculator, inputs,
              valid_at=None, known_at=None):
    """Run one calculator for a workspace member. Returns a status and a citeable result.

    `rule_missing` and `invalid_input` are answers (the asker learns which rule or input is
    missing); infrastructure failures propagate.
    """
    module = _capability(capability)
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        principal = _actor(cur, scope, identity, ('employee', 'owner', 'reviewer'))
        _enabled(cur, scope, capability)
        cur.execute('SELECT clock_timestamp()')
        now = cur.fetchone()[0]
        valid = _instant(valid_at) if valid_at is not None else now
        known = utc_instant(known_at) if known_at is not None else now
        rules = DatabaseRules(cur, scope, principal=principal, capability=capability, valid_at=valid, known_at=known)
        try:
            outcome = module.run(calculator, dict(inputs), rules)
        except RuleNotFound as exc:
            return dict(status='rule_missing', detail=str(exc))
        except InvalidInput as exc:
            return dict(status='invalid_input', detail=str(exc))
        result = outcome.as_dict()
        calculation_id = str(uuid4())
        cur.execute("""INSERT INTO capability_calculations (organization_id,workspace_id,id,capability,calculator,principal_id,inputs,
            outcome,version_ids,valid_at,known_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (*scope, calculation_id, capability, calculator, principal, json.dumps(inputs, default=str),
             json.dumps(result, default=str), [c['version_id'] for c in result['citations']], valid, known))
        return dict(status='calculated', calculation_id=calculation_id, valid_at=valid, known_at=known, **result)

