"""Administration API (M23, ADR-101): organization administrators manage people and operations in the app.

Its database role is separate from the governance and answer roles and limited to exactly what the administration
functions touch (exact columns, row security on, no DELETE). Operations counts read status and timestamp columns
only, never question or rule text.
"""

from contextlib import contextmanager
from typing import Literal

import psycopg

from ruleledger.persistence import administration as admin

SELECT_ONLY = {  # column-level reads for operations counts
    'answer_jobs': ('organization_id', 'status', 'available_at', 'attempts', 'created_at'),
    'ingestion_jobs': ('organization_id', 'status'),
    'extraction_jobs': ('organization_id', 'status'),
    'claim_versions': ('organization_id', 'workspace_id', 'id', 'purged_at'),
    'claim_embeddings': ('organization_id', 'workspace_id', 'version_id'),
    'notifications': ('organization_id', 'status', 'created_at'),
    'teams_replies': ('organization_id', 'status', 'created_at'),
    'inference_usage': ('organization_id', 'status', 'created_at', 'charged', 'stage', 'model_id'),  # model per stage: where AI runs
    'inference_budgets': ('organization_id', 'monthly_limit'),
    # Which connections and forwarding addresses exist, by name, to set retention per source (M55); never their content.
    'connector_connections': ('organization_id', 'workspace_id', 'id', 'provider', 'status'),
    'connector_activations': ('organization_id', 'workspace_id', 'request_id', 'connection_id'),
    'connector_onboarding_requests': ('organization_id', 'workspace_id', 'id', 'label', 'provider'),
    'inbound_addresses': ('organization_id', 'workspace_id', 'id', 'label', 'disabled_at'),
}
INSERT = {
    'identity_bindings': ('organization_id', 'issuer', 'subject', 'principal_id', 'active'),
    'workspace_memberships': ('organization_id', 'workspace_id', 'principal_id', 'role', 'active'),
    'principal_contacts': ('organization_id', 'principal_id', 'channel', 'address', 'active', 'set_by'),
    'principal_suspensions': ('organization_id', 'id', 'principal_id', 'suspended_by', 'reason', 'reference', 'prior'),
    'identity_audit': ('organization_id', 'id', 'actor', 'action', 'subject_type', 'subject_id', 'details'),
    'governance_audit': ('organization_id', 'workspace_id', 'id', 'actor_id', 'action', 'subject_type', 'subject_id', 'details'),
    'group_role_mappings': ('organization_id', 'workspace_id', 'group_id', 'role', 'active', 'set_by'),
    'retention_policies': ('organization_id', 'answer_days', 'notification_days', 'rejected_upload_days', 'set_by'),
    'directory_groups': ('organization_id', 'entra_group_id', 'display_name', 'active', 'set_by'),
    'source_retention_rules': ('organization_id', 'kind', 'target_id', 'unused_days', 'set_by'),
}
UPDATE = {
    'principals': ('active',),
    'identity_bindings': ('principal_id', 'active'),
    'workspace_memberships': ('role', 'active'),
    'principal_contacts': ('address', 'active', 'set_by', 'set_at'),
    'principal_suspensions': ('lifted_by', 'lifted_reason', 'lifted_at'),
    'group_role_mappings': ('role', 'active', 'set_by', 'set_at'),
    'retention_policies': ('answer_days', 'notification_days', 'rejected_upload_days', 'set_by', 'set_at'),
    'scim_users': ('organization_id',),  # row lock only (sync reads FOR UPDATE); RLS keeps it in the organization
    'directory_groups': ('display_name', 'active', 'set_by', 'set_at'),
    'source_retention_rules': ('unused_days', 'set_by', 'set_at'),
}
READ = ('principals', 'identity_bindings', 'workspace_memberships', 'principal_contacts', 'principal_suspensions', 'identity_audit',
        'governance_audit', 'group_role_mappings', 'retention_policies', 'organization_admins', 'scim_users', 'scim_groups',
        'scim_group_members', 'workspaces', 'directory_groups', 'directory_sync_runs', 'source_retention_rules')
TABLES = tuple(sorted(set(READ) | set(SELECT_ONLY)))


def check_administration_role(conn):
    """Refuse to start with a role that can do more than administration."""
    role = conn.execute('SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=current_user').fetchone()
    if role is None or any(role):
        raise RuntimeError('Privileged administration role rejected')
    if not conn.execute("SELECT pg_has_role(current_user,'ruleledger_provisioning','MEMBER')").fetchone()[0]:
        raise RuntimeError('Administration role must be a member of ruleledger_provisioning')  # write policies on people
    for (table,) in conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=current_schema()').fetchall():
        if conn.execute("SELECT has_table_privilege(%s,'DELETE,TRUNCATE')", (table,)).fetchone()[0]:
            raise RuntimeError('Administration role has excessive privileges')
        if table in TABLES and not conn.execute('SELECT row_security_active(%s::regclass)', (table,)).fetchone()[0]:
            raise RuntimeError('Administration role must enforce row security')
        columns = conn.execute("""SELECT attname,has_column_privilege(attrelid,attnum,'SELECT'),has_column_privilege(attrelid,attnum,'INSERT'),
            has_column_privilege(attrelid,attnum,'UPDATE') FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped""",
                               (table,)).fetchall()
        if {n for n, _, i, _ in columns if i} != set(INSERT.get(table, ())) or {n for n, _, _, u in columns if u} != set(UPDATE.get(table, ())):
            raise RuntimeError('Administration role privileges do not match contract')
        readable = {n for n, s, _, _ in columns if s}
        expected = {n for n, *_ in columns} if table in READ else set(SELECT_ONLY.get(table, ()))
        if readable != expected:
            raise RuntimeError('Administration role read scope does not match contract')


@contextmanager
def administration_connection(settings):
    if not settings.administration_database_url:
        raise RuntimeError('Administration API disabled')
    with psycopg.connect(settings.administration_database_url, connect_timeout=5, autocommit=True) as conn:
        conn.execute("SELECT set_config('ruleledger.organization_id',%s,false)", (settings.organization_id,))
        conn.execute("SELECT set_config('statement_timeout','5000',false)")
        check_administration_role(conn)
        yield conn


def administration_router(settings, verified_identity, connection_factory):
    from fastapi import APIRouter, Depends, HTTPException
    from pydantic import BaseModel, ConfigDict, Field

    class Strict(BaseModel):
        model_config = ConfigDict(extra='forbid')

    class Suspend(Strict):
        reason: str = Field(min_length=3, max_length=500)
        reference: str | None = Field(default=None, max_length=100)

    class Lift(Strict):
        reason: str = Field(min_length=3, max_length=500)

    class GroupRole(Strict):
        workspace_id: str = Field(min_length=1, max_length=200)
        group: str = Field(min_length=1, max_length=256)
        role: Literal['employee', 'reviewer', 'owner'] | None

    class Account(Strict):
        kind: Literal['teams', 'slack', 'google']
        workspace_id: str = Field(min_length=1, max_length=200)
        principal_id: str | None = Field(default=None, max_length=200)
        account: str = Field(min_length=1, max_length=200)  # Entra object ID for Teams, member ID for Slack, account ID for Google
        slack_team: str | None = Field(default=None, max_length=40)
        replace: bool = False
        active: bool = True

    class Retention(Strict):
        answer_days: int
        notification_days: int
        rejected_upload_days: int

    class SourceRetention(Strict):
        unused_days: int | None  # None: keep everything that came in through it

    router = APIRouter(prefix='/v1/admin')
    teams_tenant = settings.teams_tenant_id or settings.entra_tenant_id

    def invoke(fn, identity, **kwargs):
        try:
            with connection_factory(settings) as conn:
                return fn(conn, organization_id=settings.organization_id, identity=identity, **kwargs)
        except admin.AdminDenied:
            raise HTTPException(403, 'Administrators only') from None
        except admin.AdminRequestRejected as exc:
            raise HTTPException(409, str(exc)[:200]) from None  # fixed texts only
        except psycopg.IntegrityError:
            raise HTTPException(409, 'Administration conflict') from None
        except ValueError:
            raise HTTPException(422, 'Invalid administration request') from None
        except Exception:
            raise HTTPException(503, 'Administration service unavailable') from None

    @router.get('/me')
    def me(identity=Depends(verified_identity)):
        return invoke(admin.whoami, identity)

    @router.get('/people')
    def people(identity=Depends(verified_identity)):
        return {'people': invoke(admin.people, identity)}

    @router.post('/people/{principal_id}/suspension')
    def suspend(principal_id: str, body: Suspend, identity=Depends(verified_identity)):
        return invoke(admin.suspend, identity, principal_id=principal_id, reason=body.reason, reference=body.reference)

    @router.post('/people/{principal_id}/suspension/lift')
    def lift(principal_id: str, body: Lift, identity=Depends(verified_identity)):
        return invoke(admin.lift, identity, principal_id=principal_id, reason=body.reason)

    @router.get('/groups')
    def groups(identity=Depends(verified_identity)):
        return invoke(admin.groups, identity)

    @router.put('/groups/role')
    def group_role(body: GroupRole, identity=Depends(verified_identity)):
        return invoke(admin.set_group_role, identity, tenant_id=settings.entra_tenant_id, workspace_id=body.workspace_id,
                      group_name=body.group, role=body.role)

    @router.post('/accounts')
    def account(body: Account, identity=Depends(verified_identity)):
        if body.kind == 'teams':
            if not teams_tenant:
                raise HTTPException(409, 'Teams is not configured')
            return invoke(admin.link_account, identity, kind='teams', workspace_id=body.workspace_id, principal_id=body.principal_id,
                          tenant_id=teams_tenant, object_id=body.account, replace=body.replace, active=body.active)
        if body.kind == 'google':
            return invoke(admin.link_account, identity, kind='google', workspace_id=body.workspace_id, principal_id=body.principal_id,
                          user=body.account, replace=body.replace, active=body.active)
        return invoke(admin.link_account, identity, kind='slack', workspace_id=body.workspace_id, principal_id=body.principal_id,
                      team=body.slack_team, user=body.account, replace=body.replace, active=body.active)

    @router.get('/retention')
    def retention(identity=Depends(verified_identity)):
        return {'retention': invoke(admin.retention, identity)}

    @router.put('/retention')
    def set_retention(body: Retention, identity=Depends(verified_identity)):
        return {'retention': invoke(admin.set_retention, identity, **body.model_dump())}

    @router.get('/retention/sources')
    def source_retention(identity=Depends(verified_identity)):
        """Each connection and forwarding address, and how long what never became part of a rule is kept (M55)."""
        return {'sources': invoke(admin.source_retention, identity)}

    @router.put('/retention/sources/{kind}/{target_id}')
    def set_source_retention(kind: Literal['connection', 'forwarding_address'], target_id: str, body: SourceRetention,
                             identity=Depends(verified_identity)):
        return {'sources': invoke(admin.set_source_retention, identity, kind=kind, target_id=target_id, unused_days=body.unused_days)}

    @router.get('/operations')
    def operations(identity=Depends(verified_identity)):
        return {'operations': invoke(admin.operations, identity)}

    @router.get('/ai-processing')
    def ai_processing(identity=Depends(verified_identity)):
        """Which model each AI step used in the last 30 days, its provider and where it was processed (ADR-127)."""
        return {'ai_processing': invoke(admin.ai_processing, identity)}

    return router
