"""Catalog suggestions for an owner: unmapped extraction proposals grouped by parameter.

Each suggestion gives a topic and label to register, how many unmapped proposals support it,
the most common explicit scope, whether the catalog already has that topic and label (so the
owner can map instead of registering), and up to three supporting proposal IDs. Only
proposals whose evidence the owner can currently read are counted. Nothing is created here;
registering uses the catalog's own owner-checked function.
"""

from collections import Counter

from ruleledger.domain.intelligence import normalize_label
from ruleledger.domain.schema_suggestions import parameter_key, split_parameter
from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.authorization import evidence_accessible

MAX_SCANNED = 2000


def catalog_suggestions(connection, *, organization_id, workspace_id, identity, limit=50):
    if type(limit) is not int or not 0 < limit <= 100:
        raise ValueError('Invalid limit')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT id,parameter,scope_hint,source_id,revision_id,locator FROM extraction_proposals
            WHERE organization_id=%s AND workspace_id=%s AND candidate_id IS NULL AND parameter IS NOT NULL
            ORDER BY id LIMIT %s""", (*scope, MAX_SCANNED))
        groups: dict[str, dict] = {}
        for proposal_id, parameter, scope_hint, source_id, revision_id, locator in cur.fetchall():
            if not evidence_accessible(cur, organization_id, owner, [(source_id, revision_id, locator)]):
                continue
            try:
                key = parameter_key(parameter)
            except ValueError:
                continue
            group = groups.setdefault(key, dict(parameter=parameter, proposals=[], scopes=Counter()))
            group['proposals'].append(proposal_id)
            group['scopes'][tuple(sorted((scope_hint or {}).items()))] += 1
        out = []
        for key, group in groups.items():
            topic, label = split_parameter(group['parameter'])
            cur.execute("""SELECT c.claim_id,c.scope_key FROM claim_catalog c JOIN knowledge_topics t
                    ON (t.organization_id,t.workspace_id,t.id)=(c.organization_id,c.workspace_id,c.topic_id)
                WHERE c.organization_id=%s AND c.workspace_id=%s AND t.normalized_label=%s AND c.normalized_label=%s ORDER BY c.scope_key""",
                (*scope, normalize_label(topic), normalize_label(label)))
            existing = [dict(claim_id=c, scope=s) for c, s in cur.fetchall()]
            common_scope, _ = group['scopes'].most_common(1)[0]
            out.append(dict(parameter=group['parameter'], topic=topic, label=label, proposals=len(group['proposals']),
                            examples=sorted(group['proposals'])[:3], suggested_scope=dict(common_scope), existing=existing))
        return sorted(out, key=lambda s: (-s['proposals'], s['topic'], s['label']))[:limit]
