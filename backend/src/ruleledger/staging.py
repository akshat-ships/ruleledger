"""Isolated synthetic staging only. No cloud, Microsoft, or real model calls."""

from datetime import UTC,datetime,timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import sys

from ruleledger.ai.gateway import ModelReply
from ruleledger.ai.governance import Route
from ruleledger.ingestion.connector_contract import ChangePage,ResourceSnapshot
from ruleledger.worker import WorkerConfig,postgres_factory


ORG='synthetic-staging'
WORKSPACE='people-operations'
ISSUER='https://synthetic-staging.invalid'
AUDIENCE='ruleledger-staging'
RULE='Annual leave carry-forward is capped at 6 days.'
API_DIR=Path('/runtime/api')
WORKER_DIR=Path('/runtime/worker')
SCREENING_DIR=Path('/runtime/screening')


def _enabled():
    if os.environ.get('RULELEDGER_SYNTHETIC_STAGING')!='1':
        raise RuntimeError('Synthetic staging must be explicitly enabled')


def _write(directory,name,value):
    path=directory/name
    path.write_text(value)
    os.chmod(path,0o600)
    os.chown(path,10001,10001)


def _migrate(conn,root):
    conn.execute('''CREATE TABLE IF NOT EXISTS staging_migrations (name text PRIMARY KEY,digest text NOT NULL)''')
    for migration in sorted(root.glob('*.sql')):
        content=migration.read_text()
        digest=sha256(content.encode()).hexdigest()
        row=conn.execute('SELECT digest FROM staging_migrations WHERE name=%s',(migration.name,)).fetchone()
        if row:
            if row[0]!=digest:
                raise RuntimeError('Applied staging migration changed')
            continue
        with conn.transaction():
            conn.execute(content)
            conn.execute('INSERT INTO staging_migrations VALUES (%s,%s)',(migration.name,digest))


def _roles(conn):
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from ruleledger.api.database import (READ_TABLES,_REQUEST_COLUMNS,TEAMS_REPLY_COLUMNS,TEAMS_WORKER_COLUMNS,FEEDBACK_COLUMNS,FEEDBACK_UPDATE_COLUMNS,
        TEAMS_CONVERSATION_COLUMNS,TEAMS_CONVERSATION_UPDATE)
    from ruleledger.api.governance_database import TABLES,INSERT,UPDATE
    from ruleledger.api import release_database
    from ruleledger.ingestion import screening_cli
    def grant(role,action,tables,columns=None):
        cols=sql.SQL(' ({})').format(sql.SQL(',').join(map(sql.Identifier,columns))) if columns else sql.SQL('')
        conn.execute(sql.SQL('GRANT {}{} ON {} TO {}').format(sql.SQL(action),cols,sql.SQL(',').join(map(sql.Identifier,tables)),sql.Identifier(role)))
    def role(name):
        password=token_urlsafe(32)
        if not conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(name,)).fetchone():
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE').format(sql.Identifier(name)))
        conn.execute(sql.SQL('ALTER ROLE {} PASSWORD {}').format(sql.Identifier(name),sql.Literal(password)))
        conn.execute(sql.SQL('GRANT USAGE ON SCHEMA public TO {}').format(sql.Identifier(name)))
        return make_conninfo(host='db',dbname='ruleledger_staging',user=name,password=password)
    read='rl_staging_read'; answer='rl_staging_answer'; governance='rl_staging_governance'; worker='rl_staging_worker'
    release='rl_staging_release'
    screening='rl_staging_screening'
    scim='rl_staging_scim'
    urls={name:role(name) for name in (read,answer,governance,worker,release,screening,scim)}
    from ruleledger.api import scim_database
    grant(scim,'SELECT',scim_database.TABLES)
    for action,grants in (('INSERT',scim_database.INSERT),('UPDATE',scim_database.UPDATE)):
        for table,columns in grants.items():grant(scim,action,(table,),columns)
    grant(scim,'DELETE',scim_database.DELETE)
    conn.execute(sql.SQL('GRANT ruleledger_provisioning TO {}').format(sql.Identifier(scim)))
    grant(read,'SELECT',READ_TABLES)
    grant(answer,'SELECT',(*READ_TABLES,'answer_jobs'));grant(answer,'INSERT',('answer_jobs',),_REQUEST_COLUMNS)
    grant(answer,'SELECT',('teams_replies','answer_feedback'));grant(answer,'INSERT',('teams_replies',),TEAMS_REPLY_COLUMNS)
    grant(answer,'SELECT',('teams_conversations',));grant(answer,'INSERT',('teams_conversations',),TEAMS_CONVERSATION_COLUMNS)
    grant(answer,'UPDATE',('teams_conversations',),TEAMS_CONVERSATION_UPDATE)
    grant(answer,'INSERT',('answer_feedback',),FEEDBACK_COLUMNS);grant(answer,'UPDATE',('answer_feedback',),FEEDBACK_UPDATE_COLUMNS)
    grant(governance,'SELECT',TABLES)
    for action,grants in (('INSERT',INSERT),('UPDATE',UPDATE)):
        for table,columns in grants.items():grant(governance,action,(table,),columns)
    grant(release,'SELECT',release_database.TABLES)
    for action,grants in (('INSERT',release_database.INSERT),('UPDATE',release_database.UPDATE)):
        for table,columns in grants.items():grant(release,action,(table,),columns)
    grant(screening,'SELECT',screening_cli.TABLES)
    for action,grants in (('INSERT',screening_cli.INSERT),('UPDATE',screening_cli.UPDATE)):
        for table,columns in grants.items():grant(screening,action,(table,),columns)
    # Synthetic worker only. Provision its org fence for tables previously used only by trusted tests.
    worker_tables=('source_resources','source_revisions','workspace_sources','revision_payloads','ingestion_jobs','canonical_blocks',
        'extraction_runs','extraction_proposals','change_cases','extraction_jobs','connector_connections','connector_resources','connector_changes','connector_schedules',
        'revision_access_grants','inference_budgets','inference_usage','answer_jobs','claim_embeddings',
        'revision_metadata','source_version_proposals','knowledge_findings','capability_calculations','message_triage','notifications','change_fanout','document_edit_drafts','edit_draft_scans',
        'candidate_step_alerts','approval_links','extraction_drops')
    grant(worker,'SELECT',tuple(sorted(set(worker_tables)|set(READ_TABLES)|{'extraction_policies','source_authority','claim_catalog','workspace_capabilities','capability_bindings','entities','entity_aliases',
        'change_subscriptions','topic_policies','knowledge_topics','publications','claim_versions','version_evidence',
        'principal_contacts','notification_preferences','workspaces','candidates','approval_chains','approval_chain_steps',
        'approval_chain_members','candidate_chains','candidate_approval_votes','candidate_approval_delegations','external_approvers','source_audiences'})))
    # Answer citations name an upload by its title; the worker reads that column and the keys, never the content (ADR-109).
    grant(worker,'SELECT',('quarantined_uploads',),('organization_id','workspace_id','id','title'))
    grant(worker,'UPDATE',('candidate_step_alerts',),('delivered_at','delivered_to'))
    grant(worker,'UPDATE',('approval_links',),('revoked_at',))
    grant(worker,'UPDATE',('notification_preferences',),('last_digest_at',))
    grant(worker,'SELECT',('teams_replies','teams_conversations'));grant(worker,'UPDATE',('teams_replies',),TEAMS_WORKER_COLUMNS)
    # Connector grant persistence needs consent metadata, never credential references.
    grant(worker,'SELECT',('connector_activations',),('organization_id','connection_id','broker_registration_id'))
    grant(worker,'SELECT',('microsoft_employee_consents',),('organization_id','registration_id','subject','revoked_at','expires_at'))
    grant(worker,'INSERT',tuple(t for t in worker_tables if t!='inference_budgets'))
    grant(worker,'UPDATE',tuple(t for t in worker_tables if t not in ('claim_embeddings','inference_budgets')))
    for table in ('identity_bindings','principals','workspace_memberships','extraction_policies','inference_budgets'):
        grant(worker,'UPDATE',(table,),('organization_id',))
    for table in (*worker_tables,'extraction_policies'):
        conn.execute(sql.SQL('ALTER TABLE {} ENABLE ROW LEVEL SECURITY').format(sql.Identifier(table)))
        existing=conn.execute('SELECT 1 FROM pg_policies WHERE schemaname=\'public\' AND tablename=%s AND policyname=\'staging_worker_scope\'',(table,)).fetchone()
        if not existing:
            check=sql.SQL('false') if table=='extraction_policies' else sql.SQL("organization_id=current_setting('ruleledger.organization_id',true)")
            conn.execute(sql.SQL("CREATE POLICY staging_worker_scope ON {} TO {} USING (organization_id=current_setting('ruleledger.organization_id',true)) WITH CHECK ({})").format(sql.Identifier(table),sql.Identifier(worker),check))
    return urls


def bootstrap():
    _enabled()
    import psycopg
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
    import jwt
    from ruleledger.persistence.authorization import IdentityReference
    from ruleledger.persistence.connectors import create_connection
    from ruleledger.persistence.extraction_jobs import configure
    with psycopg.connect(host='db',dbname='ruleledger_staging',user='staging_admin',password=os.environ['RULELEDGER_STAGING_DB_PASSWORD'],autocommit=True) as conn:
        if conn.execute('SELECT current_database()').fetchone()[0]!='ruleledger_staging':
            raise RuntimeError('Refusing non-staging database')
        if conn.execute("SELECT to_regclass('public.staging_migrations')").fetchone()[0] is None and conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public'").fetchone()[0]:
            raise RuntimeError('Refusing existing non-staging schema')
        _migrate(conn,Path('/app/backend/migrations'))
        urls=_roles(conn)
        with conn.transaction():
            conn.execute('INSERT INTO organizations VALUES (%s,%s) ON CONFLICT DO NOTHING',(ORG,'Synthetic staging'))
            conn.execute('INSERT INTO workspaces VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',(ORG,WORKSPACE,'People Operations'))
            for principal,role_name in (('owner','owner'),('reviewer','reviewer'),('employee','employee')):
                conn.execute('INSERT INTO principals VALUES (%s,%s,true) ON CONFLICT DO NOTHING',(ORG,principal))
                conn.execute('INSERT INTO workspace_memberships VALUES (%s,%s,%s,%s,true) ON CONFLICT DO NOTHING',(ORG,WORKSPACE,principal,role_name))
                conn.execute('INSERT INTO identity_bindings VALUES (%s,%s,%s,%s,true) ON CONFLICT DO NOTHING',(ORG,ISSUER,principal,principal))
            conn.execute('INSERT INTO inference_budgets VALUES (%s,10000000,100) ON CONFLICT DO NOTHING',(ORG,))
            if not conn.execute('SELECT 1 FROM connector_connections WHERE organization_id=%s',(ORG,)).fetchone():
                create_connection(conn,organization_id=ORG,workspace_id=WORKSPACE,identity=IdentityReference(ISSUER,'owner'),provider='synthetic',collection_id='policies',identity_issuer=ISSUER)
                configure(conn,organization_id=ORG,workspace_id=WORKSPACE,identity=IdentityReference(ISSUER,'owner'),model_id='synthetic-extract',enabled=True)
        # Fictional screening fixture only, available solely in explicit synthetic staging.
        from ruleledger.persistence.quarantine import submit_upload
        submit_upload(conn,organization_id=ORG,workspace_id=WORKSPACE,identity=IdentityReference(ISSUER,'owner'),
            title='Synthetic release fixture',media_type='text/plain',content='Synthetic admission workflow only.',request_key='synthetic-release-fixture',authorized=True)
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    for directory in (API_DIR,WORKER_DIR,SCREENING_DIR):
        directory.mkdir(exist_ok=True,parents=True);os.chown(directory,10001,10001);os.chmod(directory,0o700)
    public=key.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo).decode()
    _write(API_DIR,'public.pem',public)
    _write(API_DIR,'database.json',json.dumps({k:urls[k] for k in ('rl_staging_read','rl_staging_answer','rl_staging_governance','rl_staging_release')}))
    _write(WORKER_DIR,'database.txt',urls['rl_staging_worker'])
    _write(SCREENING_DIR,'database.txt',urls['rl_staging_screening'])
    now=datetime.now(UTC)
    tokens={subject:jwt.encode(dict(iss=ISSUER,aud=AUDIENCE,sub=subject,iat=now,exp=now+timedelta(hours=8)),key,algorithm='RS256',headers={'typ':'at+jwt'}) for subject in ('owner','reviewer','employee')}
    _write(API_DIR,'tokens.json',json.dumps(tokens))


class SyntheticConnector:
    provider='synthetic'
    collection_id='policies'
    def refresh_resource(self,item_id):
        return ResourceSnapshot('leave','active','v1','text/plain',RULE.encode(),('owner','reviewer','employee'))
    def fetch_page(self,cursor):
        return ChangePage('synthetic-cursor',(self.refresh_resource('leave'),) if cursor is None else ())


class SyntheticEmbedding:
    model_id='synthetic-embedding'
    def embed_with_usage(self,text):
        return [1.0]+[0.0]*1023,10


class SyntheticModel:
    def __init__(self,stage):
        self.stage=stage;self.model_id='synthetic-'+stage
    def complete(self,system,document):
        data=json.loads(document)
        if self.stage=='extract':
            result=[dict(kind='rule',statement=RULE,locator='line:1',quote=RULE,effective_date_hint=None)]
        elif self.stage=='rerank':
            result=[c['id'] for c in data['claims'] if c['statement']==RULE][:1]
        elif self.stage=='generate':
            result=[{'text':RULE,'version_ids':[data['claims'][0]['id']]}] if data['claims'] else []
        else:
            result={'sentences':['supported'],'complete':True}
        return ModelReply(json.dumps(result),10,10)


def build_worker():
    _enabled()
    from ruleledger.ingestion.ocr import ocr_from_env
    models={'embedding':SyntheticEmbedding(),**{s:SyntheticModel(s) for s in ('rerank','generate','verify')}}
    routes={s:Route(m.model_id,1000,0 if s=='embedding' else 100,1,0 if s=='embedding' else 1) for s,m in models.items()}
    extraction=SyntheticModel('extract')
    return WorkerConfig(ORG,postgres_factory((WORKER_DIR/'database.txt').read_text(),ORG),lambda *_:SyntheticConnector(),
                        Route(extraction.model_id,1000,100,1,1),extraction,routes,models,ocr=ocr_from_env())


def create_staging_app():
    _enabled()
    from fastapi.staticfiles import StaticFiles
    from ruleledger.api.config import Settings
    from ruleledger.api.main import create_app
    from ruleledger.observability import configure_logging
    configure_logging()
    urls=json.loads((API_DIR/'database.json').read_text())
    app=create_app(Settings(ORG,ISSUER,AUDIENCE,(API_DIR/'public.pem').read_text(),urls['rl_staging_read'],answer_database_url=urls['rl_staging_answer'],
        governance_database_url=urls['rl_staging_governance'],release_database_url=urls['rl_staging_release'],enable_binary_uploads=True))
    app.mount('/',StaticFiles(directory='/app/frontend',html=True),name='frontend')
    return app


def run_synthetic_screening():
    _enabled()
    from ruleledger.ingestion.screening_cli import run_queue
    from ruleledger.ingestion.screening import ScreeningResult
    def fixture(payload):
        # Only the exact fictional fixture is accepted; this is NOT malware detection.
        verdict='clean' if payload==b'Synthetic admission workflow only.' else 'unavailable'
        return ScreeningResult(verdict,'synthetic-fixture')
    return run_queue(postgres_factory((SCREENING_DIR/'database.txt').read_text(),ORG),ORG,'clamav-local',fixture)


if __name__=='__main__':
    if sys.argv[1:]!=['bootstrap']:
        raise SystemExit('Explicit bootstrap command required')
    bootstrap()
