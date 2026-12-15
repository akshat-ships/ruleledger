"""Explicit deployment-scoped configuration. No inherited demo defaults."""

from dataclasses import dataclass, field
import os
import json
import re
from pathlib import Path
from urllib.parse import urlparse


@dataclass(frozen=True, slots=True)
class Settings:
    organization_id: str
    issuer: str
    audience: str
    public_key: str = field(repr=False)
    database_url: str = field(repr=False)
    answer_database_url: str | None = field(default=None,repr=False)
    governance_database_url: str | None = field(default=None,repr=False)
    release_database_url: str | None = field(default=None,repr=False)
    enable_binary_uploads: bool = False
    release_requires_object_storage: bool = False
    quarantine_requires_object_storage: bool = False
    connector_admin_subjects: tuple[str,...] = field(default=(),repr=False)
    # Agent API (MCP): off unless enabled; browser origins allowed to call it (agents normally send none).
    enable_agent_api: bool = False
    agent_allowed_origins: tuple[str,...] = ()
    # Public HTTPS base URL of this API, used for OAuth protected-resource metadata.
    public_url: str | None = None
    # Teams bot (personal chat). Off unless the bot's Entra app ID is set; the other values are then required.
    teams_bot_app_id: str | None = None
    teams_tenant_id: str | None = None
    teams_workspace_id: str | None = None
    teams_service_hosts: tuple[str,...] = ()
    # Forwarding addresses (M22): the mail domain addresses are created under, e.g. in.ruleledger.example.com.
    inbound_email_domain: str | None = None
    # Entra ID sign-in (one tenant). When set, the API accepts Entra v2 access tokens with this delegated
    # scope instead of pinned-key tokens; `issuer` must be that tenant's v2.0 issuer and `audience` the API's client ID.
    entra_tenant_id: str | None = None
    entra_scope: str | None = None
    # SCIM provisioning: SHA-256 (hex) of the bearer token Entra sends, and the SCIM database role.
    scim_token_sha256: str | None = field(default=None,repr=False)
    scim_database_url: str | None = field(default=None,repr=False)
    administration_database_url: str | None = field(default=None,repr=False)  # last: Settings is also built positionally
    # Directory sync (M37): an Entra app with User.Read.All and GroupMember.Read.All application permissions reads the
    # tenant's people; writes go through the SCIM database role. Every `directory_sync_minutes` minutes (0: only when an
    # administrator asks).
    directory_client_id: str | None = None
    directory_client_secret: str | None = field(default=None,repr=False)
    directory_sync_minutes: int = 0

    def __post_init__(self):
        required=(self.organization_id, self.issuer, self.audience, self.database_url)+(() if self.entra_tenant_id else (self.public_key,))
        if not all(v.strip() for v in required):
            raise ValueError("All service settings are required")
        if self.entra_tenant_id is not None:
            from ruleledger.api.entra_auth import entra_issuer
            try:
                expected=entra_issuer(self.entra_tenant_id)
            except (ValueError,TypeError,AttributeError):
                raise ValueError('Entra tenant ID must be a GUID') from None
            if self.issuer!=expected:
                raise ValueError('Issuer must be the tenant v2.0 issuer, '+expected)
            if not isinstance(self.entra_scope,str) or not re.fullmatch(r'[A-Za-z0-9._-]{1,100}',self.entra_scope):
                raise ValueError('Entra scope must be the delegated scope name, e.g. access_as_user')
        if self.scim_token_sha256 is not None and self.scim_database_url is None:
            raise ValueError('SCIM needs both its token hash and its database')
        if self.scim_database_url is not None and self.scim_token_sha256 is None and self.directory_client_id is None:
            raise ValueError('The SCIM database is used by SCIM provisioning or directory sync; configure one of them')
        if self.directory_client_id is not None:
            from uuid import UUID
            try:
                UUID(self.directory_client_id)
            except (ValueError,TypeError,AttributeError):
                raise ValueError('Directory app ID must be a GUID') from None
            if not self.directory_client_secret or not self.entra_tenant_id or not self.scim_database_url or not self.administration_database_url:
                raise ValueError('Directory sync needs its app secret, Entra sign-in, the SCIM database and the administration database')
        if type(self.directory_sync_minutes) is not int or not (self.directory_sync_minutes==0 or 15<=self.directory_sync_minutes<=1440):
            raise ValueError('Directory sync interval must be 0 (off) or 15 to 1440 minutes')
        if self.scim_token_sha256 is not None and not re.fullmatch(r'[0-9a-f]{64}',self.scim_token_sha256):
            raise ValueError('SCIM token hash must be 64 lowercase hex characters')
        issuer = urlparse(self.issuer)
        if issuer.scheme != 'https' or not issuer.hostname or issuer.query or issuer.fragment:
            raise ValueError("Identity issuer must be an explicit HTTPS URL")
        subjects=self.connector_admin_subjects
        if not isinstance(subjects,tuple) or len(subjects)>100 or any(not isinstance(s,str) or not s.strip() or len(s)>512 for s in subjects) or len(set(subjects))!=len(subjects):
            raise ValueError('Invalid connector administrator subjects')
        if self.public_url is not None:
            public = urlparse(self.public_url)
            if public.scheme != 'https' or not public.hostname or public.query or public.fragment or public.path not in ('', '/'):
                raise ValueError('Public URL must be an HTTPS origin')
        if self.inbound_email_domain is not None:
            from ruleledger.persistence.inbound_email import domain_ok
            if not domain_ok(self.inbound_email_domain):
                raise ValueError('Inbound email domain must be a domain name')
        if self.teams_bot_app_id is not None:
            from uuid import UUID
            try:
                UUID(self.teams_bot_app_id); UUID(self.teams_tenant_id)
            except (ValueError,TypeError,AttributeError):
                raise ValueError('Teams bot app and tenant IDs must be GUIDs') from None
            if not self.teams_workspace_id or not self.answer_database_url or not self.governance_database_url:
                raise ValueError('Teams bot needs a workspace and the answer and governance databases')
            hosts=self.teams_service_hosts
            if not isinstance(hosts,tuple) or not hosts or len(hosts)>10 or any(not isinstance(h,str) or not re.fullmatch(r'[a-z0-9-]+(\.[a-z0-9-]+)+',h) for h in hosts):
                raise ValueError('Teams service hosts must be host names, e.g. smba.trafficmanager.net')
        origins=self.agent_allowed_origins
        if not isinstance(origins,tuple) or len(origins)>20 or any(not isinstance(o,str) or not o.startswith('https://') or o.rstrip('/')!=o or len(o)>200 for o in origins):
            raise ValueError('Agent origins must be HTTPS origins')

    @classmethod
    def from_environment(cls):
        entra = os.environ.get('RULELEDGER_ENTRA_TENANT_ID') or None
        required = ('RULELEDGER_ORGANIZATION_ID', 'RULELEDGER_ISSUER', 'RULELEDGER_AUDIENCE', 'RULELEDGER_DATABASE_URL') + (() if entra else ('RULELEDGER_PUBLIC_KEY_FILE',))
        if any(not os.environ.get(name, '').strip() for name in required):
            raise ValueError("Missing required Ruleledger service settings")
        key_file = os.environ.get('RULELEDGER_PUBLIC_KEY_FILE')
        return cls(os.environ['RULELEDGER_ORGANIZATION_ID'], os.environ['RULELEDGER_ISSUER'], os.environ['RULELEDGER_AUDIENCE'],
                   Path(key_file).read_text() if key_file else '', os.environ['RULELEDGER_DATABASE_URL'],
                   os.environ.get('RULELEDGER_ANSWER_DATABASE_URL') or None,
                   os.environ.get('RULELEDGER_GOVERNANCE_DATABASE_URL') or None,
                   os.environ.get('RULELEDGER_RELEASE_DATABASE_URL') or None,
                   connector_admin_subjects=parse_admin_subjects(json.loads(os.environ.get('RULELEDGER_CONNECTOR_ADMIN_SUBJECTS','[]'))),
                   enable_agent_api=os.environ.get('RULELEDGER_ENABLE_AGENT_API')=='true',
                   agent_allowed_origins=tuple(json.loads(os.environ.get('RULELEDGER_AGENT_ALLOWED_ORIGINS','[]'))),
                   public_url=os.environ.get('RULELEDGER_PUBLIC_URL') or None,
                   administration_database_url=os.environ.get('RULELEDGER_ADMINISTRATION_DATABASE_URL') or None,
                   inbound_email_domain=(os.environ.get('RULELEDGER_INBOUND_EMAIL_DOMAIN') or '').lower() or None,
                   teams_bot_app_id=os.environ.get('RULELEDGER_TEAMS_BOT_APP_ID') or None,
                   teams_tenant_id=os.environ.get('RULELEDGER_TEAMS_TENANT_ID') or None,
                   teams_workspace_id=os.environ.get('RULELEDGER_TEAMS_WORKSPACE_ID') or None,
                   teams_service_hosts=tuple(json.loads(os.environ.get('RULELEDGER_TEAMS_SERVICE_HOSTS','[]'))),
                   entra_tenant_id=entra, entra_scope=os.environ.get('RULELEDGER_ENTRA_SCOPE') or None,
                   scim_token_sha256=os.environ.get('RULELEDGER_SCIM_TOKEN_SHA256') or None,
                   scim_database_url=os.environ.get('RULELEDGER_SCIM_DATABASE_URL') or None,
                   directory_client_id=os.environ.get('RULELEDGER_DIRECTORY_CLIENT_ID') or None,
                   directory_client_secret=os.environ.get('RULELEDGER_DIRECTORY_CLIENT_SECRET') or None,
                   directory_sync_minutes=int(os.environ.get('RULELEDGER_DIRECTORY_SYNC_MINUTES') or 0))


def parse_admin_subjects(value):
    if not isinstance(value,list):
        raise ValueError('Connector administrator subjects must be a JSON array')
    return tuple(value)
