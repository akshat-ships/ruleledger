"""Topic risk, topic owners, and evaluating the review policy for one candidate.

Owners (workspace role `owner`) set a topic's risk and grant or revoke topic ownership per
scope. When no risk is set, a topic is high risk if its label matches a high-risk term of a
capability enabled in the workspace (AP: bank details, payment terms, tax); otherwise normal.
An explicit owner decision always wins over the default.
"""

import json
import re

from ruleledger.domain.intelligence import normalize_label
from ruleledger.domain.review_policy import decide
from ruleledger.persistence.publication import PublicationRejected
from ruleledger.persistence.audit import record as audit


class PolicyUnavailable(ValueError):
    pass


def _owner(cur, scope, identity):
    from ruleledger.persistence.human_review import _actor
    return _actor(cur, scope, identity, ('owner',))


def _topic(cur, scope, topic):
    try:
        key = normalize_label(topic)
    except ValueError as exc:
        raise PolicyUnavailable('Invalid topic') from exc
    cur.execute('SELECT id FROM knowledge_topics WHERE organization_id=%s AND workspace_id=%s AND normalized_label=%s', (*scope, key))
    row = cur.fetchone()
    if row is None:
        raise PolicyUnavailable('Unknown topic')
    return row[0]


def _scope_key(applicability):
    if applicability == '*':
        return '*'
    if not isinstance(applicability, dict) or not all(isinstance(k, str) and isinstance(v, str) and k and v
                                                      for k, v in applicability.items()):
        raise PolicyUnavailable('Invalid scope')
    return json.dumps(dict(sorted(applicability.items())), sort_keys=True, separators=(',', ':'))


def set_topic_risk(connection, *, organization_id, workspace_id, identity, topic, risk, rationale):
    if risk not in ('normal', 'high') or not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 2000:
        raise PolicyUnavailable('Risk and rationale required')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        cur.execute("""INSERT INTO topic_policies (organization_id,workspace_id,topic_id,risk,rationale,set_by) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id,topic_id) DO UPDATE SET risk=EXCLUDED.risk,rationale=EXCLUDED.rationale,
            set_by=EXCLUDED.set_by,set_at=clock_timestamp()""", (*scope, topic_id := _topic(cur, scope, topic), risk, rationale, owner))
        audit(cur, scope, actor=owner, action='set_topic_risk', subject_type='topic', subject_id=topic_id, risk=risk, rationale=rationale)


def grant_topic_owner(connection, *, organization_id, workspace_id, identity, topic, applicability, principal_id):
    """`applicability`: '*' for every scope, {} for the general rule, or e.g. {'client': 'Northwind'}."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        cur.execute("""SELECT 1 FROM workspace_memberships WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s AND active
            AND role IN ('owner','reviewer')""", (*scope, principal_id))
        if cur.fetchone() is None:
            raise PolicyUnavailable('Topic owners must be active owners or reviewers of the workspace')
        cur.execute("""INSERT INTO topic_owners (organization_id,workspace_id,topic_id,scope_key,principal_id,granted_by) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id,topic_id,scope_key,principal_id) DO UPDATE
            SET granted_by=EXCLUDED.granted_by,granted_at=clock_timestamp(),revoked_by=NULL,revoked_at=NULL""",
            (*scope, topic_id := _topic(cur, scope, topic), key := _scope_key(applicability), principal_id, owner))
        audit(cur, scope, actor=owner, action='grant_topic_owner', subject_type='topic', subject_id=topic_id, scope=key, principal=principal_id)


def revoke_topic_owner(connection, *, organization_id, workspace_id, identity, topic, applicability, principal_id):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner(cur, scope, identity)
        cur.execute("""UPDATE topic_owners SET revoked_by=%s,revoked_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s
            AND topic_id=%s AND scope_key=%s AND principal_id=%s AND revoked_at IS NULL""",
            (owner, *scope, _topic(cur, scope, topic), _scope_key(applicability), principal_id))
        if cur.rowcount != 1:
            raise PolicyUnavailable('No active ownership to revoke')
        audit(cur, scope, actor=owner, action='revoke_topic_owner', subject_type='topic', subject_id=topic,
              scope=_scope_key(applicability), principal=principal_id)


def _default_risk(cur, scope, label):
    from ruleledger.capabilities import REGISTRY, load
    cur.execute('SELECT capability FROM workspace_capabilities WHERE organization_id=%s AND workspace_id=%s', scope)
    for (name,) in cur.fetchall():
        if name in REGISTRY:
            for term in getattr(load(name), 'HIGH_RISK_TERMS', ()):
                if re.search(rf'(?<![a-z0-9]){re.escape(term)}', label.lower()):
                    return 'high', f'default for "{term}" topics'
    return 'normal', None


def evaluate(cur, scope, *, candidate_id, reviewer_id):
    """Policy verdict for this candidate and reviewer, inside the caller's transaction."""
    cur.execute("""SELECT c.submitted_by,k.topic_id,k.scope_key,t.label FROM candidates c
        LEFT JOIN claim_catalog k ON (k.organization_id,k.workspace_id,k.claim_id)=(c.organization_id,c.workspace_id,c.claim_id)
        LEFT JOIN knowledge_topics t ON (t.organization_id,t.workspace_id,t.id)=(k.organization_id,k.workspace_id,k.topic_id)
        WHERE c.organization_id=%s AND c.workspace_id=%s AND c.id=%s""", (*scope, candidate_id))
    row = cur.fetchone()
    if row is None:
        raise PublicationRejected('Review unavailable')
    submitter, topic_id, scope_key, label = row
    cur.execute("""SELECT role FROM workspace_memberships WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s AND active""",
                (*scope, reviewer_id))
    reviewer_role = (cur.fetchone() or (None,))[0]
    if topic_id is None:
        verdict = decide(catalogued=False, risk='normal', owners_registered=False, submitter_is_owner=False,
                         reviewer_is_topic_owner=False, reviewer_is_workspace_owner=reviewer_role == 'owner')
        return verdict.as_dict()
    cur.execute('SELECT risk,rationale FROM topic_policies WHERE organization_id=%s AND workspace_id=%s AND topic_id=%s', (*scope, topic_id))
    explicit = cur.fetchone()
    risk, risk_basis = (explicit[0], 'set by an owner') if explicit else _default_risk(cur, scope, label)
    cur.execute("""SELECT DISTINCT o.principal_id FROM topic_owners o JOIN workspace_memberships m
            ON (m.organization_id,m.workspace_id,m.principal_id)=(o.organization_id,o.workspace_id,o.principal_id)
        WHERE o.organization_id=%s AND o.workspace_id=%s AND o.topic_id=%s AND o.revoked_at IS NULL AND m.active
          AND o.scope_key IN ('*',%s)""", (*scope, topic_id, scope_key))
    owners = {r[0] for r in cur.fetchall()}
    verdict = decide(catalogued=True, risk=risk, owners_registered=bool(owners), submitter_is_owner=submitter in owners,
                     reviewer_is_topic_owner=reviewer_id in owners, reviewer_is_workspace_owner=reviewer_role == 'owner',
                     topic=label).as_dict()
    verdict.update(topic=label, risk_basis=risk_basis, owners=sorted(owners))
    return verdict
