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


def database_url(config, name, role):
    from psycopg.conninfo import make_conninfo
    try:
        host = config['database_host']
        region = os.environ['AWS_REGION']
        if not re.fullmatch(r'[a-z0-9.-]+', host) or not host.endswith(f'.{region}.rds.amazonaws.com'):
            raise ValueError()
        password = config['passwords'][name]
        if not isinstance(password, str) or not password:
            raise ValueError()
        ca = config['rds_ca_pem']
        if not isinstance(ca, str) or len(ca) > 256000 or not ca.startswith('-----BEGIN CERTIFICATE-----'):
            raise ValueError()
        return make_conninfo(host=host, port=5432, dbname='ruleledger_staging', user=role,
                             password=password, sslmode='verify-full', sslrootcert=_ca_file(ca), connect_timeout=10)
    except (KeyError, TypeError, ValueError):
        raise RuntimeError('Invalid database configuration') from None


def create_app():
    from fastapi.staticfiles import StaticFiles
    from ruleledger.api.config import Settings,parse_admin_subjects
    from ruleledger.api.main import create_app as create_api
    from ruleledger.observability import configure_logging
    configure_logging()
    config = configuration('api')
    settings = Settings(config['organization_id'], config['issuer'], config['audience'], config['public_key'],
        database_url(config, 'read', 'rl_api_read'), database_url(config, 'answer', 'rl_api_answer'),
        database_url(config, 'governance', 'rl_governance'),
        connector_admin_subjects=parse_admin_subjects(config.get('connector_admin_subjects',[])))
    app = create_api(settings)
    app.mount('/', StaticFiles(directory='/app/frontend', html=True), name='frontend')
    return app


def build_worker():
    from ruleledger.ai.bedrock_runtime import BedrockPolicy, build_bedrock_worker
    from ruleledger.ingestion.evidence_objects import S3EvidenceStore
    from ruleledger.worker import postgres_factory
    import boto3
    from botocore.config import Config
    lane = os.environ.get('RULELEDGER_LANE')
    if lane not in ('ingestion', 'answer') or os.environ.get('RULELEDGER_LIVE_BEDROCK') != '1':
        raise RuntimeError('Live worker not approved')
    config = configuration(lane)
    policy = BedrockPolicy(config['bedrock_policy'])
    if (policy.organization_id != config['organization_id'] or policy.region != os.environ['AWS_REGION']
            or policy.account_id != os.environ['RULELEDGER_ACCOUNT_ID']
            or policy.role_name != f'ruleledger-staging-{lane}-task'):
        raise RuntimeError('Worker policy does not match deployment')
    url = database_url(config, lane, f'rl_{lane}')
    session = boto3.Session(region_name=policy.region)
    store = None
    if lane == 'ingestion':
        client = session.client('s3', config=Config(connect_timeout=5, read_timeout=30,
            retries={'mode':'standard','total_max_attempts':1}, ignore_configured_endpoint_urls=True))
        store = S3EvidenceStore(client, organization_id=policy.organization_id, bucket=os.environ['RULELEDGER_EVIDENCE_BUCKET'],
                                account_id=policy.account_id, region=policy.region, enabled=True)
    return build_bedrock_worker(policy, session=session, connection_factory=postgres_factory(url, policy.organization_id),
                                enabled=True, object_store=store)


def migrate():
    import psycopg
    from hashlib import sha256
    config = configuration('migration')
    with psycopg.connect(database_url(config, 'migration', 'staging_admin'), autocommit=True) as conn:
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
