"""Explicit deployment-scoped configuration. No inherited demo defaults."""

from dataclasses import dataclass, field
import os
import json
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
                   connector_admin_subjects=parse_admin_subjects(json.loads(os.environ.get('RULELEDGER_CONNECTOR_ADMIN_SUBJECTS','[]'))))


def parse_admin_subjects(value):
    if not isinstance(value,list):
        raise ValueError('Connector administrator subjects must be a JSON array')
    return tuple(value)
