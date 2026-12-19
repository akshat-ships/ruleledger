"""The first tenant on a fresh deployment: organization, workspace and one owner who can sign in (ADR-111).

Run by the AWS migration task from the `tenant` block of its secret, as the database administrator. It only creates
what is missing and never changes what exists (names, people, the extraction model), so re-running it after people have
used the app is harmless. The one exception is the model budget (`monthly_budget_usd`, `calls_per_minute`): the app has
no screen to change it, so the secret is its source and each run applies it.

    "tenant": {"organization_name": "Acme", "workspace_id": "ap", "workspace_name": "Accounts payable",
               "entra_tenant_id": "<uuid>", "owner_object_id": "<the owner's Entra object ID>",
               "monthly_budget_usd": 25, "calls_per_minute": 30, "extraction_model_id": "in.anthropic.claude-sonnet-5"}
"""

import re
from uuid import UUID

KEYS = {'organization_name', 'workspace_id', 'workspace_name', 'entra_tenant_id', 'owner_object_id', 'monthly_budget_usd',
        'calls_per_minute', 'extraction_model_id'}


class TenantRejected(ValueError):
    pass


def validate(tenant) -> dict:
    if not isinstance(tenant, dict) or set(tenant) != KEYS:
        raise TenantRejected(f'tenant needs exactly: {", ".join(sorted(KEYS))}')
    for key in ('organization_name', 'workspace_name', 'extraction_model_id'):
        if not isinstance(tenant[key], str) or not 0 < len(tenant[key].strip()) <= 200:
            raise TenantRejected(f'{key} must be non-empty text')
    if not isinstance(tenant['workspace_id'], str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}', tenant['workspace_id']):
        raise TenantRejected('workspace_id: lowercase letters, digits and hyphens')
    try:
        for key in ('entra_tenant_id', 'owner_object_id'):
            UUID(tenant[key])
    except (ValueError, TypeError, AttributeError):
        raise TenantRejected('entra_tenant_id and owner_object_id must be UUIDs') from None
    budget, rate = tenant['monthly_budget_usd'], tenant['calls_per_minute']
    if type(budget) not in (int, float) or not 0 < budget <= 10_000 or type(rate) is not int or not 1 <= rate <= 1_000:
        raise TenantRejected('monthly_budget_usd must be 0–10000 and calls_per_minute 1–1000')
    return tenant


def ensure(connection, tenant: dict, *, organization_id: str) -> dict:
    """Create what is missing in one transaction; returns what was created (no identifiers of people)."""
    from ruleledger.admin import grant_admin
    from ruleledger.api.entra_auth import entra_issuer
    from ruleledger.persistence.authorization import IdentityReference
    from ruleledger.persistence.extraction_jobs import configure
    tenant = validate(tenant)
    org, workspace = organization_id, tenant['workspace_id']
    subject = str(UUID(tenant['owner_object_id']))
    issuer, principal = entra_issuer(tenant['entra_tenant_id']), f'entra-{subject}'
    created = {}

    def insert(name, statement, params):
        created[name] = connection.execute(statement + ' ON CONFLICT DO NOTHING RETURNING 1', params).fetchone() is not None

    with connection.transaction():
        insert('organization', 'INSERT INTO organizations (id,name) VALUES (%s,%s)', (org, tenant['organization_name']))
        insert('workspace', 'INSERT INTO workspaces (organization_id,id,name) VALUES (%s,%s,%s)', (org, workspace, tenant['workspace_name']))
        insert('owner', 'INSERT INTO principals (organization_id,id,active) VALUES (%s,%s,true)', (org, principal))
        insert('membership', '''INSERT INTO workspace_memberships (organization_id,workspace_id,principal_id,role,active)
            VALUES (%s,%s,%s,'owner',true)''', (org, workspace, principal))
        insert('sign_in', 'INSERT INTO identity_bindings (organization_id,issuer,subject,principal_id,active) VALUES (%s,%s,%s,%s,true)',
               (org, issuer, subject, principal))
        limit = round(tenant['monthly_budget_usd'] * 1_000_000_000)
        before = connection.execute('SELECT monthly_limit,calls_per_minute FROM inference_budgets WHERE organization_id=%s',
                                    (org,)).fetchone()
        connection.execute('INSERT INTO inference_budgets (organization_id,monthly_limit,calls_per_minute) VALUES (%s,%s,%s) '
                           'ON CONFLICT (organization_id) DO UPDATE SET monthly_limit=EXCLUDED.monthly_limit,'
                           'calls_per_minute=EXCLUDED.calls_per_minute', (org, limit, tenant['calls_per_minute']))
        created['budget'] = before is None
        created['budget_changed'] = before is not None and tuple(before) != (limit, tenant['calls_per_minute'])
        if created['owner']:
            grant_admin(connection, organization_id=org, principal_id=principal, actor='deployment')
        has_policy = connection.execute('SELECT model_id FROM extraction_policies WHERE organization_id=%s AND workspace_id=%s',
                                        (org, workspace)).fetchone()
        created['extraction_policy'] = not has_policy
        # The deployment's model provider can change (Bedrock to Foundry and back, ADR-127): queued extraction then runs
        # on the deployment's model. Owner, approval generation and on/off stay as they are.
        created['extraction_model_changed'] = bool(has_policy) and has_policy[0] != tenant['extraction_model_id']
        if created['extraction_model_changed']:
            connection.execute('UPDATE extraction_policies SET model_id=%s WHERE organization_id=%s AND workspace_id=%s',
                               (tenant['extraction_model_id'], org, workspace))
        if not has_policy:
            configure(connection, organization_id=org, workspace_id=workspace, identity=IdentityReference(issuer, subject),
                      model_id=tenant['extraction_model_id'], enabled=True)
    return created
