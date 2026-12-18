"""Erasure and retention (M8c gate: deletion removes derived data).

A unique canary phrase is planted in a source and everywhere its content flows; after the purge every text,
JSON and binary column of every table is scanned for it. The same is done for a person's own words.
"""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

try:
    import test_access_matrix as matrix
except ImportError:
    from tests import test_access_matrix as matrix

CANARY = 'ZEBRA-7731'
PERSONAL = 'Kiran Desai salary query 5551'


def canary_hits(db, phrase):
    """Every (table, column) in this schema whose text, JSON or bytes still contain the phrase."""
    columns = db.execute('''SELECT table_name,column_name,data_type FROM information_schema.columns
        WHERE table_schema=current_schema() AND data_type IN ('text','jsonb','bytea','ARRAY','character varying')''').fetchall()
    hits = []
    for table, column, kind in columns:
        expr = {'bytea': f"position(convert_to(%s,'UTF8') in {column})>0", 'ARRAY': f'array_to_string({column},chr(31)) LIKE %s'}.get(
            kind, f'{column}::text LIKE %s')
        value = phrase if kind == 'bytea' else f'%{phrase}%'
        if db.execute(f'SELECT 1 FROM {table} WHERE {expr} LIMIT 1', (value,)).fetchone():  # names come from the catalog
            hits.append(f'{table}.{column}')
    return hits


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class ErasureTests(matrix.AccessMatrixTests):
    """Builds on the access-matrix fixture: R1 cites the SOP, R2 cites the memo (which carries the canary)."""

    def setUp(self):
        statements = dict(matrix.STATEMENTS, R2=f'Northwind invoices ({CANARY}) have a price tolerance of 3% of line value.')
        patcher = patch.dict(matrix.STATEMENTS, statements)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    # The access-matrix tests are not repeated here.
    test_every_path_for_every_person = test_access_ends_on_every_path_after_it_is_revoked = None
    test_reviewer_loses_evidence_when_the_grant_ends = test_deprovisioning_in_entra_ends_access = None

    def plant(self):
        """Put the canary everywhere memo content naturally flows (foreign keys off only while planting)."""
        db, v2 = self.db, self.versions['R2']
        db.execute("SET session_replication_role = replica")
        try:
            db.execute("UPDATE revision_payloads SET payload=%s WHERE organization_id='a' AND source_id='memo'", (f'Memo text {CANARY}'.encode(),))
            db.execute("""INSERT INTO revision_payloads (organization_id,source_id,revision_id,media_type,payload) VALUES ('a','memo','r1','text/plain',%s)
                ON CONFLICT DO NOTHING""", (f'Memo text {CANARY}'.encode(),))
            db.execute("""INSERT INTO canonical_blocks (organization_id,source_id,revision_id,ordinal,kind,locator,content,section_path)
                VALUES ('a','memo','r1',1,'paragraph','line:1',%s,%s) ON CONFLICT DO NOTHING""", (f'Northwind tolerance {CANARY}', [f'Clients {CANARY}']))
            db.execute("UPDATE canonical_blocks SET content=%s,section_path=%s WHERE source_id='memo'", (f'Northwind tolerance {CANARY}', [f'Clients {CANARY}']))
            db.execute("""INSERT INTO revision_metadata (organization_id,source_id,revision_id,field,value,locator,confidence)
                VALUES ('a','memo','r1','title',%s,'line:0',0.9)""", (f'Memo {CANARY}',))
            db.execute("""INSERT INTO extraction_runs (organization_id,workspace_id,source_id,revision_id,id,model_id,prompt_version,input_digest)
                VALUES ('a','ap','memo','r1','run-1','m','p',repeat('c',64))""")
            db.execute("""INSERT INTO extraction_proposals (organization_id,workspace_id,id,run_id,source_id,revision_id,locator,kind,statement,quote)
                VALUES ('a','ap','prop-1','run-1','memo','r1','line:1','rule',%s,%s)""", (f'Rule {CANARY}', f'Quote {CANARY}'))
            db.execute("""INSERT INTO message_triage (organization_id,workspace_id,source_id,revision_id,unit,locators,label,method,model_id,prompt_version,reason,question)
                VALUES ('a','ap','memo','r1','line:1','{line:1}','question','model','m','p',%s,%s)""", (f'Asks about {CANARY}', f'What about {CANARY}?'))
            db.execute("""INSERT INTO document_edit_drafts (organization_id,workspace_id,publication_id,source_id,revision_id,locator,original_text,proposed_text,
                summary,problems,model_id,prompt_version) VALUES ('a','ap',%s,'sop','r1','line:1',%s,%s,%s,%s::jsonb,'m','p')""",
                       (self.changes['R2'], f'Old {CANARY}', f'New {CANARY}', f'Sum {CANARY}', json.dumps([f'p {CANARY}'])))
            db.execute("""INSERT INTO capability_calculations (organization_id,workspace_id,id,capability,calculator,principal_id,inputs,outcome,version_ids,valid_at,known_at)
                VALUES ('a','ap','calc-1','ap','price','ravi','{"invoice": 1}',%s::jsonb,%s,now(),now())""", (json.dumps({'limit': CANARY}), [v2]))
            db.execute("""INSERT INTO knowledge_findings (organization_id,workspace_id,id,kind,version_id,reason) VALUES ('a','ap','f-1','outdated_source',%s,%s)""",
                       (v2, f'Outdated {CANARY}'))
            db.execute("""INSERT INTO quarantined_uploads (organization_id,workspace_id,id,submitted_by,request_key,title,media_type,payload,content_sha256)
                VALUES ('a','ap','up-1','ravi','k','Expert reply','text/plain',%s,repeat('d',64))""", (f'Upload {CANARY}'.encode(),))
            db.execute("""INSERT INTO upload_parts (organization_id,workspace_id,upload_id,part_index,content_sha256,payload)
                VALUES ('a','ap','up-1',0,repeat('e',64),%s)""", (f'Part {CANARY}'.encode(),))
            db.execute("""INSERT INTO quarantine_releases (organization_id,workspace_id,upload_id,receipt_id,released_by,source_id,revision_id,reviewer_access)
                VALUES ('a','ap','up-1','rc-1','owner','memo','r1',false)""")
            db.execute("""INSERT INTO knowledge_submissions (organization_id,workspace_id,id,kind,author_id,title,payload,upload_id,status,decided_by,decided_at,rationale)
                VALUES ('a','ap','sub-1','know_how','priya',%s,%s::jsonb,'up-1','accepted','owner',now(),'Useful')""",
                       (f'Reply {CANARY}', json.dumps({'messages': [f'Yes {CANARY}']})))
        finally:
            db.execute("SET session_replication_role = origin")
        for person in ('ravi', 'owner'):
            self.answered_jobs(person)  # answers citing R2 (rule text in the stored card)

    def test_purging_a_source_removes_everything_derived_from_it(self):
        from ruleledger.persistence.answer_jobs import get_result
        from ruleledger.persistence.erasure import ErasureRejected, purge_source
        self.plant()
        self.assertGreater(len(canary_hits(self.db, CANARY)), 12)  # the scan can see it before
        self.assertEqual(self.probe('lookup', 'ravi'), {'R1', 'R2'})
        with self.assertRaises(ErasureRejected):  # irreversible: two different owners
            purge_source(self.db, organization_id='a', source_id='memo', requested_by='owner', approved_by='owner', reason='DPDP request')
        with self.assertRaises(ErasureRejected):
            purge_source(self.db, organization_id='a', source_id='memo', requested_by='owner', approved_by='ravi', reason='DPDP request')
        self.db.execute("UPDATE workspace_memberships SET role='owner' WHERE principal_id='priya'")
        result = purge_source(self.db, organization_id='a', source_id='memo', requested_by='owner', approved_by='priya',
                              reason='Client asked for the memo to be erased', reference='REQ-42')
        self.assertEqual(canary_hits(self.db, CANARY), [])  # nothing derived from the memo remains anywhere
        counts = result['counts']
        self.assertEqual((counts['rule_versions'], counts['embeddings'], counts['originals']), (1, 1, 1))
        self.assertGreaterEqual(counts['answers'], 1)
        # Every path: R2 is gone for everyone, R1 is untouched.
        for path in ('lookup', 'search', 'vector_search', 'hybrid_search', 'answer', 'teams_reply', 'agent_api'):
            self.assertEqual(self.probe(path, 'owner'), {'R1'}, path)
        r2_job = self.jobs['ravi']['R2']
        self.assertEqual(get_result(self.db, **self.scope, identity=self.who['ravi'], job_id=r2_job), {'status': 'purged'})
        # The rule is retired, not deleted; the tombstone records what and why without content.
        version = self.db.execute('SELECT statement,retracted_at IS NOT NULL,purged_at IS NOT NULL FROM claim_versions WHERE id=%s',
                                  (self.versions['R2'],)).fetchone()
        self.assertEqual(version, ('[removed]', True, True))
        tomb = self.db.execute('SELECT source_id,revision_ids,content_digests,requested_by,approved_by,reference FROM source_purges').fetchone()
        self.assertEqual(tomb[:2] + tomb[3:], ('memo', ['r1'], 'owner', 'priya', 'REQ-42'))
        self.assertEqual(tomb[2], ['b' * 64])
        self.assertEqual(self.db.execute("SELECT action FROM governance_audit WHERE action='source_purged'").fetchone(), ('source_purged',))
        self.assertTrue(self.db.execute("SELECT origin_uri LIKE 'purged:%%' FROM source_resources WHERE id='memo'").fetchone()[0])

    def test_object_store_versions_are_deleted_and_retried(self):
        from ruleledger.persistence.erasure import delete_objects, purge_source
        self.db.execute("UPDATE workspace_memberships SET role='owner' WHERE principal_id='priya'")
        self.db.execute("""INSERT INTO source_revisions VALUES ('a','memo','r9',repeat('f',64),now())""")
        self.db.execute("""INSERT INTO revision_payloads (organization_id,source_id,revision_id,media_type,object_bucket,object_key,object_version,object_size)
            VALUES ('a','memo','r9','application/pdf','evidence-bucket','a/memo/r9','v-123',100)""")
        purge_source(self.db, organization_id='a', source_id='memo', revision_ids=['r9'], requested_by='owner', approved_by='priya', reason='Erase')
        flaky = Mock()
        flaky.delete_version.side_effect = RuntimeError('S3 down')
        self.assertEqual(delete_objects(self.db, organization_id='a', deleter=flaky), {'deleted': 0, 'failed': 1})
        deleter = Mock()
        self.assertEqual(delete_objects(self.db, organization_id='a', deleter=deleter), {'deleted': 1, 'failed': 0})
        deleter.delete_version.assert_called_once_with(bucket='evidence-bucket', key='a/memo/r9', version='v-123')
        self.assertEqual(delete_objects(self.db, organization_id='a', deleter=deleter), {'deleted': 0, 'failed': 0})
        self.assertEqual(self.db.execute("SELECT object_key,purged_at IS NOT NULL FROM revision_payloads WHERE revision_id='r9'").fetchone(), (None, True))
        self.assertEqual(self.probe('lookup', 'ravi'), {'R1', 'R2'})  # purging only r9 leaves r1 and its rules alone

    def test_erasing_a_person_removes_what_they_said_and_their_details(self):
        from ruleledger.persistence import provisioning as prov
        from ruleledger.persistence.answer_jobs import list_jobs, record_feedback
        from ruleledger.persistence.erasure import erase_person
        tenant = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
        user = prov.create_user(self.db, organization_id='a', tenant_id=tenant, body={'userName': 'kiran.desai@contoso.example',
                                'externalId': '0f0f0f0f-1111-2222-3333-444444444444', 'displayName': PERSONAL, 'emails': [{'value': 'kiran.desai@contoso.example'}]})
        kiran = self.db.execute('SELECT principal_id FROM scim_users WHERE id=%s', (user['id'],)).fetchone()[0]
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','ap',%s,'employee',true) ON CONFLICT DO NOTHING", (kiran,))
        self.db.execute("""INSERT INTO answer_jobs (organization_id,workspace_id,id,principal_id,issuer,subject,request_key,question,valid_at,known_at,context,status,result,manifest)
            VALUES ('a','ap','job-k',%s,'x','y','k',%s,now(),now(),%s::jsonb,'answered','{"card":{}}','[]')""",
                        (kiran, f'Is {PERSONAL} covered?', json.dumps({'client': PERSONAL})))
        self.db.execute("""INSERT INTO knowledge_submissions (organization_id,workspace_id,id,kind,author_id,title,payload)
            VALUES ('a','ap','sub-k','know_how',%s,%s,%s::jsonb)""", (kiran, f'Note {PERSONAL}', json.dumps({'answers': {'habit': PERSONAL}})))
        self.db.execute("SET session_replication_role = replica")
        self.db.execute("""INSERT INTO capability_calculations (organization_id,workspace_id,id,capability,calculator,principal_id,inputs,outcome,version_ids,valid_at,known_at)
            VALUES ('a','ap','calc-k','ap','price',%s,%s::jsonb,'{}','{}',now(),now())""", (kiran, json.dumps({'vendor': PERSONAL})))
        self.db.execute("SET session_replication_role = origin")
        self.db.execute("UPDATE workspace_memberships SET role='owner' WHERE principal_id='priya'")
        self.assertGreater(len(canary_hits(self.db, PERSONAL)), 3)
        result = erase_person(self.db, organization_id='a', principal_id=kiran, requested_by='owner', approved_by='priya', reason='Data principal request')
        self.assertEqual(canary_hits(self.db, PERSONAL), [])
        self.assertEqual(canary_hits(self.db, 'kiran.desai@contoso.example'), [])  # e-mail and user name too
        self.assertEqual(result['counts']['questions'], 1)
        self.assertEqual(self.db.execute('SELECT active FROM principals WHERE id=%s', (kiran,)).fetchone(), (False,))
        self.assertEqual(self.db.execute("SELECT count(*) FROM identity_bindings WHERE principal_id=%s AND active", (kiran,)).fetchone(), (0,))
        actions = {r[0] for r in self.db.execute('SELECT action FROM identity_audit WHERE subject_id IN (%s,%s)', (kiran, user['id'])).fetchall()}
        self.assertTrue({'user_created', 'person_erased'} <= actions)  # the record that it happened stays
        # Provisioning the same person again starts afresh rather than reviving erased data.
        again = prov.create_user(self.db, organization_id='a', tenant_id=tenant, body={'userName': 'kiran.desai@contoso.example',
                                 'externalId': '0f0f0f0f-1111-2222-3333-444444444444'})
        self.assertNotEqual(again['id'], user['id'])
        _ = (list_jobs, record_feedback)

    def test_retention_removes_old_content_but_never_logs(self):
        from ruleledger.persistence.erasure import apply_retention, set_retention
        self.assertEqual(apply_retention(self.db, organization_id='a'), {'policy': None, 'unused_source_items': 0})  # nothing by time until set
        jobs = self.answered_jobs('ravi')
        self.db.execute("UPDATE answer_jobs SET created_at=now()-interval '400 days' WHERE id=%s", (jobs['R1'],))
        self.db.execute("UPDATE notifications SET created_at=now()-interval '400 days', status='sent', channel='email', settled_at=now() WHERE principal_id='ravi'")
        self.db.execute("SET session_replication_role = replica")
        self.db.execute("""INSERT INTO quarantined_uploads (organization_id,workspace_id,id,submitted_by,request_key,title,media_type,payload,content_sha256,submitted_at)
            VALUES ('a','ap','up-old','ravi','k2','Old','text/plain','rejected text',repeat('9',64),now()-interval '60 days')""")
        self.db.execute("""INSERT INTO quarantine_review_decisions (organization_id,workspace_id,upload_id,receipt_id,approved,rationale)
            VALUES ('a','ap','up-old','rc','false','Not ours')""")
        self.db.execute("SET session_replication_role = origin")
        audit_before = self.db.execute('SELECT count(*) FROM governance_audit').fetchone()[0]
        set_retention(self.db, organization_id='a', answer_days=365, notification_days=365, rejected_upload_days=30, actor='owner')
        counts = apply_retention(self.db, organization_id='a')['counts']
        self.assertEqual((counts['answers'], counts['rejected_uploads']), (1, 1))
        self.assertGreaterEqual(counts['notifications'], 1)
        status = dict(self.db.execute('SELECT id,status FROM answer_jobs WHERE id = ANY(%s)', ([jobs['R1'], jobs['R2']],)).fetchall())
        self.assertEqual((status[jobs['R1']], status[jobs['R2']]), ('purged', 'answered'))
        self.assertEqual(self.db.execute("SELECT payload FROM quarantined_uploads WHERE id='up-old'").fetchone(), (None,))
        self.assertEqual(self.db.execute('SELECT count(*) FROM governance_audit').fetchone()[0], audit_before)
        self.assertEqual(self.db.execute("SELECT count(*) FROM identity_audit WHERE action='retention_set'").fetchone(), (1,))
        from psycopg.errors import CheckViolation
        with self.assertRaises(CheckViolation):  # retention windows have floors
            set_retention(self.db, organization_id='a', answer_days=7, notification_days=365, rejected_upload_days=30, actor='owner')

    def test_audit_export_is_complete_and_tamper_evident(self):
        from ruleledger.persistence import audit_export
        from ruleledger.persistence.erasure import erase_person
        self.db.execute("UPDATE workspace_memberships SET role='owner' WHERE principal_id='priya'")
        erase_person(self.db, organization_id='a', principal_id='arjun', requested_by='owner', approved_by='priya', reason='Request')
        since, until = datetime.now(UTC) - timedelta(days=1), datetime.now(UTC) + timedelta(minutes=1)
        rows = audit_export.records(self.db, organization_id='a', since=since, until=until)
        streams = {r['stream'] for r in rows}
        self.assertTrue({'governance', 'identity', 'person_erasure'} <= streams)
        self.assertEqual(rows, sorted(rows, key=lambda r: (r['at'], r['stream'], r['id'])))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'audit.jsonl'
            manifest = audit_export.write(rows, path, organization_id='a', since=since, until=until)
            self.assertEqual(audit_export.verify(path), manifest['records'])
            lines = path.read_text().splitlines()
            edited = json.loads(lines[0])
            edited['record']['actor'] = 'someone-else'
            for tampered in (lines[:1] + lines[2:], [lines[1], lines[0]] + lines[2:], [json.dumps(edited)] + lines[1:], lines[:-1]):
                path.write_text('\n'.join(tampered) + '\n')
                with self.assertRaises(ValueError):
                    audit_export.verify(path)


if __name__ == '__main__':
    unittest.main()
