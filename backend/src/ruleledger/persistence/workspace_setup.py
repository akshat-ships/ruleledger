"""Owner view of a workspace's governance settings: topic risk and owners, review targets, members and contacts.

Read-only; every value here is changed through its own audited setter. Contact addresses are masked:
owners can replace an address but do not need to read one back.
"""

import json

from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.review_operations import _targets
from ruleledger.persistence.review_policy import _default_risk


def _mask(channel, address):
    if channel == 'email' and '@' in address:
        local, domain = address.split('@', 1)
        return f'{local[:1]}***@{domain}'
    return f'***{address[-4:]}'


def workspace_setup(connection, *, organization_id, workspace_id, identity):
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        workspace_actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT t.id,t.label,p.risk,p.rationale FROM knowledge_topics t LEFT JOIN topic_policies p
            ON (p.organization_id,p.workspace_id,p.topic_id)=(t.organization_id,t.workspace_id,t.id)
            WHERE t.organization_id=%s AND t.workspace_id=%s ORDER BY t.label LIMIT 500""", scope)
        topics = cur.fetchall()
        cur.execute("""SELECT o.topic_id,o.scope_key,o.principal_id FROM topic_owners o JOIN workspace_memberships m
                ON (m.organization_id,m.workspace_id,m.principal_id)=(o.organization_id,o.workspace_id,o.principal_id)
            WHERE o.organization_id=%s AND o.workspace_id=%s AND o.revoked_at IS NULL AND m.active
            ORDER BY o.principal_id,o.scope_key""", scope)
        owners = {}
        for topic_id, scope_key, principal in cur.fetchall():
            owners.setdefault(topic_id, []).append(
                {'principal_id': principal, 'applicability': '*' if scope_key == '*' else json.loads(scope_key)})
        out_topics = []
        for topic_id, label, risk, rationale in topics:
            basis = 'set by an owner' if risk else None
            if risk is None:
                risk, basis = _default_risk(cur, scope, label)
            out_topics.append({'topic_id': topic_id, 'label': label, 'risk': risk, 'risk_basis': basis or 'default',
                               'rationale': rationale, 'owners': owners.get(topic_id, [])})
        targets = _targets(cur, scope)
        cur.execute("""SELECT m.principal_id,m.role,c.channel,c.address FROM workspace_memberships m
            LEFT JOIN principal_contacts c ON (c.organization_id,c.principal_id)=(m.organization_id,m.principal_id) AND c.active
            WHERE m.organization_id=%s AND m.workspace_id=%s AND m.active ORDER BY m.principal_id,c.channel""", scope)
        members = {}
        for principal, role, channel, address in cur.fetchall():
            member = members.setdefault(principal, {'principal_id': principal, 'role': role, 'contacts': []})
            if channel:
                member['contacts'].append({'channel': channel, 'address': _mask(channel, address)})
        from ruleledger.persistence.people import name_fields
        name_fields(cur, organization_id, workspace_id, list(members.values()) + [o for t in out_topics for o in t['owners']], 'principal_id')
    return {'topics': out_topics, 'review_targets': {'high_risk_days': targets['high'], 'normal_days': targets['normal']},
            'members': list(members.values())}
