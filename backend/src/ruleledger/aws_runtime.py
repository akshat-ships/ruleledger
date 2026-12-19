"""Fail-closed ECS entry points; synthetic staging is deliberately separate."""

import atexit
import json
import os
from pathlib import Path
import re
import shutil
import tempfile


def configuration(lane):
    if os.environ.get('RULELEDGER_AWS_RUNTIME') != '1' or os.environ.get('RULELEDGER_LANE') != lane:
        raise RuntimeError('AWS runtime not approved for this lane')
    try:
        config = json.loads(os.environ.pop('RULELEDGER_RUNTIME_SECRET'))
        if not isinstance(config, dict) or config['organization_id'] != os.environ['RULELEDGER_ORGANIZATION_ID']:
            raise ValueError()
        if config['database_host'] != os.environ['RULELEDGER_DATABASE_HOST']:
            raise ValueError()
        return config
    except (KeyError, ValueError, TypeError):
        raise RuntimeError('Invalid runtime configuration') from None


_CA_FILES = {}


def _ca_file(ca):
    """One private CA file per process and certificate, reused by every role and removed at exit."""
    path = _CA_FILES.get(ca)
    if path is None:
        directory = tempfile.mkdtemp(prefix='ruleledger-ca-')
        path = os.path.join(directory, 'rds-ca.pem')
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
            file.write(ca)
        atexit.register(shutil.rmtree, directory, True)
        _CA_FILES[ca] = path
    return path


def database_url(config, name, role, *, password=None):
    from psycopg.conninfo import make_conninfo
    try:
        host = config['database_host']
        region = os.environ['AWS_REGION']
        if not re.fullmatch(r'[a-z0-9.-]+', host) or not host.endswith(f'.{region}.rds.amazonaws.com'):
            raise ValueError()
        password = config['passwords'][name] if password is None else password
        if not isinstance(password, str) or not password:
            raise ValueError()
        ca = config['rds_ca_pem']
        if not isinstance(ca, str) or len(ca) > 256000 or not ca.startswith('-----BEGIN CERTIFICATE-----'):
            raise ValueError()
        return make_conninfo(host=host, port=5432, dbname='ruleledger_staging', user=role,
                             password=password, sslmode='verify-full', sslrootcert=_ca_file(ca), connect_timeout=10)
    except (KeyError, TypeError, ValueError):
        raise RuntimeError('Invalid database configuration') from None


# Optional API roles (ADR-109): each feature is on only when its role's password is in the API secret, so a
# deployment that has not provisioned a role keeps that feature off instead of borrowing another role.
OPTIONAL_API_ROLES = {'release': 'rl_release', 'administration': 'rl_administration', 'scim': 'rl_scim'}


def api_settings(config):
    """The API's settings from its runtime secret. Sign-in is Entra when `entra_tenant_id` is set, else pinned key."""
    from ruleledger.api.config import Settings, parse_admin_subjects
    passwords = config.get('passwords')
    if not isinstance(passwords, dict):
        raise RuntimeError('Invalid database configuration')
    optional = {name: database_url(config, name, role) if name in passwords else None for name, role in OPTIONAL_API_ROLES.items()}
    return Settings(config['organization_id'], config['issuer'], config['audience'], config.get('public_key', ''),
        database_url(config, 'read', 'rl_api_read'), database_url(config, 'answer', 'rl_api_answer'),
        database_url(config, 'governance', 'rl_governance'), optional['release'],
        enable_binary_uploads=optional['release'] is not None,
        connector_admin_subjects=parse_admin_subjects(config.get('connector_admin_subjects', [])),
        public_url=config.get('public_url'), entra_tenant_id=config.get('entra_tenant_id'), entra_scope=config.get('entra_scope'),
        scim_token_sha256=config.get('scim_token_sha256') if optional['scim'] else None, scim_database_url=optional['scim'],
        administration_database_url=optional['administration'],
        directory_client_id=config.get('directory_client_id') if optional['scim'] else None,
        directory_client_secret=config.get('directory_client_secret') if optional['scim'] else None,
        directory_sync_minutes=int(config.get('directory_sync_minutes', 0)) if optional['scim'] else 0,
        **_teams_settings(config.get('teams')))


def _teams(teams):
    """The Teams bot's part of a lane's secret (ADR-119), or None when the bot is off. Fails closed on a partial one."""
    if teams is None:
        return None
    if not isinstance(teams, dict) or not all(isinstance(teams.get(k), str) and teams[k] for k in ('bot_app_id', 'tenant_id', 'bot_secret')) \
            or not isinstance(teams.get('service_hosts'), list):
        raise RuntimeError('Invalid Teams configuration')
    return teams


def _teams_settings(teams):
    teams = _teams(teams)
    if teams is None:
        return {}
    return dict(teams_bot_app_id=teams['bot_app_id'], teams_tenant_id=teams['tenant_id'], teams_workspace_id=teams.get('workspace_id'),
                teams_service_hosts=tuple(teams['service_hosts']))


def create_app():
    """The API only; the web app (web/) runs as its own service and calls this one (ADR-109)."""
    from ruleledger.api.main import create_app as create_api
    from ruleledger.observability import configure_logging
    configure_logging()
    config = configuration('api')
    settings = api_settings(config)
    binding = None
    teams = _teams(config.get('teams'))
    if teams is not None:
        from ruleledger.api.teams import build_teams_binding
        secret = teams['bot_secret']
        binding = build_teams_binding(settings, secret_provider=lambda: secret)
    return create_api(settings, start_directory_schedule=True, teams_binding=binding)


def run_screening():
    """Screening lane: scans quarantined uploads with the ClamAV daemon beside it (shared socket), as `rl_screening`."""
    import signal
    from threading import Event
    from ruleledger.ingestion.clamav import ClamAVScanner
    from ruleledger.ingestion.screening_cli import run_queue
    from ruleledger.observability import configure_logging
    from ruleledger.worker import postgres_factory
    configure_logging()
    config = configuration('screening')
    url = database_url(config, 'screening', 'rl_screening')
    scanner = ClamAVScanner(os.environ['RULELEDGER_CLAMD_SOCKET'])
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    return run_queue(postgres_factory(url, config['organization_id']), config['organization_id'], scanner.scanner_id, scanner, stop=stop)


def build_worker():
    """Ingestion or answer worker on the deployment's one model provider: Bedrock, or Microsoft Foundry (ADR-127).

    The provider comes from the task's environment (set by Terraform) and must match the lane's secret, which carries
    exactly one policy. There is no fallback between providers.
    """
    from ruleledger.ingestion.evidence_objects import S3EvidenceStore
    from ruleledger.worker import postgres_factory
    import boto3
    from botocore.config import Config
    lane = os.environ.get('RULELEDGER_LANE')
    if lane not in ('ingestion', 'answer') or os.environ.get('RULELEDGER_LIVE_BEDROCK') != '1':
        raise RuntimeError('Live worker not approved')
    config = configuration(lane)
    provider = os.environ.get('RULELEDGER_MODEL_PROVIDER', 'bedrock')
    policy_key = {'bedrock': 'bedrock_policy', 'foundry': 'foundry_policy'}.get(provider)
    if policy_key is None or policy_key not in config or ({'bedrock_policy', 'foundry_policy'} - {policy_key}) & set(config):
        raise RuntimeError('Worker model provider does not match its secret')
    region = os.environ['AWS_REGION']
    if provider == 'bedrock':
        from ruleledger.ai.bedrock_runtime import BedrockPolicy
        policy = BedrockPolicy(config['bedrock_policy'])
        if (policy.organization_id != config['organization_id'] or policy.region != region
                or policy.account_id != os.environ['RULELEDGER_ACCOUNT_ID']
                or policy.role_name != f'ruleledger-staging-{lane}-task'):
            raise RuntimeError('Worker policy does not match deployment')
    else:
        from ruleledger.ai.foundry_runtime import FoundryPolicy
        policy = FoundryPolicy(config['foundry_policy'])
        if policy.organization_id != config['organization_id'] or not isinstance(config.get('foundry_api_key'), str):
            raise RuntimeError('Worker policy does not match deployment')
    url = database_url(config, lane, f'rl_{lane}')
    session = boto3.Session(region_name=region)
    store = None
    if lane == 'ingestion':
        client = session.client('s3', config=Config(connect_timeout=5, read_timeout=30,
            retries={'mode':'standard','total_max_attempts':1}, ignore_configured_endpoint_urls=True))
        store = S3EvidenceStore(client, organization_id=config['organization_id'], bucket=os.environ['RULELEDGER_EVIDENCE_BUCKET'],
                                account_id=os.environ['RULELEDGER_ACCOUNT_ID'], region=region, enabled=True)
    if provider == 'bedrock':
        from ruleledger.ai.bedrock_runtime import build_bedrock_worker
        worker = build_bedrock_worker(policy, session=session, connection_factory=postgres_factory(url, policy.organization_id),
                                      enabled=True, object_store=store)
    else:
        from ruleledger.ai.foundry_runtime import build_foundry_worker
        worker = build_foundry_worker(policy, api_key=config['foundry_api_key'], enabled=True, object_store=store,
                                      connection_factory=postgres_factory(url, policy.organization_id))
    return with_teams(worker, config.get('teams')) if lane == 'answer' else worker


def with_teams(worker, teams):
    """The answer worker sends Teams replies and, if meetings are on, reads ended meetings' transcripts (ADR-118, ADR-119)."""
    import dataclasses
    from ruleledger.ingestion.teams_bot import bot_client
    teams = _teams(teams)
    if teams is None:
        return worker
    secret = teams['bot_secret']
    client = bot_client(app_id=teams['bot_app_id'], tenant_id=teams['tenant_id'], secret_provider=lambda: secret,
                        allowed_hosts=tuple(teams['service_hosts']))
    reader = None
    if teams.get('meetings') is True:
        from ruleledger.ingestion.teams_meetings import meeting_reader
        reader = meeting_reader(bot_client=client, app_id=teams['bot_app_id'], tenant_id=teams['tenant_id'], secret_provider=lambda: secret)
    return dataclasses.replace(worker, teams_client=client, teams_answer_detail=teams.get('answer_detail'), app_url=teams.get('app_url'),
                               teams_tenant_id=teams['tenant_id'], meeting_reader=reader)


def migrate():
    """Apply release migrations, set up the first tenant, then provision and verify every login role (ADR-110, ADR-111).

    The administrator password is RDS's own managed secret, injected by ECS at launch, so its rotation never breaks a
    release.
    """
    from hashlib import sha256
    from ruleledger import role_provisioning, tenant_setup
    config = configuration('migration')
    admin_password = os.environ.pop('RULELEDGER_DATABASE_ADMIN_PASSWORD', '')
    try:
        role_passwords = role_provisioning.validate(config.get('role_passwords'))
        tenant = tenant_setup.validate(config.get('tenant'))
    except (role_provisioning.ProvisioningRejected, tenant_setup.TenantRejected) as exc:
        raise RuntimeError(f'Invalid migration secret: {exc}') from None
    if not admin_password:
        raise RuntimeError('RDS administrator password not injected')
    import psycopg
    url = database_url(config, 'migration', 'staging_admin', password=admin_password)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute('SELECT pg_advisory_lock(863455019)')
        if conn.execute("SELECT to_regclass('public.release_migrations')").fetchone()[0] is None:
            if conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public'").fetchone()[0]:
                raise RuntimeError('Refusing untracked database schema')
            conn.execute('CREATE TABLE release_migrations (name text PRIMARY KEY, digest text NOT NULL)')
        files = {p.name: p.read_text() for p in Path('/app/backend/migrations').glob('*.sql')}
        if not files:
            raise RuntimeError('No release migrations found')
        recorded = dict(conn.execute('SELECT name,digest FROM release_migrations').fetchall())
        if any(name not in files or sha256(files[name].encode()).hexdigest() != digest for name, digest in recorded.items()):
            raise RuntimeError('Migration history does not match release')
        for name, content in sorted(files.items()):
            if name not in recorded:
                with conn.transaction():
                    conn.execute(content)
                    conn.execute('INSERT INTO release_migrations VALUES (%s,%s)', (name, sha256(content.encode()).hexdigest()))
        # Tenant and roles after the tables they need; still under the release lock so two runs cannot interleave.
        created = tenant_setup.ensure(conn, tenant, organization_id=config['organization_id'])
        role_provisioning.provision(conn, role_passwords)
    evidence = role_provisioning.verify_all(url, role_passwords, organization_id=config['organization_id'])
    print(json.dumps({'tenant_created': created, **evidence}), flush=True)
