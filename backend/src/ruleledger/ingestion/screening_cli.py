"""Explicit one-shot operator screening command; never run from a user request."""

import argparse
import os
from pathlib import Path

from ruleledger.ingestion.clamav import ClamAVScanner
from ruleledger.ingestion.screening import screen_upload
from ruleledger.worker import postgres_factory


def check_screening_role(conn):
    for table in ('quarantined_uploads','quarantine_scan_receipts'):
        if not conn.execute('SELECT row_security_active(%s::regclass)',(table,)).fetchone()[0]:
            raise RuntimeError('Screening role must enforce row security')
        if conn.execute("SELECT has_any_column_privilege(%s,'UPDATE') OR has_table_privilege(%s,'DELETE,TRUNCATE')",(table,table)).fetchone()[0]:
            raise RuntimeError('Screening role has excessive privileges')
    if conn.execute("SELECT has_any_column_privilege('quarantined_uploads','INSERT')").fetchone()[0]:
        raise RuntimeError('Screening role cannot submit uploads')


def main(argv=None):
    parser=argparse.ArgumentParser(description='Screen one quarantined upload using approved local ClamD')
    parser.add_argument('--workspace',required=True)
    parser.add_argument('--upload',required=True)
    args=parser.parse_args(argv)
    try:
        if os.environ.get('RULELEDGER_SCREENING_ENABLED')!='1':
            raise RuntimeError('Screening disabled')
        organization=os.environ['RULELEDGER_ORGANIZATION_ID']
        url=Path(os.environ['RULELEDGER_SCREENING_DATABASE_URL_FILE']).read_text().strip()
        scanner=ClamAVScanner(os.environ['RULELEDGER_CLAMD_SOCKET'])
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
