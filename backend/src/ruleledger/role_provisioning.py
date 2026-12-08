"""Production database roles: provision from the shared grant plan and prove them (ADR-110).

On AWS the migration task does both after migrating, from `role_passwords` in its own secret (the database is
private, so nothing outside the VPC can reach it). Anywhere the database is reachable, the admin commands do the same:

    python -m ruleledger.admin provision-roles --passwords-file ~/private/role-passwords.json
    python -m ruleledger.admin verify-roles --passwords-file ~/private/role-passwords.json --evidence ~/private/roles-evidence.json

Passwords map login role to password; each lane's runtime secret must carry the same value for its role. Nothing here
prints or stores a password; the evidence holds role names, check results and counts.
"""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import stat

from ruleledger import roles

CORE = {'rl_api_read': 'read', 'rl_api_answer': 'answer_api', 'rl_governance': 'governance', 'rl_ingestion': 'worker', 'rl_answer': 'worker'}
OPTIONAL = {'rl_release': 'release', 'rl_administration': 'administration', 'rl_scim': 'scim', 'rl_screening': 'screening'}


class ProvisioningRejected(ValueError):
    pass


def load_passwords(path: Path) -> dict:
    """Owner-only file of role name to password."""
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ProvisioningRejected(f'{path} must be readable by its owner only (chmod 600)')
    return validate(json.loads(path.read_text()))


def validate(data) -> dict:
    """The five core roles required; optional roles only by their known names; long, distinct passwords."""
    if not isinstance(data, dict):
        raise ProvisioningRejected('The passwords file must be a JSON object of role name to password')
    unknown = set(data) - set(CORE) - set(OPTIONAL)
    if unknown:
        raise ProvisioningRejected(f'Unknown roles: {", ".join(sorted(unknown))}')
    missing = set(CORE) - set(data)
    if missing:
        raise ProvisioningRejected(f'Missing core roles: {", ".join(sorted(missing))}')
    if any(not isinstance(v, str) or len(v) < 24 for v in data.values()):
        raise ProvisioningRejected('Every password must be at least 24 characters')
    if len(set(data.values())) != len(data):
        raise ProvisioningRejected('Every role needs its own password')
    return data


def _plan(passwords):
    return {name: kind for name, kind in {**CORE, **OPTIONAL}.items() if name in passwords}


def provision(conn, passwords: dict) -> list:
    """Create or reset each role to its plan in one transaction; returns what was provisioned (no secrets)."""
    done = []
    with conn.transaction():
        for name, kind in _plan(passwords).items():
            roles.apply(conn, name, kind, password=passwords[name])
            done.append({'role': name, 'kind': kind})
    return done


def verify_all(admin_url: str, passwords: dict, *, organization_id: str) -> dict:
    """Log in as every provisioned role on the same server and database; any failure raises with the role named."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    base = {k: v for k, v in conninfo_to_dict(admin_url).items() if k not in ('user', 'password', 'passfile')}
    results = [roles.verify(make_conninfo(**base, user=name, password=passwords[name]), kind, organization_id=organization_id)
               for name, kind in _plan(passwords).items()]
    return {'verified_at': datetime.now(UTC).isoformat(), 'organization_id': organization_id, 'host': base.get('host'),
            'database': base.get('dbname'), 'roles': results}


def write_evidence(evidence: dict, path: Path) -> None:
    path.write_text(json.dumps(evidence, indent=2) + '\n')
    os.chmod(path, 0o600)
