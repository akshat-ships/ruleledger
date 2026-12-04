"""A real local Ruleledger stack for drills: scratch database, least-privilege roles, API and worker processes.

Uses synthetic staging's migration runner and role grants, so each process connects with the same restricted
role it would have in staging. Requires a local PostgreSQL 16 with pgvector and an admin URL for a scratch
cluster. Never point it at a database with real data: it drops and recreates the database it is given.
"""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from ruleledger_drills.runtime import AUDIENCE, ISSUER, ORG, WORKSPACE

ROOT = Path(__file__).resolve().parents[3]
SUITE = ROOT / 'evaluation/suites/halden.json'
ROLE_KEYS = {'read': 'rl_staging_read', 'answer': 'rl_staging_answer', 'governance': 'rl_staging_governance',
             'release': 'rl_staging_release', 'worker': 'rl_staging_worker'}


def _url(admin_url, dbname):
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    info = conninfo_to_dict(admin_url)
    info['dbname'] = dbname
    return make_conninfo(**info)


def _host_of(admin_url):
    from psycopg.conninfo import conninfo_to_dict
    info = conninfo_to_dict(admin_url)
    return info.get('host', 'localhost'), info.get('port', '5432')


def create_database(admin_url, dbname):
    if not dbname.startswith('ruleledger_drill'):  # checked first: this drops the database
        raise ValueError('Drill databases must be named ruleledger_drill*')
    import psycopg
    from psycopg import sql
    with psycopg.connect(_url(admin_url, 'postgres'), autocommit=True) as conn:
        conn.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(dbname)))
        conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(dbname)))


def role_urls(admin_url, dbname, staging_urls):
    """Point the role URLs synthetic staging created at this host and database."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    host, port = _host_of(admin_url)
    out = {}
    for key, role in ROLE_KEYS.items():
        info = conninfo_to_dict(staging_urls[role])
        info.update(host=host, port=port, dbname=dbname)
        out[key] = make_conninfo(**info)
    return out


class Stack:
    """Bootstrap a database, then start and stop API and worker processes against it."""

    def __init__(self, admin_url, *, dbname='ruleledger_drill', port=8765, model_delay=0.0, employees=40):
        self.admin_url, self.dbname, self.port, self.model_delay = admin_url, dbname, port, model_delay
        self.dir = Path(tempfile.mkdtemp(prefix='ruleledger-drill-'))
        self.processes = {}
        self.employees = [f'emp{i:03d}' for i in range(employees)]
        self.suite = json.loads(SUITE.read_text())

    # ---------- bootstrap
    def bootstrap(self):
        import psycopg
        from ruleledger import staging
        create_database(self.admin_url, self.dbname)
        with psycopg.connect(_url(self.admin_url, self.dbname), autocommit=True) as conn:
            staging._migrate(conn, ROOT / 'backend/migrations')
            self.write_runtime(role_urls(self.admin_url, self.dbname, staging._roles(conn)))
            self.seed(conn)
        return self

    def write_runtime(self, urls):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        import jwt
        self.urls = urls
        (self.dir / 'database.json').write_text(json.dumps({k: urls[k] for k in ('read', 'answer', 'governance', 'release')}))
        (self.dir / 'worker.txt').write_text(urls['worker'])
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (self.dir / 'public.pem').write_text(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode())
        now = datetime.now(UTC)
        self.tokens = {p: jwt.encode(dict(iss=ISSUER, aud=AUDIENCE, sub=p, iat=now, exp=now + timedelta(hours=8)), key, algorithm='RS256',
                                     headers={'typ': 'at+jwt'}) for p in ('owner', 'rita', *self.employees)}
        for path in self.dir.iterdir():
            os.chmod(path, 0o600)

    def seed(self, conn):
        """People, sources and the Halden rules, published through governance."""
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.extraction_jobs import configure
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        who = lambda p: IdentityReference(ISSUER, p)
        conn.execute('INSERT INTO organizations VALUES (%s,%s)', (ORG, 'Halden Instruments (drill)'))
        conn.execute('INSERT INTO workspaces VALUES (%s,%s,%s)', (ORG, WORKSPACE, 'Operations'))
        conn.execute('INSERT INTO inference_budgets VALUES (%s,1000000000,10000)', (ORG,))
        for person, role in (('owner', 'owner'), ('rita', 'reviewer'), *((e, 'employee') for e in self.employees)):
            conn.execute('INSERT INTO principals VALUES (%s,%s,true)', (ORG, person))
            conn.execute('INSERT INTO workspace_memberships VALUES (%s,%s,%s,%s,true)', (ORG, WORKSPACE, person, role))
            conn.execute('INSERT INTO identity_bindings VALUES (%s,%s,%s,%s,true)', (ORG, ISSUER, person, person))
        readers = ('owner', 'rita', *self.employees)
        for source, spec in self.suite['sources'].items():
            conn.execute('INSERT INTO source_resources VALUES (%s,%s,%s)', (ORG, source, f'synthetic:{source}'))
            conn.execute('INSERT INTO workspace_sources VALUES (%s,%s,%s)', (ORG, WORKSPACE, source))
            for revision in spec['revisions']:
                conn.execute('INSERT INTO source_revisions VALUES (%s,%s,%s,repeat(%s,64),now())', (ORG, source, revision, 'e'))
                for person in readers:
                    conn.execute("INSERT INTO revision_access_grants VALUES (%s,%s,%s,%s,now()+interval '30 days',NULL)", (ORG, source, revision, person))
        latest = {}
        for item in self.suite['publish_order']:
            if item == 'MARKER':
                continue
            key, index = item
            rule, version = self.suite['rules'][key], self.suite['rules'][key]['versions'][index]
            if key not in latest:
                latest[key] = {'claim': register_catalog_claim(conn, organization_id=ORG, workspace_id=WORKSPACE, owner_id='owner',
                                                               topic=rule['topic'], label=rule['label'], applicability=rule.get('applicability', {}))}
            cid, scope = str(uuid4()), dict(organization_id=ORG, workspace_id=WORKSPACE)
            conn.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at,replaces_version_id)
                VALUES (%s,%s,%s,%s,%s,%s,'owner',now(),%s)""", (ORG, WORKSPACE, cid, latest[key]['claim'], version['statement'], version['valid_from'], latest[key].get('version')))
            conn.execute('INSERT INTO candidate_evidence VALUES (%s,%s,%s,%s,%s,%s)', (ORG, WORKSPACE, cid, version['source'], version['revision'], 'line:1'))
            assign_candidate(conn, **scope, identity=who('owner'), candidate_id=cid, reviewer_id='rita', rationale='Drill corpus')
            preview = preview_candidate(conn, **scope, identity=who('rita'), candidate_id=cid)
            decide_candidate(conn, **scope, identity=who('rita'), candidate_id=cid, decision_digest=preview['decision_digest'], approve=True, rationale='Drill corpus')
            latest[key]['version'] = conn.execute('SELECT v.id FROM publications p JOIN claim_versions v ON v.publication_id=p.id WHERE p.candidate_id=%s', (cid,)).fetchone()[0]
        configure(conn, organization_id=ORG, workspace_id=WORKSPACE, identity=who('owner'), model_id='drill-extract-v1', enabled=True)

    def add_documents(self, count, *, prefix='doc'):
        """Queue synthetic documents for the ingestion worker (parse, discover, extract)."""
        import psycopg
        from ruleledger.ingestion.intake import register_revision
        with psycopg.connect(self.urls['worker'], autocommit=True) as conn:
            conn.execute("SELECT set_config('ruleledger.organization_id',%s,false)", (ORG,))
            for i in range(count):
                body = '\n\n'.join([f'# Procedure {prefix}-{i}', 'Background paragraph about the process. ' * 30,
                                    f'Requests of type {prefix}-{i} must be approved by the team lead within 3 days.',
                                    'Further notes. ' * 40])
                register_revision(conn, organization_id=ORG, workspace_id=WORKSPACE, source_id=f'{prefix}-{i}', origin_uri=f'upload:{prefix}-{i}',
                                  revision_id='r1', media_type='text/markdown', payload=body.encode())
        with self.admin() as admin:  # what an upload release does: attach to the workspace, grant the owner
            for i in range(count):
                admin.execute('INSERT INTO workspace_sources VALUES (%s,%s,%s) ON CONFLICT DO NOTHING', (ORG, WORKSPACE, f'{prefix}-{i}'))
                admin.execute("INSERT INTO revision_access_grants VALUES (%s,%s,'r1','owner',now()+interval '30 days',NULL) ON CONFLICT DO NOTHING",
                              (ORG, f'{prefix}-{i}'))

    # ---------- processes
    def _env(self):
        paths = [str(ROOT / 'ops/drills'), str(ROOT / 'evaluation'), str(ROOT / 'backend/src')]
        return {**os.environ, 'RULELEDGER_DRILL': '1', 'RULELEDGER_DRILL_DIR': str(self.dir),
                'RULELEDGER_DRILL_MODEL_DELAY': str(self.model_delay), 'PYTHONPATH': os.pathsep.join(paths)}

    def start_api(self):
        log = open(self.dir / 'api.log', 'ab')
        self.processes['api'] = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'ruleledger_drills.runtime:create_app', '--factory',
                                                  '--host', '127.0.0.1', '--port', str(self.port), '--log-level', 'warning'],
                                                 env=self._env(), stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                urlopen(f'http://127.0.0.1:{self.port}/health/live', timeout=2).read(1)  # nosec B310 - fixed localhost URL
                return
            except OSError:
                time.sleep(0.2)
        raise RuntimeError('API did not start; see ' + str(self.dir / 'api.log'))

    def start_worker(self, name, lane):
        log = open(self.dir / f'{name}.log', 'ab')
        self.processes[name] = subprocess.Popen([sys.executable, '-m', 'ruleledger.worker', '--factory', 'ruleledger_drills.runtime:build_worker',
                                                 '--lane', lane, '--metrics-seconds', '10'], env=self._env(), stdout=log, stderr=subprocess.STDOUT)
        return self.processes[name]

    def stop(self, name, sig=signal.SIGTERM, timeout=60):
        process = self.processes.pop(name)
        process.send_signal(sig)
        try:
            return process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            return process.wait()

    def shutdown(self):
        for name in list(self.processes):
            self.stop(name)

    # ---------- HTTP
    def call(self, path, who, body=None, *, timeout=15):
        headers = {'Authorization': 'Bearer ' + self.tokens[who]}
        data = None
        if body is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(body).encode()
        request = Request(f'http://127.0.0.1:{self.port}/v1/workspaces/{WORKSPACE}{path}', headers=headers, data=data)
        try:
            with urlopen(request, timeout=timeout) as response:  # nosec B310 - fixed localhost URL in the drill client
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, None

    def log_lines(self):
        """Every JSON line the API and workers wrote, with the file it came from."""
        out = []
        for path in sorted(self.dir.glob('*.log')):
            for line in path.read_text(errors='ignore').splitlines():
                try:
                    out.append((path.stem, json.loads(line), line))
                except ValueError:
                    out.append((path.stem, None, line))
        return out

    def admin(self):
        import psycopg
        return psycopg.connect(_url(self.admin_url, self.dbname), autocommit=True)
