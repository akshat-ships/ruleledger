"""Explicit one-shot operator screening command; never run from a user request."""

import argparse
import os
from pathlib import Path
from threading import Event
import signal

from ruleledger.ingestion.clamav import ClamAVScanner
from ruleledger.ingestion.screening import screen_upload
from ruleledger.ingestion.screening_jobs import process_one
from ruleledger.worker import postgres_factory


TABLES=('quarantined_uploads','quarantine_scan_receipts','screening_jobs')
INSERT={'quarantine_scan_receipts':('organization_id','workspace_id','upload_id','id','content_sha256','scanner_id','scanner_version','verdict')}
UPDATE={'screening_jobs':('status','attempts','available_at','lease_token','lease_until')}


def check_screening_role(conn):
    role=conn.execute('SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=current_user').fetchone()
    if role is None or any(role):
        raise RuntimeError('Privileged screening role rejected')
    tables=conn.execute('SELECT tablename FROM pg_tables WHERE schemaname=current_schema()').fetchall()
    if not set(TABLES)<=set(t[0] for t in tables):
        raise RuntimeError('Screening schema unavailable')
    for (table,) in tables:
        if table in TABLES and not conn.execute('SELECT row_security_active(%s::regclass)',(table,)).fetchone()[0]:
            raise RuntimeError('Screening role must enforce row security')
        if conn.execute("SELECT has_table_privilege(%s,'DELETE,TRUNCATE')",(table,)).fetchone()[0]:
            raise RuntimeError('Screening role has excessive privileges')
        columns=conn.execute("""SELECT attname,has_column_privilege(attrelid,attnum,'INSERT'),has_column_privilege(attrelid,attnum,'UPDATE')
            FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped""",(table,)).fetchall()
        if {n for n,i,u in columns if i}!=set(INSERT.get(table,())) or {n for n,i,u in columns if u}!=set(UPDATE.get(table,())):
            raise RuntimeError('Screening role privileges do not match contract')
        if conn.execute("SELECT has_any_column_privilege(%s,'SELECT')",(table,)).fetchone()[0]!=(table in TABLES):
            raise RuntimeError('Screening role read scope does not match contract')


def run_queue(factory,organization,scanner_id,scanner,*,once=False,stop=None,object_store=None):
    stop=stop or Event()
    while not stop.is_set():
        try:
            with factory() as conn:
                check_screening_role(conn)
                worked=process_one(conn,organization,scanner_id=scanner_id,scanner=scanner,object_store=object_store)
            if once:
                return 0
            if not worked:
                stop.wait(2)
        except Exception:
            print('Screening queue unavailable',flush=True)
            if once:
                return 2
            stop.wait(10)
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser(description='Screen one quarantined upload using approved local ClamD')
    parser.add_argument('--workspace')
    parser.add_argument('--upload')
    parser.add_argument('--queue',choices=('once','loop'))
    args=parser.parse_args(argv)
    if (args.queue and (args.workspace or args.upload)) or (not args.queue and not (args.workspace and args.upload)):
        parser.error('Choose queue mode or one workspace/upload pair')
    try:
        if os.environ.get('RULELEDGER_SCREENING_ENABLED')!='1':
            raise RuntimeError('Screening disabled')
        organization=os.environ['RULELEDGER_ORGANIZATION_ID']
        url=Path(os.environ['RULELEDGER_SCREENING_DATABASE_URL_FILE']).read_text().strip()
        scanner=ClamAVScanner(os.environ['RULELEDGER_CLAMD_SOCKET'])
        if args.queue:
            stop=Event()
            for sig in (signal.SIGTERM,signal.SIGINT):
                signal.signal(sig,lambda *_:stop.set())
            return run_queue(postgres_factory(url,organization),organization,scanner.scanner_id,scanner,once=args.queue=='once',stop=stop)
        with postgres_factory(url,organization)() as conn:
            check_screening_role(conn)
            receipt=screen_upload(conn,organization_id=organization,workspace_id=args.workspace,upload_id=args.upload,
                                  scanner_id=scanner.scanner_id,scanner=scanner)
        print('Screening verdict:',receipt['verdict'])
        return 0 if receipt['verdict']=='clean' else 1
    except Exception:
        print('Screening unavailable')
        return 2


if __name__=='__main__':
    raise SystemExit(main())
