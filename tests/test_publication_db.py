"""Opt-in tests against a dedicated, empty disposable PostgreSQL database.

Do not set RULELEDGER_TEST_DATABASE_URL to any existing application database.
The test uses a fresh temporary schema inside the dedicated test database.
"""

import os
from pathlib import Path
import unittest
from uuid import uuid4

from ruleledger.persistence.publication import PublicationRejected, publish_candidate, review_candidate


@unittest.skipUnless(os.environ.get("RULELEDGER_TEST_DATABASE_URL"), "isolated PostgreSQL not configured")
class PublicationTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql

        self.db = psycopg.connect(os.environ["RULELEDGER_TEST_DATABASE_URL"], autocommit=True)
        self.schema = "ruleledger_test_" + uuid4().hex
        self.addCleanup(self.db.close)
        self.db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.db.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema)))
        self.db.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(self.schema)))
        migrations = Path(__file__).resolve().parents[1] / "backend/migrations"
        for migration in sorted(migrations.glob("*.sql")):
            self.db.execute(migration.read_text())
        self.db.execute("INSERT INTO organizations VALUES ('a','A'),('b','B')")
        self.db.execute("INSERT INTO workspaces VALUES ('a','admissions','Admissions'),('a','finance','Finance'),('b','admissions','Admissions')")
        self.db.execute("INSERT INTO principals VALUES ('a','submitter',true),('a','owner',true),('a','employee',true),('b','owner',true)")
        self.db.execute("INSERT INTO workspace_memberships VALUES ('a','admissions','owner','owner',true),('a','admissions','employee','employee',true),('a','admissions','submitter','reviewer',true),('a','finance','owner','owner',true),('b','admissions','owner','owner',true)")
        self.db.execute("INSERT INTO source_resources VALUES ('a','policy','synthetic:policy'),('b','policy','synthetic:other')")
        self.db.execute("INSERT INTO source_revisions VALUES ('a','policy','v1',repeat('a',64),now()),('b','policy','v2',repeat('b',64),now())")
        self.db.execute("INSERT INTO workspace_sources VALUES ('a','admissions','policy')")
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','staff','employee',true),('b','https://identity.example','other','owner',true)")
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','policy','v1','owner',now()+interval '1 day',NULL),('a','policy','v1','employee',now()+interval '1 day',NULL)")
        self.db.execute("INSERT INTO claims VALUES ('a','admissions','deadline','{}')")
        self._candidate('c1')

    def _candidate(self, candidate_id, evidence=True):
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,valid_to,submitted_by,submitted_at) VALUES ('a','admissions',%s,'deadline','deadline is November 30',
                        '2026-11-01T00:00:00Z',NULL,'submitter',now())""", (candidate_id,))
        if evidence:
            self.db.execute("INSERT INTO candidate_evidence VALUES ('a','admissions',%s,'policy','v1','section 2')", (candidate_id,))

    def test_source_inventory_filters_workspace_and_current_access(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.source_inventory import list_revisions
        from ruleledger.ingestion.intake import register_revision
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        owner=IdentityReference('https://identity.example','owner')
        for revision in ('v2','v3','v4'):
            register_revision(self.db,organization_id='a',workspace_id='admissions',source_id='policy',origin_uri='synthetic:policy',revision_id=revision,media_type='text/plain',payload=revision.encode())
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','policy','v2','owner',now()+interval '1 day',NULL),('a','policy','v3','owner',now()-interval '1 day',NULL),('a','policy','v4','owner',now()+interval '1 day',now())")
        def inventory(**kwargs):
            return list_revisions(self.db,organization_id='a',workspace_id='admissions',identity=owner,**kwargs)
        first=inventory(limit=1)
        self.assertEqual(first['revisions'][0]['revision_id'],'v2')
        self.assertEqual(first['revisions'][0]['parse_status'],'queued')
        self.assertEqual(first['next_offset'],1)
        second=inventory(limit=1,offset=1)
        self.assertEqual(second['revisions'][0]['revision_id'],'v1')
        self.assertIsNone(second['next_offset'])
        self.assertEqual(list_revisions(self.db,organization_id='a',workspace_id='finance',identity=owner)['revisions'],[])
        with self.assertRaises(PublicationRejected):
            list_revisions(self.db,organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'))

    def test_microsoft_onboarding_is_owner_scoped_and_does_not_activate(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connector_onboarding import request_microsoft_drive,list_microsoft_requests
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        request=dict(collection_id='b!synthetic-drive',authorized=True)
        result=request_microsoft_drive(self.db,**scope,**request)
        self.assertEqual(result,request_microsoft_drive(self.db,**scope,**request))
        self.assertEqual(result['status'],'awaiting_admin_validation')
        self.assertEqual(len(list_microsoft_requests(self.db,**scope)),1)
        self.assertEqual(list_microsoft_requests(self.db,**dict(scope,workspace_id='finance')),[])
        with self.assertRaises(PublicationRejected):
            request_microsoft_drive(self.db,**dict(scope,identity=IdentityReference('https://identity.example','staff')),**request)
        with self.assertRaises(ValueError):
            request_microsoft_drive(self.db,**scope,collection_id='https://example.com',authorized=True)
        with self.assertRaises(ValueError):
            request_microsoft_drive(self.db,**scope,collection_id='another',authorized=False)
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_connections').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_schedules').fetchone()[0],0)

    def test_microsoft_admin_review_is_independent_and_never_activates(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connector_onboarding import request_microsoft_drive,list_microsoft_requests,list_admin_reviews,decide_admin_review
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        request=request_microsoft_drive(self.db,**scope,collection_id='b!synthetic',authorized=True)
        admin=dict(scope,identity=IdentityReference('https://identity.example','reviewer'),admin_subjects=('reviewer','owner'),admin_issuer='https://identity.example')
        decision=dict(request_id=request['request_id'],approved=True,consent_verified=True,collection_verified=True,identity_mapping_verified=True)
        self.assertEqual(len(list_admin_reviews(self.db,**admin)['requests']),1)
        self.assertEqual(list_admin_reviews(self.db,**dict(admin,identity=scope['identity']))['requests'],[])
        for overrides in ({'admin_subjects':()},{'admin_issuer':'https://other.example'},{'identity':scope['identity']},{'workspace_id':'finance'},{'organization_id':'b'}):
            with self.assertRaises(PublicationRejected):
                decide_admin_review(self.db,**dict(admin,**overrides),**decision)
        with self.assertRaises(ValueError):
            decide_admin_review(self.db,**admin,**dict(decision,consent_verified=False))
        result=decide_admin_review(self.db,**admin,**decision)
        self.assertEqual(result['status'],'awaiting_broker_validation')
        self.assertEqual(result,decide_admin_review(self.db,**admin,**decision))
        with self.assertRaises(PublicationRejected):
            decide_admin_review(self.db,**admin,**dict(decision,approved=False))
        self.assertEqual(list_microsoft_requests(self.db,**scope)[0]['status'],'awaiting_broker_validation')
        self.assertEqual(list_admin_reviews(self.db,**admin)['requests'],[])
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_connections').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_schedules').fetchone()[0],0)

    def test_microsoft_activation_requires_bound_current_broker_proof(self):
        from dataclasses import replace
        from datetime import datetime, timedelta, timezone
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        from ruleledger.ingestion.microsoft_access import ApprovedEmployee
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connector_activation import ActivationProof, activate
        from ruleledger.persistence.connector_onboarding import request_microsoft_drive, decide_admin_review
        from ruleledger.persistence.connectors import disconnect
        from ruleledger.persistence.microsoft_consent import Registration, ConsentReceipt, register, record_consent

        issuer='https://identity.example'
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        scope=dict(organization_id='a',workspace_id='admissions')
        owner=IdentityReference(issuer,'owner')
        collection='b!activation-test'
        request=request_microsoft_drive(self.db,**scope,identity=owner,collection_id=collection,authorized=True)
        args=dict(scope,request_id=request['request_id'],admin_subjects=('reviewer',),enabled=True)
        proof=ActivationProof(**scope,request_id=request['request_id'],collection_id=collection,
            tenant_id=str(uuid4()),broker_registration_id=str(uuid4()),identity_issuer=issuer,
            employees=(ApprovedEmployee('staff',str(uuid4())),),verified_at=datetime.now(timezone.utc))
        def verify(*values):
            self.assertEqual(values,('a','admissions',request['request_id'],collection))
            return proof
        def check_empty():
            for table in ('connector_connections','connector_schedules','connector_activations'):
                self.assertEqual(self.db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
        with self.assertRaises(ConnectorRejected):
            activate(self.db,**args,verify=lambda *a: self.fail('Unapproved request called broker'))
        decide_admin_review(self.db,**scope,identity=IdentityReference(issuer,'reviewer'),
            admin_subjects=('reviewer',),admin_issuer=issuer,request_id=request['request_id'],
            approved=True,consent_verified=True,collection_verified=True,identity_mapping_verified=True)
        with self.assertRaises(ConnectorRejected):
            activate(self.db,**args,verify=verify)
        check_empty()
        reg=Registration(**scope,request_id=proof.request_id,registration_id=proof.broker_registration_id,
                         collection_id=collection,tenant_id=proof.tenant_id,identity_issuer=issuer)
        register(self.db,reg,enabled=True)
        record_consent(self.db,ConsentReceipt(reg,proof.employees[0],str(uuid4()),datetime.now(timezone.utc)+timedelta(minutes=5)),enabled=True)
        for bad in (None,replace(proof,collection_id='another'),replace(proof,organization_id='b'),
                    replace(proof,verified_at=proof.verified_at-timedelta(minutes=6)),
                    replace(proof,employees=(ApprovedEmployee('unknown',str(uuid4())),))):
            with self.assertRaises(ConnectorRejected):
                activate(self.db,**args,verify=lambda *a: bad)
            check_empty()
        with self.assertRaises(ConnectorRejected):
            activate(self.db,**dict(args,admin_subjects=('wrong-reviewer',)),verify=verify)
        self.db.execute("UPDATE workspace_memberships SET active=false WHERE organization_id='a' AND workspace_id='admissions' AND principal_id='submitter'")
        with self.assertRaises(ConnectorRejected):
            activate(self.db,**args,verify=verify)
        self.db.execute("UPDATE workspace_memberships SET active=true WHERE organization_id='a' AND workspace_id='admissions' AND principal_id='submitter'")
        check_empty()
        cid=activate(self.db,**args,verify=verify)
        from ruleledger.persistence.connector_onboarding import list_microsoft_requests
        listing=list_microsoft_requests(self.db,**scope,identity=owner)
        self.assertEqual((listing[0]['connection_id'],listing[0]['status']),(cid,'active'))
        self.assertEqual(request_microsoft_drive(self.db,**scope,identity=owner,collection_id=collection,authorized=True)['status'],'active')
        self.assertEqual(cid,activate(self.db,**args,verify=verify))
        for table in ('connector_connections','connector_schedules','connector_activations'):
            self.assertEqual(self.db.execute('SELECT count(*) FROM '+table).fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM revision_access_grants').fetchone()[0],2)
        with self.assertRaises(ConnectorRejected):
            activate(self.db,**args,verify=lambda *a: replace(proof,tenant_id=str(uuid4())))
        disconnect(self.db,**scope,identity=owner,connection_id=cid)
        self.assertEqual(list_microsoft_requests(self.db,**scope,identity=owner)[0]['status'],'disconnected')
        with self.assertRaises(ConnectorRejected):
            activate(self.db,**args,verify=verify)

    def test_microsoft_consent_lifecycle_and_connection_fence(self):
        from contextlib import nullcontext
        from dataclasses import replace
        from datetime import datetime, timedelta, timezone
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        from ruleledger.ingestion.microsoft_access import ApprovedEmployee, DelegatedCredential
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connector_activation import ActivationProof, activate
        from ruleledger.persistence.connector_onboarding import request_microsoft_drive, decide_admin_review
        from ruleledger.persistence.microsoft_consent import Registration, ConsentReceipt, ConsentBroker, register, record_consent, revoke_consent
        from ruleledger.ingestion.microsoft_runtime import MicrosoftAdapterFactory
        from types import SimpleNamespace

        tenant_id=str(uuid4())
        issuer=f'https://login.microsoftonline.com/{tenant_id}/v2.0'
        self.db.execute("INSERT INTO identity_bindings VALUES ('a',%s,'owner','owner',true),('a',%s,'reviewer','submitter',true),('a',%s,'staff','employee',true)",(issuer,issuer,issuer))
        scope=dict(organization_id='a',workspace_id='admissions')
        request=request_microsoft_drive(self.db,**scope,identity=IdentityReference(issuer,'owner'),collection_id='consent-drive',authorized=True)
        reg=Registration(**scope,request_id=request['request_id'],registration_id=str(uuid4()),collection_id='consent-drive',tenant_id=tenant_id,identity_issuer=issuer)
        employee=ApprovedEmployee('staff',str(uuid4()))
        receipt=ConsentReceipt(reg,employee,str(uuid4()),datetime.now(timezone.utc)+timedelta(minutes=5))
        with self.assertRaises(ConnectorRejected):
            register(self.db,reg,enabled=True)
        decide_admin_review(self.db,**scope,identity=IdentityReference(issuer,'reviewer'),admin_subjects=('reviewer',),admin_issuer=issuer,request_id=reg.request_id,approved=True,consent_verified=True,collection_verified=True,identity_mapping_verified=True)
        register(self.db,reg,enabled=True)
        register(self.db,reg,enabled=True)
        with self.assertRaises(ConnectorRejected):
            register(self.db,replace(reg,tenant_id=str(uuid4())),enabled=True)
        with self.assertRaises(ConnectorRejected):
            record_consent(self.db,replace(receipt,employee=ApprovedEmployee('unknown',str(uuid4()))),enabled=True)
        credential=DelegatedCredential(reg.tenant_id,employee.object_id,employee.subject,'synthetic-token')
        calls=[]
        def read(r,e,ref):
            calls.append(ref)
            return credential
        broker=ConsentBroker(registration=reg,connection_factory=lambda: nullcontext(self.db),read_credential=read,enabled=True)
        self.assertIsNone(broker.credential(employee))
        self.assertEqual(calls,[])
        record_consent(self.db,receipt,enabled=True)
        self.assertEqual(broker.credential(employee),credential)
        rotated=replace(receipt,credential_ref=str(uuid4()))
        record_consent(self.db,rotated,enabled=True)
        self.assertEqual(broker.credential(employee),credential)
        self.assertEqual(calls[-1],rotated.credential_ref)
        proof=ActivationProof(**scope,request_id=reg.request_id,collection_id=reg.collection_id,tenant_id=reg.tenant_id,broker_registration_id=reg.registration_id,identity_issuer=issuer,employees=(employee,),verified_at=datetime.now(timezone.utc))
        cid=activate(self.db,**scope,request_id=reg.request_id,verify=lambda *a: proof,admin_subjects=('reviewer',),enabled=True)
        factory=MicrosoftAdapterFactory(organization_id='a',connection_factory=lambda: nullcontext(self.db),
            app_token_source=lambda r: SimpleNamespace(tenant_id=r.tenant_id),read_credential=read,
            download_hosts=frozenset(),enabled=True,request=lambda *a,**kw: self.fail('Construction must not call Graph'))
        self.assertEqual(factory('a',cid).collection_id,reg.collection_id)
        with self.assertRaises(ConnectorRejected):
            factory('b',cid)
        from ruleledger.ingestion.connector_contract import ChangePage, ResourceSnapshot
        from ruleledger.persistence.connectors import sync_one
        fake=SimpleNamespace(provider='microsoft-drive',collection_id=reg.collection_id,identity_issuer=issuer,
            fetch_page=lambda cursor: ChangePage('next',(ResourceSnapshot('doc','active','v1','text/plain',b'synthetic',('staff','owner')),)))
        self.assertTrue(sync_one(self.db,organization_id='a',connection_id=cid,adapter=fake))
        grants=self.db.execute('''SELECT g.principal_id,g.expires_at FROM revision_access_grants g JOIN connector_resources r
            ON (g.organization_id,g.source_id)=(r.organization_id,r.source_id) WHERE r.connection_id=%s''',(cid,)).fetchall()
        self.assertEqual(grants,[('employee',rotated.expires_at)])
        self.assertTrue(revoke_consent(self.db,reg,employee.subject,enabled=True))
        self.assertEqual(self.db.execute('SELECT status,generation FROM connector_connections WHERE id=%s',(cid,)).fetchone(),('access_revoked',2))
        self.assertFalse(revoke_consent(self.db,reg,employee.subject,enabled=True))
        self.assertIsNone(broker.credential(employee))
        with self.assertRaises(ConnectorRejected):
            factory('a',cid)
        with self.assertRaises(ConnectorRejected):
            record_consent(self.db,receipt,enabled=True)

    def test_durable_microsoft_consent_session_is_identity_bound_and_single_use(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ruleledger.ingestion.connector_contract import ConnectorRejected
        from ruleledger.ingestion.microsoft_access import ApprovedEmployee
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connector_onboarding import request_microsoft_drive,decide_admin_review
        from ruleledger.persistence.microsoft_consent import Registration,register
        from ruleledger.persistence.microsoft_sessions import ConsentSessions,state_digest

        issuer='https://identity.example'
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        scope=dict(organization_id='a',workspace_id='admissions')
        request=request_microsoft_drive(self.db,**scope,identity=IdentityReference(issuer,'owner'),collection_id='session-drive',authorized=True)
        reg=Registration(**scope,request_id=request['request_id'],registration_id=str(uuid4()),collection_id='session-drive',tenant_id=str(uuid4()),identity_issuer=issuer)
        decide_admin_review(self.db,**scope,identity=IdentityReference(issuer,'reviewer'),admin_subjects=('reviewer',),admin_issuer=issuer,request_id=reg.request_id,approved=True,consent_verified=True,collection_verified=True,identity_mapping_verified=True)
        register(self.db,reg,enabled=True)
        employee=ApprovedEmployee('staff',str(uuid4()))
        principal=IdentityReference(issuer,'staff')
        oauth=Mock(registration=reg)
        oauth.begin.return_value=SimpleNamespace(state='synthetic-state',authorization_url='https://example.test/authorize')
        oauth.export_flow.return_value='synthetic-protected-flow'
        oauth.resume.return_value=str(uuid4())
        vault=Mock()
        vault.store_flow.return_value=str(uuid4())
        vault.load_flow.return_value='synthetic-protected-flow'
        sessions=ConsentSessions(registration=reg,oauth=oauth,vault=vault,consent_seconds=600,enabled=True)
        result=sessions.begin(self.db,employee=employee,identity=principal)
        row=self.db.execute('SELECT state_digest,flow_ref::text,consumed_at FROM microsoft_consent_sessions').fetchone()
        self.assertEqual(row,(state_digest('synthetic-state'),vault.store_flow.return_value,None))
        response={'state':'synthetic-state','code':'synthetic-code'}
        with self.assertRaises(ConnectorRejected):
            sessions.complete(self.db,session_id=result['session_id'],identity=IdentityReference(issuer,'owner'),response=response)
        with self.assertRaises(ConnectorRejected):
            sessions.complete(self.db,session_id=result['session_id'],identity=principal,response=dict(response,state='wrong'))
        oauth.resume.assert_not_called()
        # Simulate new process instance using the persisted state reference.
        resumed=ConsentSessions(registration=reg,oauth=oauth,vault=vault,consent_seconds=600,enabled=True)
        self.assertEqual(resumed.complete(self.db,session_id=result['session_id'],identity=principal,response=response),{'status':'consent_recorded'})
        self.assertEqual(self.db.execute('SELECT credential_ref::text FROM microsoft_employee_consents').fetchone(),(oauth.resume.return_value,))
        with self.assertRaises(ConnectorRejected):
            resumed.complete(self.db,session_id=result['session_id'],identity=principal,response=response)
        oauth.resume.assert_called_once_with(employee,'synthetic-protected-flow',response)
        for i in range(2):
            oauth.begin.return_value=SimpleNamespace(state=f'next-state-{i}',authorization_url='https://example.test/authorize')
            vault.store_flow.return_value=str(uuid4())
            resumed.begin(self.db,employee=employee,identity=principal)
        oauth.begin.reset_mock()
        with self.assertRaises(ConnectorRejected):
            resumed.begin(self.db,employee=employee,identity=principal)
        oauth.begin.assert_not_called()

        from contextlib import nullcontext
        from ruleledger.ingestion.microsoft_access import DelegatedCredential
        from ruleledger.ingestion.microsoft_oauth import RenewedCache
        from ruleledger.persistence.microsoft_consent import revoke_consent
        from ruleledger.persistence.microsoft_renewal import RenewingConsentBroker
        before=self.db.execute('SELECT expires_at FROM microsoft_employee_consents').fetchone()[0]
        token=DelegatedCredential(reg.tenant_id,employee.object_id,employee.subject,'synthetic-token')
        vault.load.return_value='synthetic-cache'
        vault.store.return_value=str(uuid4())
        oauth.renew.return_value=RenewedCache(token,'rotated-cache')
        broker=RenewingConsentBroker(registration=reg,connection_factory=lambda:nullcontext(self.db),oauth=oauth,vault=vault,enabled=True)
        self.assertEqual(broker.credential(employee),token)
        self.assertEqual(self.db.execute('SELECT credential_ref::text,generation,expires_at,renewal_token FROM microsoft_employee_consents').fetchone(),
                         (vault.store.return_value,1,before,None))
        # A concurrent withdrawal must beat refresh even after the SDK returns.
        def revoke_during_refresh(*args):
            revoke_consent(self.db,reg,employee.subject,enabled=True)
            return RenewedCache(token,'new-cache')
        oauth.renew.side_effect=revoke_during_refresh
        vault.store.return_value=str(uuid4())
        self.assertIsNone(broker.credential(employee))
        self.assertNotEqual(self.db.execute('SELECT credential_ref::text FROM microsoft_employee_consents').fetchone()[0],vault.store.return_value)

    def test_quarantine_submission_is_idempotent_bounded_and_not_ingested(self):
        from unittest.mock import patch
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,list_uploads,UploadConflict,UploadLimit
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        owner=IdentityReference('https://identity.example','owner')
        scope=dict(organization_id='a',workspace_id='admissions',identity=owner)
        body=dict(title='Draft',media_type='text/plain',content='Unapproved synthetic content.',request_key='draft',authorized=True)
        result=submit_upload(self.db,**scope,**body)
        self.assertEqual(result,submit_upload(self.db,**scope,**body))
        with self.assertRaises(UploadConflict):
            submit_upload(self.db,**scope,**(body|{'content':'changed'}))
        with patch('ruleledger.persistence.quarantine.MAX_WORKSPACE',1):
            with self.assertRaises(UploadLimit):
                submit_upload(self.db,**scope,**(body|{'request_key':'another'}))
        rows=list_uploads(self.db,**scope)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['upload_id'],result['upload_id'])
        self.assertNotIn('payload',rows[0]); self.assertNotIn('content',rows[0])
        self.assertEqual(list_uploads(self.db,**(scope|{'workspace_id':'finance'})),[])
        with self.assertRaises(PublicationRejected):
            submit_upload(self.db,**(scope|{'identity':IdentityReference('https://identity.example','staff')}),**body)
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM extraction_jobs').fetchone()[0],0)

    def test_screening_receipts_are_digest_bound_and_do_not_release(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,list_uploads
        from ruleledger.ingestion.screening import screen_upload,ScreeningResult
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        scope=dict(organization_id='a',workspace_id='admissions')
        identity=IdentityReference('https://identity.example','owner')
        result=submit_upload(self.db,**scope,identity=identity,title='Draft',media_type='text/plain',content='Synthetic sample',request_key='screen',authorized=True)
        self.assertEqual(list_uploads(self.db,**scope,identity=identity)[0]['screening_status'],'pending')
        def scan(payload):
            self.assertEqual(payload,b'Synthetic sample')
            self.assertEqual(self.db.info.transaction_status.name,'IDLE')
            return ScreeningResult('clean','fixture-v1')
        params=dict(**scope,upload_id=result['upload_id'],scanner_id='fixture')
        self.assertEqual(screen_upload(self.db,**params,scanner=scan)['verdict'],'clean')
        self.assertEqual(list_uploads(self.db,**scope,identity=identity)[0]['screening_status'],'clean')
        self.assertEqual(screen_upload(self.db,**params,scanner=lambda _:None)['verdict'],'unavailable')
        self.assertEqual(list_uploads(self.db,**scope,identity=identity)[0]['screening_status'],'unavailable')
        self.assertEqual(screen_upload(self.db,**params,scanner=lambda _:ScreeningResult('blocked','fixture-v2'))['verdict'],'blocked')
        self.assertEqual(list_uploads(self.db,**scope,identity=identity)[0]['status'],'quarantined')
        self.assertEqual(self.db.execute('SELECT count(*) FROM quarantine_scan_receipts').fetchone()[0],3)
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0],0)

    def test_upload_review_requires_clean_receipt_independent_reviewer_and_current_scan(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload
        from ruleledger.ingestion.screening import screen_upload,ScreeningResult
        from ruleledger.persistence.quarantine_review import assign_upload_review,preview_upload_review,decide_upload_review,list_upload_reviews
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        owner=IdentityReference('https://identity.example','owner'); reviewer=IdentityReference('https://identity.example','reviewer')
        scope=dict(organization_id='a',workspace_id='admissions')
        upload=submit_upload(self.db,**scope,identity=owner,title='Draft',media_type='text/plain',content='Synthetic policy',request_key='review',authorized=True)['upload_id']
        params=dict(**scope,upload_id=upload)
        with self.assertRaises(PublicationRejected):
            assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)
        scan=lambda: screen_upload(self.db,**params,scanner_id='clamav-local',scanner=lambda _:ScreeningResult('clean','fixture-v1'))['receipt_id']
        receipt=scan()
        with self.assertRaises(PublicationRejected):
            assign_upload_review(self.db,**params,identity=owner,reviewer_id='owner',authorized=True)
        self.assertEqual(assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)['receipt_id'],receipt)
        self.assertEqual(list_upload_reviews(self.db,**scope,identity=reviewer),[{'upload_id':upload,'receipt_id':receipt}])
        with self.assertRaises(PublicationRejected):
            preview_upload_review(self.db,**params,identity=owner,receipt_id=receipt)
        self.assertEqual(preview_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt)['content'],'Synthetic policy')
        decision=dict(**params,identity=reviewer,receipt_id=receipt,approved=True,rationale='Authorized synthetic draft')
        self.assertEqual(decide_upload_review(self.db,**decision)['status'],'approved_for_release')
        self.assertEqual(decide_upload_review(self.db,**decision)['status'],'approved_for_release')
        with self.assertRaises(PublicationRejected):
            decide_upload_review(self.db,**(decision|{'approved':False}))
        scan()
        with self.assertRaises(PublicationRejected):
            preview_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt)
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0],0)

    def test_approved_quarantine_release_creates_one_access_scoped_ingestion_job(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,list_uploads
        from ruleledger.ingestion.screening import screen_upload,ScreeningResult
        from ruleledger.persistence.quarantine_review import assign_upload_review,decide_upload_review
        from ruleledger.persistence.quarantine_release import release_upload
        from ruleledger.ingestion.intake import process_one
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        owner=IdentityReference('https://identity.example','owner'); reviewer=IdentityReference('https://identity.example','reviewer')
        scope=dict(organization_id='a',workspace_id='admissions')
        body=dict(title='Draft',media_type='text/plain',content='Synthetic manual policy',request_key='release',authorized=True)
        upload=submit_upload(self.db,**scope,identity=owner,**body)['upload_id']
        params=dict(**scope,upload_id=upload)
        def scan():
            return screen_upload(self.db,**params,scanner_id='clamav-local',scanner=lambda _:ScreeningResult('clean','fixture-v1'))['receipt_id']
        receipt=scan()
        args=dict(**params,identity=owner,receipt_id=receipt,authorized=True,reviewer_access=True)
        with self.assertRaises(PublicationRejected):
            release_upload(self.db,**args)
        assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)
        decide_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt,approved=True,rationale='Synthetic rights confirmed')
        # A rescan fences the previously approved receipt.
        receipt=scan()
        with self.assertRaises(PublicationRejected):
            release_upload(self.db,**args)
        assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)
        decide_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt,approved=True,rationale='Synthetic rights confirmed')
        args['receipt_id']=receipt
        self.db.execute("UPDATE workspace_memberships SET active=false WHERE organization_id='a' AND workspace_id='admissions' AND principal_id='submitter'")
        with self.assertRaises(PublicationRejected):
            release_upload(self.db,**args)
        self.db.execute("UPDATE workspace_memberships SET active=true WHERE organization_id='a' AND workspace_id='admissions' AND principal_id='submitter'")
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0],0)
        released=release_upload(self.db,**args)
        self.assertEqual(release_upload(self.db,**args),released)
        self.assertEqual(submit_upload(self.db,**scope,identity=owner,**body)['status'],'released')
        self.assertEqual(list_uploads(self.db,**scope,identity=owner)[0]['status'],'released')
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0],1)
        grants=self.db.execute('SELECT principal_id FROM revision_access_grants WHERE source_id=%s ORDER BY principal_id',(released['source_id'],)).fetchall()
        self.assertEqual(grants,[('owner',),('submitter',)])
        self.assertTrue(process_one(self.db,'a'))
        self.assertEqual(self.db.execute('SELECT content FROM canonical_blocks WHERE source_id=%s',(released['source_id'],)).fetchone()[0],'Synthetic manual policy')
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],0)
        with self.assertRaises(ValueError):
            scan()

    def test_binary_quarantine_requires_original_review_attestation(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_binary_upload
        from ruleledger.ingestion.screening import screen_upload,ScreeningResult
        from ruleledger.persistence.quarantine_review import assign_upload_review,preview_upload_review,download_review_original,decide_upload_review
        from ruleledger.persistence.quarantine_release import release_upload
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        owner=IdentityReference('https://identity.example','owner'); reviewer=IdentityReference('https://identity.example','reviewer')
        scope=dict(organization_id='a',workspace_id='admissions')
        payload=b'%PDF-1.7\nsynthetic header-only fixture (not a real PDF)'
        body=dict(title='Synthetic PDF fixture',media_type='application/pdf',payload=payload,request_key='binary',authorized=True)
        with self.assertRaises(ValueError):
            submit_binary_upload(self.db,**scope,identity=owner,**(body|{'payload':b'not PDF'}))
        upload=submit_binary_upload(self.db,**scope,identity=owner,**body)['upload_id']
        params=dict(**scope,upload_id=upload)
        self.assertEqual(submit_binary_upload(self.db,**scope,identity=owner,**body)['upload_id'],upload)
        with self.assertRaises(PublicationRejected):
            assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)
        receipt=screen_upload(self.db,**params,scanner_id='clamav-local',scanner=lambda data:ScreeningResult('clean','fixture-v1'))['receipt_id']
        assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)
        preview=preview_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt)
        self.assertTrue(preview['binary']); self.assertIsNone(preview['content'])
        self.assertEqual(download_review_original(self.db,**params,identity=reviewer,receipt_id=receipt),('application/pdf',payload))
        with self.assertRaises(PublicationRejected):
            download_review_original(self.db,**params,identity=owner,receipt_id=receipt)
        decision=dict(**params,identity=reviewer,receipt_id=receipt,approved=True,rationale='Synthetic attachment fixture')
        with self.assertRaises(ValueError):
            decide_upload_review(self.db,**decision)
        decide_upload_review(self.db,**decision,reviewed_original=True)
        released=release_upload(self.db,**params,identity=owner,receipt_id=receipt,authorized=True,reviewer_access=False)
        self.assertEqual(bytes(self.db.execute('SELECT payload FROM revision_payloads WHERE source_id=%s',(released['source_id'],)).fetchone()[0]),payload)

    def test_a_scan_longer_than_the_lease_finishes_once_and_is_never_reclaimed(self):
        import psycopg, time
        from psycopg import sql
        from unittest import mock
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,list_uploads
        from ruleledger.ingestion import screening_jobs
        from ruleledger.ingestion.screening import ScreeningResult
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        upload=submit_upload(self.db,**scope,title='Draft',media_type='text/plain',content='Slow scan fixture',request_key='slow',authorized=True)['upload_id']
        rival=psycopg.connect(os.environ["RULELEDGER_TEST_DATABASE_URL"],autocommit=True)
        self.addCleanup(rival.close)
        rival.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(self.schema)))
        stolen=[]
        def slow(_):
            for _ in range(7):  # well past a 3 s lease
                time.sleep(1)
                stolen.append(screening_jobs.claim_job(rival,'a'))
            return ScreeningResult('clean','fixture-v1')
        with mock.patch.object(screening_jobs,'LEASE_SECONDS',3):
            self.assertTrue(screening_jobs.process_one(self.db,'a',scanner_id='clamav-local',scanner=slow))
        self.assertEqual(stolen,[None]*len(stolen))
        row=next(r for r in list_uploads(self.db,**scope) if r['upload_id']==upload)
        self.assertEqual((row['scan_job_status'],row['scan_attempts']),('clean',1))

    def test_screening_queue_recovers_and_retries_without_releasing(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,list_uploads
        from ruleledger.ingestion.screening import ScreeningResult
        from ruleledger.ingestion.screening_jobs import claim_job,process_one,StaleScanLease
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        owner=IdentityReference('https://identity.example','owner')
        scope=dict(organization_id='a',workspace_id='admissions',identity=owner)
        body=dict(title='Draft',media_type='text/plain',content='Synthetic queue fixture',request_key='queue',authorized=True)
        upload=submit_upload(self.db,**scope,**body)['upload_id']
        self.assertEqual(submit_upload(self.db,**scope,**body)['upload_id'],upload)
        self.assertEqual(self.db.execute('SELECT count(*) FROM screening_jobs').fetchone()[0],1)
        lease=claim_job(self.db,'a'); self.assertEqual(lease.upload_id,upload)
        self.assertIsNone(claim_job(self.db,'a'))
        self.db.execute("UPDATE screening_jobs SET lease_until=clock_timestamp()-interval '1 second'")
        def expire_during_scan(_):
            self.db.execute("UPDATE screening_jobs SET lease_until=clock_timestamp()-interval '1 second'")
            return ScreeningResult('clean','fixture-v1')
        with self.assertRaises(StaleScanLease):
            process_one(self.db,'a',scanner_id='clamav-local',scanner=expire_during_scan)
        self.assertEqual(self.db.execute('SELECT count(*) FROM quarantine_scan_receipts').fetchone()[0],0)
        self.assertTrue(process_one(self.db,'a',scanner_id='clamav-local',scanner=lambda _:ScreeningResult('unavailable','fixture-v1')))
        row=list_uploads(self.db,**scope)[0]
        self.assertEqual((row['scan_job_status'],row['scan_attempts'],row['status']),('failed',3,'quarantined'))
        self.assertFalse(process_one(self.db,'a',scanner_id='clamav-local',scanner=lambda _:ScreeningResult('clean','fixture-v1')))
        second=submit_upload(self.db,**scope,**(body|{'request_key':'queue2'}))['upload_id']
        self.assertTrue(process_one(self.db,'a',scanner_id='clamav-local',scanner=lambda _:ScreeningResult('clean','fixture-v1')))
        self.assertEqual(next(r for r in list_uploads(self.db,**scope) if r['upload_id']==second)['scan_job_status'],'clean')
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0],0)

    def test_object_backed_release_rechecks_authority_and_preserves_version(self):
        from unittest.mock import patch
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,UploadLimit
        from ruleledger.ingestion.screening import screen_upload,ScreeningResult
        from ruleledger.persistence.quarantine_review import assign_upload_review,decide_upload_review
        from ruleledger.persistence.quarantine_release import release_upload
        from ruleledger.ingestion.evidence_objects import S3EvidenceStore,ObjectStorageError
        from ruleledger.ingestion.intake import process_one
        from test_evidence_objects import FixtureS3
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        owner=IdentityReference('https://identity.example','owner'); reviewer=IdentityReference('https://identity.example','reviewer')
        scope=dict(organization_id='a',workspace_id='admissions')
        body=dict(title='Draft',media_type='text/plain',content='Synthetic object policy',request_key='object',authorized=True)
        upload=submit_upload(self.db,**scope,identity=owner,**body)['upload_id']
        with patch('ruleledger.persistence.quarantine.MAX_WORKSPACE_BYTES',len(body['content'])):
            self.assertEqual(submit_upload(self.db,**scope,identity=owner,**body)['upload_id'],upload)
            with self.assertRaises(UploadLimit):
                submit_upload(self.db,**scope,identity=owner,**(body|{'request_key':'new'}))
        params=dict(**scope,upload_id=upload)
        receipt=screen_upload(self.db,**params,scanner_id='clamav-local',scanner=lambda _:ScreeningResult('clean','fixture-v1'))['receipt_id']
        args=dict(**params,identity=owner,receipt_id=receipt,authorized=True,reviewer_access=False,require_object_storage=True)
        client=FixtureS3()
        store=S3EvidenceStore(client,organization_id='a',bucket='synthetic-evidence',account_id='000000000000',region='ap-south-1',enabled=True)
        with self.assertRaises(ObjectStorageError):
            release_upload(self.db,**args)
        with self.assertRaises(PublicationRejected):
            release_upload(self.db,**args,object_store=store)
        self.assertEqual(client.puts,0)
        assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)
        decide_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt,approved=True,rationale='Synthetic rights confirmed')
        original_put=store.put
        def revoke_during_put(*a):
            self.assertEqual(self.db.info.transaction_status.name,'IDLE')
            ref=original_put(*a)
            self.db.execute("UPDATE workspace_memberships SET active=false WHERE organization_id='a' AND workspace_id='admissions' AND principal_id='submitter'")
            return ref
        with patch.object(store,'put',side_effect=revoke_during_put):
            with self.assertRaises(PublicationRejected):
                release_upload(self.db,**args,object_store=store)
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs').fetchone()[0],0)
        self.db.execute("UPDATE workspace_memberships SET active=true WHERE organization_id='a' AND workspace_id='admissions' AND principal_id='submitter'")
        released=release_upload(self.db,**args,object_store=store)
        self.assertEqual(self.db.execute('SELECT payload,object_bucket,object_version FROM revision_payloads WHERE source_id=%s',(released['source_id'],)).fetchone(),(None,'synthetic-evidence','v1'))
        self.assertEqual(release_upload(self.db,**args,object_store=store),released)
        self.assertEqual(client.puts,2)
        self.assertTrue(process_one(self.db,'a',object_store=store))
        self.assertEqual(self.db.execute('SELECT content FROM canonical_blocks WHERE source_id=%s',(released['source_id'],)).fetchone()[0],body['content'])

    def test_object_backed_quarantine_to_approved_evidence(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,list_uploads
        from ruleledger.ingestion.screening import screen_upload,ScreeningResult
        from ruleledger.persistence.quarantine_review import assign_upload_review,preview_upload_review,decide_upload_review
        from ruleledger.persistence.quarantine_release import release_upload
        from ruleledger.ingestion.evidence_objects import S3EvidenceStore,ObjectStorageError
        from ruleledger.ingestion.intake import process_one
        from test_evidence_objects import FixtureS3
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        owner=IdentityReference('https://identity.example','owner'); reviewer=IdentityReference('https://identity.example','reviewer')
        scope=dict(organization_id='a',workspace_id='admissions')
        def store(bucket):
            return S3EvidenceStore(FixtureS3(),organization_id='a',bucket=bucket,account_id='000000000000',region='ap-south-1',enabled=True)
        quarantine=store('synthetic-quarantine'); evidence=store('synthetic-evidence')
        body=dict(title='Object draft',media_type='text/plain',content='Synthetic quarantine object',request_key='q-object',authorized=True,require_object_storage=True)
        with self.assertRaises(ObjectStorageError):submit_upload(self.db,**scope,identity=owner,**body)
        result=submit_upload(self.db,**scope,identity=owner,**body,object_store=quarantine)
        self.assertEqual(submit_upload(self.db,**scope,identity=owner,**body,object_store=quarantine),result)
        self.assertEqual(quarantine._client.puts,1)
        self.assertEqual(self.db.execute('SELECT payload,object_bucket,object_version FROM quarantined_uploads').fetchone(),(None,'synthetic-quarantine','v1'))
        self.assertEqual(list_uploads(self.db,**scope,identity=owner)[0]['size_bytes'],len(body['content']))
        params=dict(**scope,upload_id=result['upload_id'])
        scan_args=dict(**params,scanner_id='clamav-local',scanner=lambda _:ScreeningResult('clean','fixture-v1'))
        self.assertEqual(screen_upload(self.db,**scan_args)['verdict'],'unavailable')
        receipt=screen_upload(self.db,**scan_args,object_store=quarantine)['receipt_id']
        assign_upload_review(self.db,**params,identity=owner,reviewer_id='submitter',authorized=True)
        with self.assertRaises(ObjectStorageError):preview_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt)
        self.assertEqual(preview_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt,object_store=quarantine)['content'],body['content'])
        decide_upload_review(self.db,**params,identity=reviewer,receipt_id=receipt,approved=True,rationale='Synthetic review')
        release_args=dict(**params,identity=owner,receipt_id=receipt,authorized=True,reviewer_access=False,quarantine_store=quarantine)
        with self.assertRaises(ObjectStorageError):release_upload(self.db,**release_args,object_store=quarantine)
        result=release_upload(self.db,**release_args,object_store=evidence)
        self.assertEqual(self.db.execute('SELECT payload,object_bucket FROM revision_payloads WHERE source_id=%s',(result['source_id'],)).fetchone(),(None,'synthetic-evidence'))
        self.assertTrue(process_one(self.db,'a',object_store=evidence))
        self.assertEqual(self.db.execute('SELECT content FROM canonical_blocks WHERE source_id=%s',(result['source_id'],)).fetchone()[0],body['content'])

    def test_durable_upload_reservation_recovers_interrupted_object_write(self):
        from unittest.mock import patch
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.quarantine import submit_upload,list_upload_reservations,UploadConflict,UploadLimit
        from ruleledger.ingestion.evidence_objects import S3EvidenceStore,ObjectStorageError
        from test_evidence_objects import FixtureS3
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        owner=IdentityReference('https://identity.example','owner')
        scope=dict(organization_id='a',workspace_id='admissions',identity=owner)
        body=dict(title='Reserved draft',media_type='text/plain',content='Synthetic reserved bytes',request_key='reserve',authorized=True)
        client=FixtureS3()
        store=S3EvidenceStore(client,organization_id='a',bucket='synthetic-quarantine',account_id='000000000000',region='ap-south-1',enabled=True)
        original=store.put
        def interrupted(*args):
            self.assertEqual(self.db.info.transaction_status.name,'IDLE')
            self.assertEqual(len(list_upload_reservations(self.db,**scope)),1)
            original(*args)
            raise ObjectStorageError('Synthetic interrupted response')
        with patch.object(store,'put',side_effect=interrupted):
            with self.assertRaises(ObjectStorageError):submit_upload(self.db,**scope,**body,object_store=store)
        pending=list_upload_reservations(self.db,**scope)
        self.assertEqual(len(pending),1)
        self.assertEqual(pending[0]['request_key'],'reserve')
        self.assertEqual(self.db.execute('SELECT count(*) FROM quarantined_uploads').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM screening_jobs').fetchone()[0],0)
        with self.assertRaises(UploadConflict):submit_upload(self.db,**scope,**(body|{'content':'Changed bytes'}),object_store=store)
        with self.assertRaises(UploadConflict):submit_upload(self.db,**scope,**body)
        with patch('ruleledger.persistence.quarantine.MAX_WORKSPACE_BYTES',len(body['content'])):
            with self.assertRaises(UploadLimit):submit_upload(self.db,**scope,**(body|{'request_key':'other'}),object_store=store)
            result=submit_upload(self.db,**scope,**body,object_store=store)
        self.assertEqual(result['upload_id'],pending[0]['upload_id'])
        self.assertEqual(list_upload_reservations(self.db,**scope),[])
        self.assertEqual(submit_upload(self.db,**scope,**body,object_store=store),result)
        self.assertEqual(client.puts,2)
        self.assertEqual(len(client.objects),1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM screening_jobs').fetchone()[0],1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM upload_reservations').fetchone()[0],1)

    def test_multipart_resumes_only_verified_parts_and_admits_once(self):
        from hashlib import sha256
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.multipart import start_upload,put_part,complete_upload,upload_status,PART_SIZE
        from ruleledger.persistence.quarantine import UploadConflict,list_upload_reservations
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        owner=IdentityReference('https://identity.example','owner')
        scope=dict(organization_id='a',workspace_id='admissions',identity=owner)
        payload=b'%PDF-'+b'fixture'.ljust(PART_SIZE,b' ')+b'end'
        meta=dict(title='Synthetic multipart header fixture',media_type='application/pdf',request_key='multipart',authorized=True,size_bytes=len(payload),content_sha256=sha256(payload).hexdigest())
        started=start_upload(self.db,**scope,**meta);upload=started['upload_id']
        self.assertEqual(start_upload(self.db,**scope,**meta),started)
        self.assertEqual(list_upload_reservations(self.db,**scope)[0]['transport'],'multipart')
        params=dict(**scope,upload_id=upload)
        with self.assertRaises(UploadConflict):complete_upload(self.db,**params)
        first,last=payload[:PART_SIZE],payload[PART_SIZE:]
        def part(index,data):return put_part(self.db,**params,part_index=index,payload=data,content_sha256=sha256(data).hexdigest())
        self.assertEqual(part(0,first)['received_parts'],[0])
        self.assertEqual(part(0,first)['received_parts'],[0])
        with self.assertRaises(UploadConflict):part(0,b'x'*PART_SIZE)
        with self.assertRaises(PublicationRejected):upload_status(self.db,**(params|{'identity':IdentityReference('https://identity.example','staff')}))
        self.assertEqual(start_upload(self.db,**scope,**meta)['received_parts'],[0])
        self.assertEqual(part(1,last)['received_parts'],[0,1])
        self.assertEqual(self.db.execute('SELECT count(*) FROM screening_jobs').fetchone()[0],0)
        result=complete_upload(self.db,**params)
        self.assertEqual(result,{'upload_id':upload,'status':'quarantined'})
        self.assertEqual(complete_upload(self.db,**params),result)
        self.assertEqual(bytes(self.db.execute('SELECT payload FROM quarantined_uploads').fetchone()[0]),payload)
        self.assertEqual(self.db.execute('SELECT count(*) FROM screening_jobs').fetchone()[0],1)
        self.assertEqual(list_upload_reservations(self.db,**scope),[])

    def _publish(self, candidate_id='c1', reviewer_id='owner', workspace_id='admissions', organization_id='a', digest=None):
        args = dict(organization_id=organization_id, workspace_id=workspace_id,
                    candidate_id=candidate_id, reviewer_id=reviewer_id)
        digest = digest or review_candidate(self.db, **args)[2]
        return publish_candidate(self.db, **args, reviewed_digest=digest)

    def test_published_evidence_and_idempotency(self):
        publication = self._publish()
        self.assertEqual(self._publish(), publication)
        self.assertEqual(self.db.execute("SELECT count(*) FROM claim_versions").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT revision_id, locator FROM version_evidence").fetchone(), ('v1','section 2'))

    def test_review_is_scoped_and_independent(self):
        for args in ({'reviewer_id':'submitter'}, {'reviewer_id':'employee'}, {'workspace_id':'finance'}, {'organization_id':'b'}):
            with self.subTest(args=args), self.assertRaises(PublicationRejected):
                self._publish(**args)
        self.db.execute("UPDATE principals SET active=false WHERE organization_id='a' AND id='owner'")
        with self.assertRaises(PublicationRejected):
            self._publish()
        self.assertEqual(self.db.execute("SELECT count(*) FROM publications").fetchone()[0], 0)

    def test_missing_evidence_rejected(self):
        self._candidate('c2', evidence=False)
        with self.assertRaises(PublicationRejected):
            self._publish('c2')

    def test_search_respects_scope_and_current_grants(self):
        from datetime import UTC, datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.knowledge_read import search_claims
        from ruleledger.persistence.catalog import register_catalog_claim
        self._publish()
        claim_id = register_catalog_claim(self.db,organization_id='a',workspace_id='admissions',owner_id='owner',
            topic='Admissions',label='Graduate deadline',applicability={'program':'graduate'})
        self._candidate('c2')
        self.db.execute("UPDATE candidates SET claim_id=%s,statement='Graduate deadline is December 5' WHERE id='c2'",(claim_id,))
        self._publish('c2')
        known = self.db.execute('SELECT max(recorded_at) FROM publications').fetchone()[0]
        args = dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'),
            question='What is the deadline?',valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=known,context={})
        hits = search_claims(self.db,**args)
        self.assertEqual(len(hits),1)
        self.assertEqual(hits[0]['claim_id'],'deadline')
        self.assertEqual(len(search_claims(self.db,**{**args,'context':{'program':'graduate'}})),2)
        self.assertEqual(search_claims(self.db,**{**args,'question':'unrelated zebras'}),[])
        self.assertEqual(search_claims(self.db,**{**args,'workspace_id':'finance'}),[])
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='employee'")
        self.assertEqual(search_claims(self.db,**args),[])

    def test_hybrid_index_search_and_revocation(self):
        from datetime import UTC,datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.hybrid import index_claim,search_vectors,hybrid_search
        from test_hybrid import FixtureEmbedding,basis
        self._publish()
        known=self.db.execute('SELECT recorded_at FROM publications').fetchone()[0]
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'),
            valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=known,context={})
        model=FixtureEmbedding()
        self.assertTrue(index_claim(self.db,model=model,claim_id='deadline',**scope))
        self.assertTrue(index_claim(self.db,model=model,claim_id='deadline',**scope))
        self.assertEqual(model.calls,1)
        hits=search_vectors(self.db,model_id=model.model_id,query_vector=basis(0),**scope)
        self.assertEqual(hits[0]['claim_id'],'deadline')
        self.assertEqual(search_vectors(self.db,model_id='different-model',query_vector=basis(0),**scope),[])
        self.assertEqual(search_vectors(self.db,model_id=model.model_id,query_vector=basis(1),**scope),[])
        self.assertEqual(hybrid_search(self.db,question='submission cutoff',query_vector=basis(0),model_id=model.model_id,**scope)[0]['claim_id'],'deadline')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='employee'")
        self.assertEqual(hybrid_search(self.db,question='deadline',query_vector=basis(0),model_id=model.model_id,**scope),[])
        self.assertFalse(index_claim(self.db,model=model,claim_id='deadline',**scope))

    def test_answer_revocation_at_delivery(self):
        from datetime import UTC, datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.verified_answers import answer_question
        from test_hybrid import FixtureEmbedding
        from test_verified_answers import Stage
        self._publish()
        known = self.db.execute('SELECT recorded_at FROM publications').fetchone()[0]
        scope = dict(organization_id='a', workspace_id='admissions', identity=IdentityReference('https://identity.example','staff'),
                     valid_at=datetime(2026,11,15,tzinfo=UTC), known_at=known, context={})
        rank = Stage('rank', lambda p: [p['claims'][0]['id']])
        gen = Stage('gen', lambda p: [{'text': 'November 30.', 'version_ids': [p['claims'][0]['id']]}])
        verify = Stage('verify', {'sentences': ['supported'], 'complete': True})
        args = dict(question='What is the deadline?', embedding=FixtureEmbedding(), reranker=rank, generator=gen, verifier=verify, **scope)
        self.assertEqual(answer_question(self.db, **args)['status'], 'model_verified')
        verify.callback = lambda: self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='employee'")
        self.assertEqual(answer_question(self.db, **args)['status'], 'abstained')

    def test_durable_answer_jobs(self):
        from datetime import UTC, datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.answer_jobs import submit, claim, process_one, get_result, _finish
        from test_hybrid import FixtureEmbedding
        from test_verified_answers import Stage
        self._publish()
        known = self.db.execute('SELECT recorded_at FROM publications').fetchone()[0]
        identity = IdentityReference('https://identity.example','staff')
        scope = dict(organization_id='a',workspace_id='admissions',identity=identity)
        request = dict(**scope,request_key='req',question='What is the deadline?',valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=known,context={})
        job = submit(self.db,**request)
        self.assertEqual(submit(self.db,**request),job)
        with self.assertRaises(ValueError):
            submit(self.db,**{**request,'question':'Different question'})
        lookup = dict(**scope,job_id=job)
        self.assertEqual(get_result(self.db,**lookup),{'status':'queued'})
        self.assertIsNone(get_result(self.db,**{**lookup,'identity':IdentityReference('https://identity.example','other')}))
        old = claim(self.db,'a')
        self.assertIsNone(claim(self.db,'a'))
        self.db.execute("UPDATE answer_jobs SET lease_until=now()-interval '1 second' WHERE id=%s",(job,))
        rank = Stage('rank',lambda p: [p['claims'][0]['id']])
        gen = Stage('gen',lambda p: [{'text':'November 30.','version_ids':[p['claims'][0]['id']]}])
        verify = Stage('verify',{'sentences':['supported'],'complete':True})
        models = dict(embedding=FixtureEmbedding(),reranker=rank,generator=gen,verifier=verify)
        self.assertTrue(process_one(self.db,'a',**models))
        self.assertFalse(_finish(self.db,old,'needs_review'))
        self.assertEqual(get_result(self.db,**lookup)['status'],'answered')
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='employee'")
        self.assertEqual(get_result(self.db,**lookup),{'status':'unavailable'})
        second = submit(self.db,**{**request,'request_key':'second'})
        self.assertTrue(process_one(self.db,'a',**models))
        not_covered = get_result(self.db,**{**lookup,'job_id':second})
        self.assertEqual((not_covered['status'],not_covered['not_covered']['kind'],not_covered['not_covered']['route']),
                         ('needs_review','not_covered',None))  # no capability roles in this workspace
        self.assertNotIn('citations',not_covered['not_covered'])  # never rule content
        third = submit(self.db,**{**request,'request_key':'third'})
        class BrokenEmbedding:
            def embed(self,text):
                raise RuntimeError('synthetic failure')
        for _ in range(3):
            self.assertTrue(process_one(self.db,'a',**{**models,'embedding':BrokenEmbedding()}))
            self.db.execute("UPDATE answer_jobs SET available_at=now() WHERE id=%s",(third,))
        self.assertEqual(get_result(self.db,**{**lookup,'job_id':third}),{'status':'failed','reason':'error'})  # said, not just "failed" (M51)

    def test_inference_budget_and_uncertain_reservation(self):
        from ruleledger.ai.governance import BudgetDenied, Route
        from ruleledger.persistence.inference_usage import UsageLedger
        ledger=UsageLedger(self.db,'a')
        route=Route('fixture',10,5,2,3)
        with self.assertRaises(BudgetDenied):
            ledger.reserve('generate',route)
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',70,2),('b',100,5)")
        first=ledger.reserve('generate',route)
        second=ledger.reserve('generate',route)
        with self.assertRaises(BudgetDenied):
            ledger.reserve('generate',route)
        self.assertFalse(ledger.complete(first,route,5,2))
        ledger.uncertain(second)
        self.assertEqual(self.db.execute("SELECT sum(charged) FROM inference_usage WHERE organization_id='a'").fetchone()[0],51)
        with self.assertRaises(BudgetDenied):
            ledger.reserve('generate',route)
        other=UsageLedger(self.db,'b')
        ticket=other.reserve('verify',route)
        self.assertTrue(other.complete(ticket,route,20,5))
        self.assertEqual(self.db.execute("SELECT status,charged FROM inference_usage WHERE organization_id='b'").fetchone(),('overrun',55))

    def test_governed_worker_enforces_budget(self):
        from datetime import UTC, datetime
        from ruleledger.ai.governance import Route
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.answer_jobs import submit, process_governed, get_result
        from test_hybrid import FixtureEmbedding
        from test_verified_answers import Stage
        self._publish()
        known=self.db.execute('SELECT recorded_at FROM publications').fetchone()[0]
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'))
        request=dict(**scope,question='What is the deadline?',valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=known,context={})
        class MeteredEmbedding(FixtureEmbedding):
            def embed_with_usage(self,text):
                return self.embed(text),5
        models=dict(embedding=MeteredEmbedding(),rerank=Stage('rank',lambda p:[p['claims'][0]['id']]),
                    generate=Stage('gen',lambda p:[{'text':'November 30.','version_ids':[p['claims'][0]['id']]}]),
                    verify=Stage('verify',{'sentences':['supported'],'complete':True}))
        routes={stage:Route(model.model_id,10,0 if stage=='embedding' else 5,2,0 if stage=='embedding' else 3)
                for stage,model in models.items()}
        denied=submit(self.db,**request,request_key='denied')
        self.assertTrue(process_governed(self.db,'a',approved_routes=routes,models=models))
        self.assertEqual(get_result(self.db,**scope,job_id=denied),{'status':'failed','reason':'ai_off'})  # no budget set up: AI is off
        self.assertEqual(models['embedding'].calls,0)
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000,10)")
        accepted=submit(self.db,**request,request_key='accepted')
        self.assertTrue(process_governed(self.db,'a',approved_routes=routes,models=models))
        self.assertEqual(get_result(self.db,**scope,job_id=accepted)['status'],'answered')
        self.assertEqual(self.db.execute("SELECT count(*) FROM inference_usage WHERE organization_id='a' AND status='completed'").fetchone()[0],4)

    def test_governed_candidate_assignment_and_decision(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.human_review import assign_candidate,preview_candidate,decide_candidate,list_pending
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        item=dict(**scope,candidate_id='c1')
        with self.assertRaises(PublicationRejected):
            assign_candidate(self.db,**item,reviewer_id='submitter',rationale='Independent review')
        assign_candidate(self.db,**item,reviewer_id='owner',rationale='Assign department owner')
        self.assertEqual(list_pending(self.db,**scope)['candidates'],['c1'])
        with self.assertRaises(PublicationRejected):
            self._publish()
        old=preview_candidate(self.db,**item)['decision_digest']
        self.db.execute("UPDATE candidates SET statement='deadline is December 5' WHERE id='c1'")
        with self.assertRaises(PublicationRejected):
            decide_candidate(self.db,**item,decision_digest=old,approve=True,rationale='Reviewed')
        fresh=preview_candidate(self.db,**item)['decision_digest']
        publication=decide_candidate(self.db,**item,decision_digest=fresh,approve=True,rationale='Confirmed updated deadline')
        self.assertTrue(publication)
        self.assertEqual(list_pending(self.db,**scope)['candidates'],[])
        self.assertEqual(self.db.execute("SELECT count(*) FROM candidate_review_events WHERE candidate_id='c1'").fetchone()[0],2)
        self._candidate('c2')
        second={**item,'candidate_id':'c2'}
        assign_candidate(self.db,**second,reviewer_id='owner',rationale='Review conflict')
        preview=preview_candidate(self.db,**second)
        self.assertEqual(len(preview['overlaps']),1)
        self.assertIsNone(decide_candidate(self.db,**second,decision_digest=preview['decision_digest'],approve=False,rationale='Conflicting dates'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],1)

    def test_question_review_requires_consent_and_assigned_identity(self):
        from datetime import UTC,datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.answer_jobs import submit
        from ruleledger.persistence.human_review import escalate_question,preview_question,close_question,list_pending
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        employee=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'))
        owner={**employee,'identity':IdentityReference('https://identity.example','owner')}
        job=submit(self.db,**employee,request_key='question',question='What is the deadline?',valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=datetime.now(UTC),context={})
        self.db.execute("UPDATE answer_jobs SET status='needs_review' WHERE id=%s",(job,))
        with self.assertRaises(PublicationRejected):
            escalate_question(self.db,**employee,job_id=job,reviewer_id='owner',consent=False)
        escalate_question(self.db,**employee,job_id=job,reviewer_id='owner',consent=True)
        self.assertEqual(list_pending(self.db,**owner)['questions'],[job])
        with self.assertRaises(PublicationRejected):
            preview_question(self.db,**{**owner,'identity':IdentityReference('https://identity.example','reviewer')},job_id=job)
        self.assertEqual(preview_question(self.db,**owner,job_id=job)['question'],'What is the deadline?')
        close_question(self.db,**owner,job_id=job,resolved=True,rationale='Asked policy team to clarify')
        self.assertEqual(list_pending(self.db,**owner)['questions'],[])
        self.assertEqual(self.db.execute('SELECT status FROM answer_jobs WHERE id=%s',(job,)).fetchone()[0],'needs_review')

    def test_connector_sync_revision_acl_and_cursor_fencing(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connectors import create_connection,sync_one,disconnect
        from ruleledger.ingestion.connector_contract import ChangePage,ResourceSnapshot,ConnectorRejected
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        connection_id=create_connection(self.db,**scope,provider='fixture',collection_id='library',identity_issuer='https://identity.example')
        args=dict(organization_id='a',connection_id=connection_id)
        class Adapter:
            provider='fixture'
            collection_id='library'
            callback=None
            def fetch_page(self,cursor):
                self.cursor=cursor
                if self.callback:
                    self.callback()
                return self.page
        adapter=Adapter()
        def active(revision,subjects=('staff',),payload=b'Rule text'):
            return ResourceSnapshot('doc','active',revision,'text/plain',payload,subjects)
        adapter.page=ChangePage('p1',(active('v1'),))
        self.assertTrue(sync_one(self.db,**args,adapter=adapter))
        source=self.db.execute("SELECT source_id FROM connector_resources WHERE connection_id=%s",(connection_id,)).fetchone()[0]
        self.assertEqual(self.db.execute('SELECT count(*) FROM ingestion_jobs WHERE source_id=%s',(source,)).fetchone()[0],1)
        adapter.page=ChangePage('p2',(active('v1',('owner',)),))
        self.assertTrue(sync_one(self.db,**args,adapter=adapter))
        self.assertEqual(adapter.cursor,'p1')
        self.assertEqual(self.db.execute('SELECT principal_id FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL',(source,)).fetchall(),[('owner',)])
        adapter.page=ChangePage('bad',(active('v1',payload=b'Changed same revision'),))
        with self.assertRaises(ValueError):
            sync_one(self.db,**args,adapter=adapter)
        self.assertEqual(self.db.execute('SELECT cursor FROM connector_connections WHERE id=%s',(connection_id,)).fetchone()[0],'p2')
        adapter.page=ChangePage('p3',(active('v2'),))
        self.assertTrue(sync_one(self.db,**args,adapter=adapter))
        self.assertEqual(self.db.execute('SELECT revision_id FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL',(source,)).fetchall(),[('v2',)])
        # A concurrent accepted page fences the older fetch.
        other=Adapter()
        other.page=ChangePage('p4',(ResourceSnapshot('doc','deleted'),))
        adapter.callback=lambda:sync_one(self.db,**args,adapter=other)
        adapter.page=ChangePage('stale',(active('v2'),))
        self.assertFalse(sync_one(self.db,**args,adapter=adapter))
        self.assertEqual(self.db.execute('SELECT status FROM connector_resources WHERE source_id=%s',(source,)).fetchone()[0],'deleted')
        self.assertEqual(self.db.execute('SELECT count(*) FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL',(source,)).fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM connector_changes WHERE connection_id=%s',(connection_id,)).fetchone()[0],3)
        disconnect(self.db,**scope,connection_id=connection_id)
        with self.assertRaises(ConnectorRejected):
            sync_one(self.db,**args,adapter=other)

    def test_microsoft_adapter_end_to_end_synthetic_sync(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connectors import create_connection,sync_one
        from ruleledger.ingestion.microsoft_drive import MicrosoftDriveAdapter,GraphError
        from test_microsoft_drive import Reader,Access,NEXT
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        connection_id=create_connection(self.db,organization_id='a',workspace_id='admissions',
            identity=IdentityReference('https://identity.example','owner'),provider='microsoft-drive',collection_id='drive1',identity_issuer='https://identity.example')
        reader=Reader()
        adapter=MicrosoftDriveAdapter(drive_id='drive1',reader=reader,access=Access())
        args=dict(organization_id='a',connection_id=connection_id,adapter=adapter)
        self.assertTrue(sync_one(self.db,**args))
        source=self.db.execute('SELECT source_id FROM connector_resources WHERE connection_id=%s',(connection_id,)).fetchone()[0]
        self.assertEqual(self.db.execute('SELECT principal_id FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL',(source,)).fetchall(),[('employee',)])
        reader.page={'value':[{'id':'doc','deleted':{}}],'@odata.deltaLink':NEXT}
        reader.metadata=GraphError(404)
        self.assertTrue(sync_one(self.db,**args))
        self.assertEqual(self.db.execute('SELECT status FROM connector_resources WHERE source_id=%s',(source,)).fetchone()[0],'deleted')
        self.assertEqual(self.db.execute('SELECT count(*) FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL',(source,)).fetchone()[0],0)

    def test_refresh_unchanged_connector_resource_revokes_access(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connectors import create_connection,sync_one,refresh_one
        from ruleledger.ingestion.microsoft_drive import MicrosoftDriveAdapter
        from test_microsoft_drive import Reader,Access,NEXT
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        connection_id=create_connection(self.db,organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'),
            provider='microsoft-drive',collection_id='drive1',identity_issuer='https://identity.example')
        reader=Reader()
        class MutableAccess(Access):
            allowed=True
            def subjects(self,**kwargs):
                return ('staff',) if self.allowed else ()
        access=MutableAccess()
        adapter=MicrosoftDriveAdapter(drive_id='drive1',reader=reader,access=access)
        args=dict(organization_id='a',connection_id=connection_id,adapter=adapter)
        self.assertTrue(sync_one(self.db,**args))
        source=self.db.execute('SELECT source_id FROM connector_resources WHERE connection_id=%s',(connection_id,)).fetchone()[0]
        self.assertFalse(refresh_one(self.db,**args))
        self.db.execute("UPDATE connector_resources SET observed_at=now()-interval '6 minutes' WHERE source_id=%s",(source,))
        access.allowed=False
        self.assertTrue(refresh_one(self.db,**args))
        self.assertEqual(self.db.execute('SELECT cursor,generation FROM connector_connections WHERE id=%s',(connection_id,)).fetchone(),(NEXT,2))
        self.assertEqual(self.db.execute('SELECT count(*) FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL',(source,)).fetchone()[0],0)
        self.db.execute("UPDATE connector_resources SET observed_at=now()-interval '6 minutes' WHERE source_id=%s",(source,))
        access.allowed=True
        self.assertTrue(refresh_one(self.db,**args))
        self.assertEqual(self.db.execute('SELECT count(*) FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL',(source,)).fetchone()[0],1)

    def test_connector_schedule_recovery_and_throttle(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connectors import create_connection,disconnect
        from ruleledger.persistence.connector_scheduler import claim,finish,tick,health
        from ruleledger.ingestion.microsoft_drive import MicrosoftDriveAdapter,GraphError
        from test_microsoft_drive import Reader,Access,NEXT
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        conn_id=create_connection(self.db,**scope,provider='microsoft-drive',collection_id='drive1',identity_issuer='https://identity.example')
        self.db.execute("UPDATE connector_schedules SET next_refresh_at=now()+interval '1 minute' WHERE connection_id=%s",(conn_id,))
        old=claim(self.db,'a')
        self.assertEqual(old.kind,'sync')
        self.assertIsNone(claim(self.db,'a'))
        self.db.execute("UPDATE connector_schedules SET lease_until=now()-interval '1 second' WHERE connection_id=%s",(conn_id,))
        reader=Reader()
        adapter=MicrosoftDriveAdapter(drive_id='drive1',reader=reader,access=Access())
        factory=lambda org,cid:adapter
        self.assertTrue(tick(self.db,'a',adapter_factory=factory))
        self.assertFalse(finish(self.db,old,worked=True))
        self.assertEqual(self.db.execute('SELECT cursor FROM connector_connections WHERE id=%s',(conn_id,)).fetchone()[0],NEXT)
        self.db.execute("UPDATE connector_schedules SET next_sync_at=now()-interval '1 second' WHERE connection_id=%s",(conn_id,))
        reader.page=GraphError(429,120)
        self.assertTrue(tick(self.db,'a',adapter_factory=factory))
        state=health(self.db,**scope)[0]
        self.assertEqual((state['last_error'],state['sync_failures']),('throttled',1))
        self.assertTrue(self.db.execute("SELECT blocked_until>now()+interval '100 seconds' FROM connector_schedules WHERE connection_id=%s",(conn_id,)).fetchone()[0])
        self.assertIsNone(claim(self.db,'a'))
        with self.assertRaises(PublicationRejected):
            health(self.db,**{**scope,'identity':IdentityReference('https://identity.example','staff')})
        disconnect(self.db,**scope,connection_id=conn_id)
        self.db.execute("UPDATE connector_schedules SET blocked_until=now(),next_sync_at=now() WHERE connection_id=%s",(conn_id,))
        self.assertIsNone(claim(self.db,'a'))

    def test_automatic_extraction_to_owner_queue(self):
        from ruleledger.ai.governance import Route
        from ruleledger.ingestion.intake import register_revision,process_one as parse_one
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.extraction_jobs import configure,discover,claim,finish,process_one,pending_proposals
        from test_extraction import FixtureModel
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        owner=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        model=FixtureModel([dict(kind='rule',statement='Deadline is November 30.',locator='line:1',quote='Deadline is November 30.',effective_date_hint=None)])
        route=Route(model.model_id,100,100,2,3)
        register_revision(self.db,organization_id='a',workspace_id='admissions',source_id='automatic',origin_uri='synthetic:auto',revision_id='v1',media_type='text/plain',payload=b'Deadline is November 30.')
        self.assertTrue(parse_one(self.db,'a'))
        self.assertEqual(discover(self.db,'a'),0)
        configure(self.db,**owner,model_id=model.model_id,enabled=True)
        self.assertEqual(discover(self.db,'a'),0)
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','automatic','v1','owner',now()+interval '1 day',NULL)")
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',10000,20)")
        self.assertEqual(discover(self.db,'a'),1)
        self.assertEqual(discover(self.db,'a'),0)
        old=claim(self.db,'a')
        self.assertIsNone(claim(self.db,'a'))
        self.db.execute("UPDATE extraction_jobs SET lease_until=now()-interval '1 second' WHERE source_id='automatic'")
        self.assertTrue(process_one(self.db,'a',route=route,model=model))
        self.assertFalse(finish(self.db,old,'needs_review'))
        self.assertEqual(model.calls,1)
        self.assertEqual(self.db.execute("SELECT status FROM extraction_jobs WHERE source_id='automatic'").fetchone()[0],'ready')
        self.assertEqual(self.db.execute("SELECT count(*) FROM inference_usage WHERE stage='extract' AND status='completed'").fetchone()[0],1)
        self.assertEqual(pending_proposals(self.db,**owner)[0]['statement'],'Deadline is November 30.')
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],0)
        with self.assertRaises(PublicationRejected):
            pending_proposals(self.db,**{**owner,'identity':IdentityReference('https://identity.example','staff')})
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE source_id='automatic'")
        self.assertEqual(pending_proposals(self.db,**owner),[])

    def test_automatic_extraction_policy_change_fences_model_result(self):
        from ruleledger.ai.governance import Route
        from ruleledger.ingestion.intake import register_revision,process_one as parse_one
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.extraction_jobs import configure,discover,process_one
        from test_extraction import FixtureModel
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        owner=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        class PausingModel(FixtureModel):
            def complete(inner,system,document):
                configure(self.db,**owner,model_id=inner.model_id,enabled=False)
                return super().complete(system,document)
        model=PausingModel([])
        route=Route(model.model_id,100,100,2,3)
        configure(self.db,**owner,model_id=model.model_id,enabled=True)
        register_revision(self.db,organization_id='a',workspace_id='admissions',source_id='automatic',origin_uri='synthetic:auto',revision_id='v1',media_type='text/plain',payload=b'Rule')
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','automatic','v1','owner',now()+interval '1 day',NULL)")
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',10000,20)")
        self.assertTrue(parse_one(self.db,'a'))
        self.assertEqual(discover(self.db,'a'),1)
        self.assertFalse(process_one(self.db,'a',route=route,model=model))
        self.assertEqual(self.db.execute('SELECT status FROM extraction_jobs').fetchone()[0],'superseded')
        self.assertEqual(self.db.execute('SELECT count(*) FROM extraction_runs').fetchone()[0],0)
        self.assertEqual(discover(self.db,'a'),0)

    def test_worker_end_to_end_synthetic_product_flow(self):
        from contextlib import contextmanager
        from datetime import UTC,datetime
        from ruleledger.ai.governance import Route
        from ruleledger.ingestion.connector_contract import ChangePage,ResourceSnapshot
        from ruleledger.ingestion.proposals import stage_candidate
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connectors import create_connection
        from ruleledger.persistence.extraction_jobs import configure,pending_proposals
        from ruleledger.persistence.human_review import assign_candidate,preview_candidate,decide_candidate
        from ruleledger.persistence.answer_jobs import submit,get_result
        from ruleledger.worker import Worker,WorkerConfig
        from test_extraction import FixtureModel
        from test_hybrid import FixtureEmbedding
        from test_verified_answers import Stage
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        scope=dict(organization_id='a',workspace_id='admissions')
        owner=dict(**scope,identity=IdentityReference('https://identity.example','owner'))
        reviewer=dict(**scope,identity=IdentityReference('https://identity.example','reviewer'))
        employee=dict(**scope,identity=IdentityReference('https://identity.example','staff'))
        connection_id=create_connection(self.db,**owner,provider='fixture',collection_id='library',identity_issuer='https://identity.example')
        self.db.execute("UPDATE connector_schedules SET next_refresh_at=now()+interval '1 minute' WHERE connection_id=%s",(connection_id,))
        class Adapter:
            provider='fixture'
            collection_id='library'
            def fetch_page(self,cursor):
                return ChangePage('next',(ResourceSnapshot('doc','active','v1','text/plain',b'Deadline is November 30.',('owner','reviewer','staff')),))
        extraction=FixtureModel([dict(kind='rule',statement='Deadline is November 30.',locator='line:1',quote='Deadline is November 30.',effective_date_hint=None)])
        configure(self.db,**owner,model_id=extraction.model_id,enabled=True)
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',100000,20)")
        class MeteredEmbedding(FixtureEmbedding):
            def embed_with_usage(self,text):
                return self.embed(text),5
        models=dict(embedding=MeteredEmbedding(),rerank=Stage('rank',lambda p:[p['claims'][0]['id']]),
            generate=Stage('gen',lambda p:[{'text':'November 30.','version_ids':[p['claims'][0]['id']]}]),
            verify=Stage('verify',{'sentences':['supported'],'complete':True}))
        routes={stage:Route(m.model_id,100,0 if stage=='embedding' else 100,2,0 if stage=='embedding' else 3) for stage,m in models.items()}
        @contextmanager
        def connect():
            yield self.db
        worker=Worker(WorkerConfig('a',connect,lambda org,cid:Adapter(),Route(extraction.model_id,100,100,2,3),extraction,routes,models))
        self.assertTrue(worker.pass_once())
        proposals=pending_proposals(self.db,**owner)
        self.assertEqual(len(proposals),1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],0)
        candidate=stage_candidate(self.db,**scope,proposal_id=proposals[0]['proposal_id'],owner_id='owner',claim_id='deadline',
            confirmed_statement='Deadline is November 30.',valid_from=datetime(2026,11,1,tzinfo=UTC))
        assign_candidate(self.db,**owner,candidate_id=candidate,reviewer_id='submitter',rationale='Independent review')
        preview=preview_candidate(self.db,**reviewer,candidate_id=candidate)
        passage=preview['passages'][0]
        block=self.db.execute('SELECT content FROM canonical_blocks WHERE source_id=%s AND revision_id=%s AND locator=%s',
                              (passage['source_id'],passage['revision_id'],passage['locator'])).fetchone()[0]
        self.assertEqual(passage['text'],block)  # the reviewer reads the actual passage, not just its location
        self.assertIsNone(passage['ocr_confidence'])  # typed text, not read from a scan
        self.assertEqual(preview_candidate(self.db,**reviewer,candidate_id=candidate)['decision_digest'],preview['decision_digest'])
        decide_candidate(self.db,**reviewer,candidate_id=candidate,decision_digest=preview['decision_digest'],approve=True,rationale='Confirmed')
        known=self.db.execute('SELECT recorded_at FROM publications').fetchone()[0]
        job=submit(self.db,**employee,request_key='date',question='What is the deadline?',valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=known,context={})
        self.assertTrue(worker.pass_once())
        response=get_result(self.db,**employee,job_id=job)
        self.assertEqual(response['status'],'answered')
        self.assertEqual(response['answer']['sentences'][0]['text'],'November 30.')
        self.assertEqual(sum(s['errors'] for s in worker.metrics().values()),0)
        # extraction, the index stage embedding the published rule, and the four answer stages
        self.assertEqual(self.db.execute("SELECT count(*) FROM inference_usage WHERE status='completed'").fetchone()[0],6)
        self.assertEqual(self.db.execute('SELECT count(*) FROM claim_embeddings').fetchone()[0],1)
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='employee'")
        self.assertEqual(get_result(self.db,**employee,job_id=job),{'status':'unavailable'})

    def test_object_backed_connector_and_parser(self):
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.connectors import create_connection,sync_one
        from ruleledger.ingestion.connector_contract import ChangePage,ResourceSnapshot
        from ruleledger.ingestion.intake import process_one
        from ruleledger.ingestion.evidence_objects import S3EvidenceStore
        from test_evidence_objects import FixtureS3
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        connection_id=create_connection(self.db,organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'),
            provider='fixture',collection_id='library',identity_issuer='https://identity.example')
        class Adapter:
            provider='fixture'
            collection_id='library'
            def fetch_page(self,cursor):
                return ChangePage('next',(ResourceSnapshot('doc','active','v1','text/plain',b'Rule',('owner',)),))
        client=FixtureS3()
        store=S3EvidenceStore(client,organization_id='a',bucket='synthetic-evidence',account_id='000000000000',region='ap-south-1',enabled=True)
        args=dict(organization_id='a',connection_id=connection_id,adapter=Adapter(),object_store=store)
        self.assertTrue(sync_one(self.db,**args))
        self.assertTrue(sync_one(self.db,**args))
        self.assertEqual(client.puts,1)
        self.assertEqual(self.db.execute('SELECT payload,object_version,object_size FROM revision_payloads').fetchone(),(None,'v1',4))
        self.assertTrue(process_one(self.db,'a',object_store=store))
        self.assertEqual(self.db.execute('SELECT content FROM canonical_blocks').fetchone()[0],'Rule')
        self.assertEqual(self.db.execute('SELECT status FROM ingestion_jobs').fetchone()[0],'parsed')

    def test_catalog_and_authority_conflict_inspection(self):
        from ruleledger.persistence.catalog import register_catalog_claim,set_source_authority,inspect_candidate_conflicts
        from ruleledger.ingestion.extraction import ExtractionRejected
        args = dict(organization_id='a',workspace_id='admissions',owner_id='owner',topic='Admissions',label='Application deadline',applicability={})
        claim = register_catalog_claim(self.db,**args)
        self.assertEqual(register_catalog_claim(self.db,**{**args,'label':'APPLICATION-DEADLINE'}),claim)
        self.assertNotEqual(register_catalog_claim(self.db,**{**args,'applicability':{'program':'graduate'}}),claim)
        with self.assertRaises(ExtractionRejected):
            register_catalog_claim(self.db,**{**args,'owner_id':'employee'})
        self.db.execute('UPDATE candidates SET claim_id=%s WHERE id=%s',(claim,'c1'))
        self._publish()
        self._candidate('c2')
        self.db.execute("UPDATE candidates SET claim_id=%s,statement='deadline is December 5' WHERE id='c2'",(claim,))
        set_source_authority(self.db,organization_id='a',workspace_id='admissions',owner_id='owner',source_id='policy',revision_id='v1',rank=10,rationale='Approved institutional policy')
        preview = inspect_candidate_conflicts(self.db,organization_id='a',workspace_id='admissions',candidate_id='c2',reviewer_id='owner')
        self.assertEqual(preview['overlaps'][0]['relation'],'unclear')
        self.assertEqual(preview['source_ranks'],[('policy',10)])
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],1)

    def test_conflict_comparison_requires_prior_evidence_access(self):
        from ruleledger.persistence.catalog import inspect_candidate_conflicts
        self._publish()
        self._candidate('c2')
        self.db.execute("INSERT INTO source_revisions VALUES ('a','policy','v2',repeat('c',64),now())")
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','policy','v2','owner',now()+interval '1 day',NULL)")
        self.db.execute("UPDATE candidate_evidence SET revision_id='v2' WHERE candidate_id='c2'")
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='owner' AND revision_id='v1'")
        with self.assertRaises(PublicationRejected):
            inspect_candidate_conflicts(self.db,organization_id='a',workspace_id='admissions',candidate_id='c2',reviewer_id='owner')

    def _register_ingestion(self, **overrides):
        from ruleledger.ingestion.intake import register_revision
        args = dict(organization_id='a',workspace_id='admissions',source_id='new-policy',
                    origin_uri='synthetic:new-policy',revision_id='rev-1',media_type='text/markdown',
                    payload=b'# Policy\n\nDeadline is November 30.')
        return register_revision(self.db, **{**args,**overrides})

    def test_ingestion_idempotency_and_parse(self):
        from ruleledger.ingestion.intake import IntakeRejected, claim_job, process_one
        self.assertTrue(self._register_ingestion())
        self.assertFalse(self._register_ingestion())
        with self.assertRaises(IntakeRejected):
            self._register_ingestion(payload=b'Different content')
        self.assertIsNone(claim_job(self.db,'b'))
        self.assertTrue(process_one(self.db,'a'))
        self.assertFalse(process_one(self.db,'a'))
        self.assertEqual(self.db.execute('SELECT status,attempts FROM ingestion_jobs').fetchone(),('parsed',1))
        self.assertEqual(self.db.execute('SELECT locator FROM canonical_blocks ORDER BY ordinal').fetchall(),[('line:1',),('line:3',)])
        self.assertEqual(self.db.execute('SELECT heading_level,section_path FROM canonical_blocks ORDER BY ordinal').fetchall(),
                         [(1,[]),(None,['Policy'])])
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM revision_access_grants WHERE source_id='new-policy'").fetchone()[0],0)

    def test_ingestion_extraction_and_independent_review(self):
        from datetime import UTC, date, datetime
        from ruleledger.ingestion.intake import process_one
        from ruleledger.ingestion.proposals import extract_revision, stage_candidate
        from ruleledger.ingestion.extraction import ExtractionRejected
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.knowledge_read import read_claim
        from ruleledger.persistence.catalog import register_catalog_claim, mapping_hints
        from test_extraction import FixtureModel
        self._register_ingestion()
        process_one(self.db,'a')
        model = FixtureModel([dict(kind='rule',statement='Deadline is November 30.',locator='line:3',
                                  quote='Deadline is November 30.',effective_date_hint=None,parameter='application deadline',
                                  effective_phrase='November 30',
                                  typed_value={'type':'date','text':'November 30'},scope={'Programme':'MBA'}),
                              dict(kind='rule',statement='Invented',locator='line:3',quote='Not in the source',effective_date_hint=None)])
        args = dict(organization_id='a',workspace_id='admissions',source_id='new-policy',revision_id='rev-1',actor_id='owner',model=model)
        with self.assertRaises(ExtractionRejected):
            extract_revision(self.db,**args)
        self.assertEqual(model.calls,0)
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','new-policy','rev-1','owner',now()+interval '1 day',NULL),('a','new-policy','rev-1','submitter',now()+interval '1 day',NULL),('a','new-policy','rev-1','employee',now()+interval '1 day',NULL)")
        run = extract_revision(self.db,**args)
        self.assertEqual(extract_revision(self.db,**args),run)
        self.assertEqual(model.calls,1)
        proposal = self.db.execute('SELECT id,effective_date_hint FROM extraction_proposals').fetchone()
        from ruleledger.domain.dates import resolve, time_zone
        received = self.db.execute("SELECT received_at FROM source_revisions WHERE source_id='new-policy'").fetchone()[0]
        expected = resolve('November 30', received, time_zone('Asia/Kolkata'))
        self.assertEqual(self.db.execute('SELECT effective_date_hint,effective_phrase,effective_basis,effective_reference FROM extraction_proposals').fetchone(),
                         (expected.date,'November 30','resolved',received))  # nearest November 30 to when the document arrived
        self.assertEqual(self.db.execute('SELECT typed_value,scope_hint,parameter FROM extraction_proposals').fetchone(),
                         ({'type':'date','text':'November 30'},{'programme':'MBA'},'application deadline'))
        self.assertEqual(self.db.execute('SELECT rejected_items FROM extraction_runs').fetchone(),(1,))  # invented quote dropped
        self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],0)
        from ruleledger.api.governance import start_of_day
        with self.db.cursor() as cur:
            self.assertEqual(start_of_day(cur,('a','admissions'),date(2026,12,7)),datetime(2026,12,6,18,30,tzinfo=UTC))  # midnight in India
            self.db.execute("UPDATE workspaces SET time_zone='Europe/London' WHERE organization_id='a' AND id='admissions'")
            self.assertEqual(start_of_day(cur,('a','admissions'),date(2026,12,7)),datetime(2026,12,7,0,0,tzinfo=UTC))
            self.db.execute("UPDATE workspaces SET time_zone='Asia/Kolkata' WHERE organization_id='a' AND id='admissions'")
        claim_id = register_catalog_claim(self.db,organization_id='a',workspace_id='admissions',owner_id='owner',
            topic='Admissions',label='Deadline',applicability={})
        candidate = stage_candidate(self.db,organization_id='a',workspace_id='admissions',proposal_id=proposal[0],
            owner_id='owner',claim_id=claim_id,confirmed_statement='Deadline is November 30.',valid_from=datetime(2026,11,1,tzinfo=UTC))
        self.assertEqual(self.db.execute('SELECT typed_value FROM candidates WHERE id=%s',(candidate,)).fetchone(),
                         ({'type':'date','text':'November 30'},))  # model value carried, owner may override
        with self.assertRaises(PublicationRejected):
            self._publish(candidate,reviewer_id='owner')
        publication = self._publish(candidate,reviewer_id='submitter')
        known = self.db.execute('SELECT recorded_at FROM publications WHERE id=%s',(publication,)).fetchone()[0]
        answer = read_claim(self.db,organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'),
            claim_id=claim_id,valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=known,context={})
        self.assertEqual(answer['statement'],'Deadline is November 30.')
        self.assertEqual(answer['evidence'][0]['locator'],'line:3')
        self.assertEqual(mapping_hints(self.db,organization_id='a',workspace_id='admissions',owner_id='owner',proposal_id=proposal[0])[0].claim_id,claim_id)

    def test_ingestion_distinct_revisions_and_unsupported_format(self):
        from ruleledger.ingestion.intake import process_one
        self.assertTrue(self._register_ingestion())
        self.assertTrue(self._register_ingestion(revision_id='rev-2'))
        self.assertTrue(self._register_ingestion(source_id='binary',origin_uri='synthetic:binary',media_type='application/octet-stream',payload=b'unsupported'))
        for _ in range(3):
            self.assertTrue(process_one(self.db,'a'))
        self.assertEqual(self.db.execute("SELECT count(*) FROM ingestion_jobs WHERE status='parsed'").fetchone()[0],2)
        self.assertEqual(self.db.execute("SELECT status FROM ingestion_jobs WHERE source_id='binary'").fetchone()[0],'needs_review')
        self.assertEqual(self.db.execute("SELECT count(*) FROM canonical_blocks WHERE source_id='binary'").fetchone()[0],0)

    def test_csv_worker_stores_table_rows(self):
        from ruleledger.ingestion.intake import process_one
        self._register_ingestion(media_type='text/csv',payload=b'Rule,Value\nDeadline,30 November')
        self.assertTrue(process_one(self.db,'a'))
        self.assertEqual(self.db.execute("SELECT kind,locator FROM canonical_blocks ORDER BY ordinal").fetchall(),
                         [('table_row','row:1'),('table_row','row:2')])

    def test_ingestion_expired_lease_is_fenced(self):
        from ruleledger.ingestion.blocks import parse_text
        from ruleledger.ingestion.intake import claim_job, finish_job
        self._register_ingestion()
        first = claim_job(self.db,'a')
        self.db.execute("UPDATE ingestion_jobs SET lease_until=now()-interval '1 second'")
        second = claim_job(self.db,'a')
        self.assertNotEqual(first.token,second.token)
        self.assertFalse(finish_job(self.db,first,blocks=parse_text(first.payload,first.media_type)))
        self.assertTrue(finish_job(self.db,second,blocks=parse_text(second.payload,second.media_type)))
        self.assertEqual(self.db.execute('SELECT status,attempts FROM ingestion_jobs').fetchone(),('parsed',2))

    def test_ingestion_exhausted_lease_is_terminal(self):
        from ruleledger.ingestion.intake import claim_job
        self._register_ingestion()
        for _ in range(3):
            self.assertIsNotNone(claim_job(self.db,'a'))
            self.db.execute("UPDATE ingestion_jobs SET lease_until=now()-interval '1 second'")
        self.assertIsNone(claim_job(self.db,'a'))
        self.assertEqual(self.db.execute('SELECT status,attempts FROM ingestion_jobs').fetchone(),('failed',3))

    def test_answer_api_role_identity_fence_and_queue_limit(self):
        from datetime import UTC,datetime
        from psycopg import sql
        from ruleledger.api.database import READ_TABLES,_REQUEST_COLUMNS,check_answer_role
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.answer_jobs import submit,list_jobs,QueueLimit
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'))
        request=dict(question='Synthetic question',valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=datetime(2026,11,26,tzinfo=UTC),context={})
        other=submit(self.db,**{**scope,'identity':IdentityReference('https://identity.example','owner')},**request,request_key='owner')
        role=sql.Identifier('ruleledger_api_'+uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema),role))
            tables=sql.SQL(',').join(sql.Identifier(t) for t in (*READ_TABLES,'answer_jobs'))
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(tables,role))
            self.db.execute(sql.SQL('GRANT INSERT ({}) ON answer_jobs TO {}').format(sql.SQL(',').join(sql.Identifier(c) for c in _REQUEST_COLUMNS),role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            self.db.execute("SELECT set_config('ruleledger.organization_id','a',false),set_config('ruleledger.request_issuer','https://identity.example',false),set_config('ruleledger.request_subject','staff',false)")
            check_answer_role(self.db)
            first=submit(self.db,**scope,**request,request_key='first')
            for i in range(19):
                submit(self.db,**scope,**request,request_key=f'job-{i}')
            with self.assertRaises(QueueLimit):
                submit(self.db,**scope,**request,request_key='over-limit')
            self.assertEqual(submit(self.db,**scope,**request,request_key='first'),first)
            self.assertEqual(len(list_jobs(self.db,**scope)),20)
            self.assertEqual(self.db.execute('SELECT count(*) FROM answer_jobs WHERE id=%s',(other,)).fetchone()[0],0)
            self.db.execute('RESET ROLE')
            self.db.execute(sql.SQL('GRANT UPDATE(status) ON answer_jobs TO {}').format(role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            with self.assertRaises(RuntimeError):
                check_answer_role(self.db)
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute("SELECT set_config('ruleledger.organization_id','',false),set_config('ruleledger.request_issuer','',false),set_config('ruleledger.request_subject','',false)")
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))

    def test_governance_role_publication_workflow(self):
        from datetime import UTC,datetime
        from psycopg import sql
        from ruleledger.api.governance_database import TABLES,INSERT,UPDATE,check_governance_role
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.human_review import assign_candidate,preview_candidate,decide_candidate
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.connector_onboarding import request_microsoft_drive,decide_admin_review
        self.db.execute("INSERT INTO identity_bindings VALUES ('a','https://identity.example','owner','owner',true),('a','https://identity.example','reviewer','submitter',true)")
        scope=dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','owner'))
        role=sql.Identifier('ruleledger_governance_'+uuid4().hex)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema),role))
            self.db.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(t) for t in TABLES),role))
            for action,grants in (('INSERT',INSERT),('UPDATE',UPDATE)):
                for table,cols in grants.items():
                    self.db.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(action),sql.SQL(',').join(sql.Identifier(c) for c in cols),sql.Identifier(table),role))
            self.db.execute(sql.SQL('SET ROLE {}').format(role))
            self.db.execute("SELECT set_config('ruleledger.organization_id','a',false)")
            check_governance_role(self.db)
            req=request_microsoft_drive(self.db,**scope,collection_id='b!role-test',authorized=True)
            decision=decide_admin_review(self.db,**dict(scope,identity=IdentityReference('https://identity.example','reviewer')),admin_subjects=('reviewer',),admin_issuer='https://identity.example',request_id=req['request_id'],approved=True,consent_verified=True,collection_verified=True,identity_mapping_verified=True)
            self.assertEqual(decision['status'],'awaiting_broker_validation')
            with self.assertRaises(Exception):
                self.db.execute('UPDATE connector_admin_reviews SET approved=false')
            claim=register_catalog_claim(self.db,organization_id='a',workspace_id='admissions',owner_id='owner',topic='Admissions',label='New rule',applicability={})
            self.assertTrue(claim)
            assign_candidate(self.db,**scope,candidate_id='c1',reviewer_id='owner',rationale='Review')
            preview=preview_candidate(self.db,**scope,candidate_id='c1')
            self.assertTrue(decide_candidate(self.db,**scope,candidate_id='c1',decision_digest=preview['decision_digest'],approve=True,rationale='Confirmed'))
            self.assertEqual(self.db.execute('SELECT count(*) FROM publications').fetchone()[0],1)
            with self.assertRaises(Exception):
                self.db.execute("UPDATE principals SET organization_id='a' WHERE id='owner'")
            self.assertEqual(self.db.execute("SELECT count(*) FROM principals WHERE organization_id='b'").fetchone()[0],0)
        finally:
            self.db.execute('RESET ROLE')
            self.db.execute("SELECT set_config('ruleledger.organization_id','',false)")
            self.db.execute(sql.SQL('DROP OWNED BY {}').format(role))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role))

    def test_organization_row_security_for_non_owner(self):
        from psycopg import sql
        role = 'ruleledger_read_' + uuid4().hex
        role_ident = sql.Identifier(role)
        self.db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS').format(role_ident))
        try:
            self.db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(self.schema), role_ident))
            self.db.execute(sql.SQL('GRANT SELECT ON principals TO {}').format(role_ident))
            with self.db.transaction():
                self.db.execute(sql.SQL('SET LOCAL ROLE {}').format(role_ident))
                self.assertTrue(self.db.execute("SELECT row_security_active('principals')").fetchone()[0])
                self.db.execute("SELECT set_config('ruleledger.organization_id','a',true)")
                self.assertEqual(self.db.execute('SELECT DISTINCT organization_id FROM principals').fetchall(), [('a',)])
        finally:
            self.db.execute(sql.SQL('REVOKE SELECT ON principals FROM {}').format(role_ident))
            self.db.execute(sql.SQL('REVOKE USAGE ON SCHEMA {} FROM {}').format(sql.Identifier(self.schema), role_ident))
            self.db.execute(sql.SQL('DROP ROLE {}').format(role_ident))

    def test_reviewer_requires_current_evidence_grant(self):
        digest = review_candidate(self.db, organization_id='a', workspace_id='admissions',
                                  candidate_id='c1', reviewer_id='owner')[2]
        self.db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id='owner'")
        with self.assertRaises(PublicationRejected):
            self._publish(digest=digest)
        self.assertEqual(self.db.execute("SELECT count(*) FROM publications").fetchone()[0], 0)

    def test_permission_aware_read_and_revocation(self):
        from datetime import UTC, datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.knowledge_read import read_claim
        self._publish()
        known = self.db.execute("SELECT recorded_at FROM publications").fetchone()[0]
        args = dict(organization_id='a', workspace_id='admissions', identity=IdentityReference('https://identity.example','staff'),
                    claim_id='deadline', valid_at=datetime(2026,11,15,tzinfo=UTC), known_at=known, context={})
        result = read_claim(self.db, **args)
        self.assertEqual(result['statement'], 'deadline is November 30')
        self.assertEqual(result['evidence'][0]['revision_id'], 'v1')
        self.assertIsNone(read_claim(self.db, **{**args,'workspace_id':'finance'}))
        self.assertIsNone(read_claim(self.db, **{**args,'organization_id':'b'}))
        self.assertIsNone(read_claim(self.db, **{**args,'identity':IdentityReference('https://identity.example','unknown')}))
        self.db.execute("UPDATE revision_access_grants SET expires_at=now()-interval '1 second' WHERE principal_id='employee'")
        self.assertIsNone(read_claim(self.db, **args))
        self.db.execute("UPDATE revision_access_grants SET expires_at=now()+interval '1 day',revoked_at=now() WHERE principal_id='employee'")
        self.assertIsNone(read_claim(self.db, **args))

    def test_all_evidence_revisions_required(self):
        from datetime import UTC, datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.knowledge_read import read_claim
        self.db.execute("INSERT INTO source_revisions VALUES ('a','policy','v2',repeat('c',64),now())")
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','admissions','c1','policy','v2','section 3')")
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','policy','v2','owner',now()+interval '1 day',NULL)")
        self._publish()
        known = self.db.execute("SELECT recorded_at FROM publications").fetchone()[0]
        args = dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'),
                    claim_id='deadline',valid_at=datetime(2026,11,15,tzinfo=UTC),known_at=known,context={})
        self.assertIsNone(read_claim(self.db, **args))
        self.db.execute("INSERT INTO revision_access_grants VALUES ('a','policy','v2','employee',now()+interval '1 day',NULL)")
        self.assertEqual(len(read_claim(self.db, **args)['evidence']),2)
        self.db.execute("UPDATE workspace_memberships SET active=false WHERE principal_id='employee'")
        self.assertIsNone(read_claim(self.db, **args))
        self.db.execute("UPDATE workspace_memberships SET active=true WHERE principal_id='employee'")
        self.db.execute("UPDATE identity_bindings SET active=false WHERE principal_id='employee'")
        self.assertIsNone(read_claim(self.db, **args))

    def test_overlap_rolls_back(self):
        from psycopg.errors import ExclusionViolation
        self._publish()
        self._candidate('c2')
        with self.assertRaises(ExclusionViolation):
            self._publish('c2')
        self.assertEqual(self.db.execute("SELECT count(*) FROM publications").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM version_evidence").fetchone()[0], 1)

    def test_stale_review(self):
        digest = review_candidate(self.db, organization_id='a', workspace_id='admissions',
                                  candidate_id='c1', reviewer_id='owner')[2]
        self.db.execute("UPDATE candidates SET statement='changed' WHERE organization_id='a' AND id='c1'")
        with self.assertRaises(PublicationRejected):
            self._publish(digest=digest)
        self.assertEqual(self.db.execute("SELECT count(*) FROM publications").fetchone()[0], 0)

    def test_future_supersession(self):
        self._publish()
        old_id = self.db.execute("SELECT id FROM claim_versions").fetchone()[0]
        self._candidate('c2')
        self.db.execute("""UPDATE candidates SET statement='next rule', valid_from='2026-12-01T00:00:00Z',
                        replaces_version_id=%s WHERE id='c2'""", (old_id,))
        self._publish('c2')
        rows = self.db.execute("""SELECT statement,valid_to FROM claim_versions WHERE retracted_at IS NULL
            ORDER BY valid_from""").fetchall()
        self.assertEqual([r[0] for r in rows], ['deadline is November 30', 'next rule'])
        self.assertEqual(rows[0][1].isoformat(), '2026-12-01T00:00:00+00:00')
        self.assertIsNone(rows[1][1])

    def test_retroactive_replacement_preserves_history(self):
        self._publish()
        old_id, old_recorded = self.db.execute("SELECT id, recorded_at FROM claim_versions").fetchone()
        self._candidate('c2')
        self.db.execute("""UPDATE candidates SET statement='revised deadline', valid_from='2026-11-10T00:00:00Z',
                        valid_to='2026-11-20T00:00:00Z', replaces_version_id=%s WHERE id='c2'""", (old_id,))
        publication = self._publish('c2')
        self.assertEqual(self._publish('c2'), publication)
        new_recorded = self.db.execute("SELECT recorded_at FROM publications WHERE id=%s", (publication,)).fetchone()[0]
        def statement_at(day, known):
            return self.db.execute("""SELECT statement FROM claim_versions WHERE organization_id='a'
                AND workspace_id='admissions' AND claim_id='deadline'
                AND tstzrange(valid_from,valid_to,'[)') @> %s::timestamptz
                AND tstzrange(recorded_at,retracted_at,'[)') @> %s::timestamptz""",
                (f'2026-11-{day:02d}T00:00:00Z', known)).fetchone()[0]
        self.assertEqual(statement_at(15, old_recorded), 'deadline is November 30')
        self.assertEqual(statement_at(15, new_recorded), 'revised deadline')
        self.assertEqual(statement_at(5, new_recorded), 'deadline is November 30')
        self.assertEqual(statement_at(20, new_recorded), 'deadline is November 30')
        from datetime import UTC, datetime
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.knowledge_read import search_claims
        search_args = dict(organization_id='a',workspace_id='admissions',identity=IdentityReference('https://identity.example','staff'),
            question='deadline',valid_at=datetime(2026,11,15,tzinfo=UTC),context={})
        self.assertEqual(search_claims(self.db,**search_args,known_at=old_recorded)[0]['statement'],'deadline is November 30')
        self.assertEqual(search_claims(self.db,**search_args,known_at=new_recorded)[0]['statement'],'revised deadline')
        self.assertEqual(self.db.execute("SELECT count(*) FROM claim_versions WHERE predecessor_version_id=%s", (old_id,)).fetchone()[0], 3)
        self.assertEqual(self.db.execute("SELECT count(*) FROM version_evidence").fetchone()[0], 4)
        self._candidate('c3')
        self.db.execute("UPDATE candidates SET replaces_version_id=%s WHERE id='c3'", (old_id,))
        with self.assertRaises(PublicationRejected):
            self._publish('c3')
