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

    def __post_init__(self):
        if not all(v.strip() for v in (self.organization_id, self.issuer, self.audience,
                                      self.public_key, self.database_url)):
            raise ValueError("All service settings are required")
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
        required = ('RULELEDGER_ORGANIZATION_ID', 'RULELEDGER_ISSUER', 'RULELEDGER_AUDIENCE',
                    'RULELEDGER_PUBLIC_KEY_FILE', 'RULELEDGER_DATABASE_URL')
        if any(not os.environ.get(name, '').strip() for name in required):
            raise ValueError("Missing required Ruleledger service settings")
        return cls(os.environ[required[0]], os.environ[required[1]], os.environ[required[2]],
                   Path(os.environ[required[3]]).read_text(), os.environ[required[4]],
                   os.environ.get('RULELEDGER_ANSWER_DATABASE_URL') or None,
                   os.environ.get('RULELEDGER_GOVERNANCE_DATABASE_URL') or None,
                   os.environ.get('RULELEDGER_RELEASE_DATABASE_URL') or None,
                   connector_admin_subjects=parse_admin_subjects(json.loads(os.environ.get('RULELEDGER_CONNECTOR_ADMIN_SUBJECTS','[]'))),
                   enable_agent_api=os.environ.get('RULELEDGER_ENABLE_AGENT_API')=='true',
                   agent_allowed_origins=tuple(json.loads(os.environ.get('RULELEDGER_AGENT_ALLOWED_ORIGINS','[]'))),
                   public_url=os.environ.get('RULELEDGER_PUBLIC_URL') or None,
                   teams_bot_app_id=os.environ.get('RULELEDGER_TEAMS_BOT_APP_ID') or None,
                   teams_tenant_id=os.environ.get('RULELEDGER_TEAMS_TENANT_ID') or None,
                   teams_workspace_id=os.environ.get('RULELEDGER_TEAMS_WORKSPACE_ID') or None,
                   teams_service_hosts=tuple(json.loads(os.environ.get('RULELEDGER_TEAMS_SERVICE_HOSTS','[]'))))


def parse_admin_subjects(value):
    if not isinstance(value,list):
        raise ValueError('Connector administrator subjects must be a JSON array')
    return tuple(value)
