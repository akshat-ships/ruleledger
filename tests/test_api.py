"""Synthetic signed-token and API contract checks; no external identity calls."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import importlib.util
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('jwt') and importlib.util.find_spec('fastapi'),
                     'API dependencies not installed')
class ApiTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from fastapi.testclient import TestClient
        from ruleledger.api.config import Settings
        from ruleledger.api.main import create_app
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        self.settings = Settings('a', 'https://identity.example', 'ruleledger-api', public, 'not-used')
        @contextmanager
        def connection(_settings):
            yield object()
        self.client = TestClient(create_app(self.settings, connection_factory=connection))

    def token(self, **overrides):
        import jwt
        now = datetime.now(UTC)
        claims = dict(iss=self.settings.issuer, aud=self.settings.audience, sub='staff',
                      iat=now, exp=now + timedelta(minutes=5))
        claims.update(overrides)
        return jwt.encode(claims, self.key, algorithm='RS256', headers={'typ':'at+jwt'})

    def request(self, token=None):
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        return self.client.post('/v1/workspaces/admissions/claims/deadline/lookup', headers=headers,
                                json={'valid_at':'2026-11-15T00:00:00Z','known_at':'2026-11-26T00:00:00Z'})

    def test_authenticated_lookup_uses_configured_organization(self):
        with patch('ruleledger.api.main.read_claim', return_value={'statement':'synthetic rule'}) as reader:
            result = self.request(self.token())
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers['Cache-Control'], 'no-store')
            self.assertEqual(reader.call_args.kwargs['organization_id'], 'a')
            self.assertEqual(reader.call_args.kwargs['identity'].subject, 'staff')

    def test_microsoft_consent_routes_are_opt_in_and_identity_bound(self):
        from unittest.mock import Mock
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.api.microsoft_consent import ConsentBinding
        from ruleledger.ingestion.microsoft_access import ApprovedEmployee
        from ruleledger.persistence.microsoft_consent import Registration
        from ruleledger.persistence.microsoft_sessions import ConsentSessions

        request_id,session_id=str(uuid4()),str(uuid4())
        reg=Registration('a','admissions',request_id,str(uuid4()),'drive',str(uuid4()),self.settings.issuer)
        coordinator=Mock(spec=ConsentSessions)
        coordinator.registration=reg
        coordinator.begin.return_value={'session_id':session_id,'authorization_url':'https://example.test/authorize'}
        employee=ApprovedEmployee('staff',str(uuid4()))
        @contextmanager
        def connection():
            yield object()
        resolver=Mock(return_value=ConsentBinding(coordinator,employee,connection))
        path=f'/v1/workspaces/admissions/microsoft-consent/{request_id}/sessions'
        headers={'Authorization':f'Bearer {self.token()}'}
        self.assertEqual(self.client.post(path,headers=headers).status_code,404)
        client=TestClient(create_app(self.settings,microsoft_consent_binding=resolver))
        self.assertEqual(client.post(path).status_code,401)
        resolver.assert_not_called()
        self.assertEqual(client.get(path.replace('/sessions','/availability'),headers=headers).json(),{'available':True})
        self.assertEqual(client.post(path.replace('admissions','finance'),headers=headers).status_code,404)
        coordinator.begin.assert_not_called()
        begin=client.post(path,headers=headers)
        self.assertEqual(begin.status_code,201)
        self.assertEqual(begin.headers['Cache-Control'],'no-store')
        self.assertEqual(begin.json()['session_id'],session_id)
        callback=path+'/'+session_id+'/complete'
        response={'state':'synthetic-state','code':'synthetic-code'}
        self.assertEqual(client.get(callback,headers=headers).status_code,405)
        invalid=client.post(callback,headers=headers,json=dict(response,employee='private'))
        self.assertEqual(invalid.status_code,422)
        self.assertNotIn('private',invalid.text)
        coordinator.complete.assert_not_called()
        self.assertEqual(client.post(callback,headers=headers,json=response).json(),{'status':'consent_recorded'})
        self.assertEqual(coordinator.complete.call_args.kwargs['expected_employee'],employee)

    def test_invalid_identity_does_not_read(self):
        with patch('ruleledger.api.main.read_claim') as reader:
            for token in (None, self.token(aud='different-audience'),
                          self.token(iss='https://different.example'),
                          self.token(exp=datetime.now(UTC)-timedelta(minutes=1))):
                self.assertEqual(self.request(token).status_code, 401)
            reader.assert_not_called()

    def test_missing_claim_and_backend_failure(self):
        with patch('ruleledger.api.main.read_claim', return_value=None):
            self.assertEqual(self.request(self.token()).status_code, 404)
        with patch('ruleledger.api.main.read_claim', side_effect=RuntimeError('private error')):
            result = self.request(self.token())
            self.assertEqual(result.status_code, 503)
            self.assertNotIn('private error', result.text)

    def test_authenticated_search_returns_evidence_or_abstention(self):
        path = '/v1/workspaces/admissions/search'
        body = {'question':'What is the deadline?','valid_at':'2026-11-15T00:00:00Z','known_at':'2026-11-26T00:00:00Z'}
        headers = {'Authorization':f'Bearer {self.token()}'}
        with patch('ruleledger.api.main.search_claims',return_value=[]) as search:
            self.assertEqual(self.client.post(path,json=body).status_code,401)
            search.assert_not_called()
            result = self.client.post(path,json=body,headers=headers)
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json(),{'status':'abstained','evidence':[]})
            self.assertEqual(search.call_args.kwargs['organization_id'],'a')

    def test_answer_routes_opt_in_and_identity_bound(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        calls=[]
        @contextmanager
        def connection(settings,identity,*,write):
            calls.append((settings.organization_id,identity.subject,write))
            yield object()
        path='/v1/workspaces/admissions/answers'
        body={'request_key':'req','question':'When is the deadline?','valid_at':'2026-11-15T00:00:00Z','known_at':'2026-11-26T00:00:00Z'}
        headers={'Authorization':f'Bearer {self.token()}'}
        self.assertEqual(self.client.post(path,json=body,headers=headers).status_code,404)
        client=TestClient(create_app(replace(self.settings,answer_database_url='not-used'),job_connection_factory=connection))
        with patch('ruleledger.api.main.submit',return_value='job') as submit:
            self.assertEqual(client.post(path,json=body).status_code,401)
            submit.assert_not_called()
            result=client.post(path,json=body,headers=headers)
            self.assertEqual((result.status_code,result.json()),(202,{'job_id':'job'}))
            self.assertEqual(submit.call_args.kwargs['organization_id'],'a')
            self.assertEqual(submit.call_args.kwargs['identity'].subject,'staff')
        with patch('ruleledger.api.main.get_result',return_value={'status':'queued'}):
            self.assertEqual(client.get(path+'/job',headers=headers).json(),{'status':'queued'})
        with patch('ruleledger.api.main.get_result',return_value={'status':'unavailable'}):
            result=client.get(path+'/job',headers=headers)
            self.assertEqual((result.status_code,result.headers['Cache-Control']),(404,'no-store'))
        with patch('ruleledger.api.main.list_jobs',return_value=[]) as history:
            self.assertEqual(client.get(path,headers=headers).json(),{'jobs':[]})
            self.assertEqual(history.call_args.kwargs['identity'].subject,'staff')
        self.assertEqual(calls,[('a','staff',True),('a','staff',False),('a','staff',False),('a','staff',False)])

    def test_answer_errors_do_not_echo_sensitive_content(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.persistence.answer_jobs import JobUnavailable,RequestConflict,QueueLimit
        @contextmanager
        def connection(*args,**kwargs):
            yield object()
        client=TestClient(create_app(replace(self.settings,answer_database_url='not-used'),job_connection_factory=connection))
        path='/v1/workspaces/admissions/answers'
        body={'request_key':'req','question':'Private synthetic question','valid_at':'2026-11-15T00:00:00Z','known_at':'2026-11-26T00:00:00Z'}
        headers={'Authorization':f'Bearer {self.token()}'}
        for error,code in ((JobUnavailable('private'),404),(RequestConflict('private'),409),(QueueLimit('private'),429),(RuntimeError('private'),503)):
            with patch('ruleledger.api.main.submit',side_effect=error):
                result=client.post(path,json=body,headers=headers)
                self.assertEqual(result.status_code,code)
                self.assertNotIn('private',result.text)
                self.assertEqual(result.headers['Cache-Control'],'no-store')
        result=client.post(path,json={**body,'organization_id':'private'},headers=headers)
        self.assertEqual(result.status_code,422)
        self.assertNotIn('private',result.text)

    def test_governance_routes_opt_in_and_verified_actor(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.persistence.publication import PublicationRejected
        @contextmanager
        def connection(settings):
            yield object()
        path='/v1/workspaces/admissions/governance'
        headers={'Authorization':f'Bearer {self.token()}'}
        self.assertEqual(self.client.get(path+'/proposals',headers=headers).status_code,404)
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        with patch('ruleledger.api.governance.pending_proposals',return_value=[]) as proposals:
            self.assertEqual(client.get(path+'/proposals').status_code,401)
            proposals.assert_not_called()
            self.assertEqual(client.get(path+'/proposals',headers=headers).json(),{'proposals':[]})
            self.assertEqual(proposals.call_args.kwargs['identity'].subject,'staff')
        body={'claim_id':'deadline','confirmed_statement':'Private synthetic policy','valid_from':'2026-11-15T00:00:00Z','reviewer_id':'reviewer','rationale':'Review'}
        with patch('ruleledger.api.governance._stage_and_assign',return_value='candidate') as stage:
            result=client.post(path+'/proposals/p1/candidate',json=body,headers=headers)
            self.assertEqual((result.status_code,result.json()),(201,{'candidate_id':'candidate'}))
            self.assertEqual(stage.call_args.kwargs['organization_id'],'a')
            self.assertEqual(stage.call_args.kwargs['identity'].subject,'staff')
            self.assertEqual(client.post(path+'/proposals/p1/candidate',json={**body,'owner_id':'spoof'},headers=headers).status_code,422)
            by_date={k:v for k,v in body.items() if k!='valid_from'}|{'valid_from_date':'2026-12-07'}
            self.assertEqual(client.post(path+'/proposals/p1/candidate',json=by_date,headers=headers).status_code,201)
            self.assertEqual(str(stage.call_args.kwargs['valid_from_date']),'2026-12-07')
            for wrong in ({**body,'valid_from_date':'2026-12-07'},{k:v for k,v in body.items() if k!='valid_from'}):
                self.assertEqual(client.post(path+'/proposals/p1/candidate',json=wrong,headers=headers).status_code,422)
        corroboration={'decision_digest':'a'*64,'version_id':'v1','rationale':'Same rule as the SOP'}
        with patch('ruleledger.api.governance.corroborate_candidate',return_value='v1') as corroborate:
            result=client.post(path+'/candidates/candidate/corroboration',json=corroboration,headers=headers)
            self.assertEqual((result.status_code,result.json()),(200,{'status':'corroborated','version_id':'v1'}))
            self.assertEqual(corroborate.call_args.kwargs['identity'].subject,'staff')
            self.assertEqual(corroborate.call_args.kwargs['version_id'],'v1')
            self.assertEqual(client.post(path+'/candidates/candidate/corroboration',json={**corroboration,'approve':True},headers=headers).status_code,422)
            self.assertEqual(client.post(path+'/candidates/candidate/corroboration',json={**corroboration,'decision_digest':'x'},headers=headers).status_code,422)
        with patch('ruleledger.api.governance.corroborate_candidate',side_effect=PublicationRejected('private evidence')):
            result=client.post(path+'/candidates/candidate/corroboration',json=corroboration,headers=headers)
            self.assertEqual(result.status_code,404)
            self.assertNotIn('private',result.text)
        with patch('ruleledger.api.governance.decide_candidate',side_effect=PublicationRejected('private evidence')):
            result=client.post(path+'/candidates/candidate/decision',json={'decision_digest':'a'*64,'approve':True,'rationale':'Review'},headers=headers)
            self.assertEqual(result.status_code,404)
            self.assertNotIn('private',result.text)
            self.assertEqual(result.headers['Cache-Control'],'no-store')

    def test_approval_chain_routes(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.persistence.approval_chains import ChainUnavailable
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        path='/v1/workspaces/admissions/governance'
        headers={'Authorization':f'Bearer {self.token()}'}
        steps=[{'position':1,'name':'Team lead','members':['lead']},{'position':2,'name':'Client','members':['c1','c2'],'required':2,
                'deadline_days':2,'escalate_to':'manager','external':True}]
        with patch('ruleledger.persistence.approval_chains.define_chain',return_value='chain-1') as define:
            result=client.put(path+'/approval-chains/normal',json={'name':'Standard','steps':steps},headers=headers)
            self.assertEqual((result.status_code,result.json()),(200,{'chain_id':'chain-1'}))
            self.assertEqual((define.call_args.kwargs['risk'],define.call_args.kwargs['identity'].subject),('normal','staff'))
            self.assertEqual(define.call_args.kwargs['steps'][1]['required'],2)
            for bad in ({'name':'x','steps':[]},{'name':'x','steps':[{**steps[0],'required':0}]},{'name':'x','steps':steps,'extra':1}):
                self.assertEqual(client.put(path+'/approval-chains/normal',json=bad,headers=headers).status_code,422)
            self.assertEqual(client.put(path+'/approval-chains/urgent',json={'name':'x','steps':steps},headers=headers).status_code,422)
        vote={'step':'Team lead','decision_digest':'a'*64,'approve':True,'rationale':'Checked'}
        with patch('ruleledger.persistence.approval_chains.vote',return_value='in_progress') as cast:
            result=client.post(path+'/approvals/cand-1/vote',json=vote,headers=headers)
            self.assertEqual((result.status_code,result.json()),(200,{'chain_status':'in_progress'}))
            self.assertEqual((cast.call_args.kwargs['candidate_id'],cast.call_args.kwargs['step']),('cand-1','Team lead'))
            self.assertEqual(client.post(path+'/approvals/cand-1/vote',json={**vote,'approve':'yes'},headers=headers).status_code,422)
        with patch('ruleledger.persistence.approval_chains.vote',side_effect=ChainUnavailable('You have already voted on this change')):
            result=client.post(path+'/approvals/cand-1/vote',json=vote,headers=headers)
            self.assertEqual((result.status_code,result.json()['detail']),(409,'You have already voted on this change'))
        with patch('ruleledger.persistence.approval_chains.my_approvals',return_value=[]) as mine:
            self.assertEqual(client.get(path+'/approvals',headers=headers).json(),{'approvals':[]})
            self.assertEqual(client.get(path+'/approvals').status_code,401)
            self.assertEqual(mine.call_count,1)
        with patch('ruleledger.persistence.approval_chains.delegate') as hand:
            body={'step':'Client','delegate_id':'deputy','rationale':'On leave'}
            self.assertEqual(client.post(path+'/approvals/cand-1/delegation',json=body,headers=headers).json(),{'status':'delegated'})
            self.assertEqual(hand.call_args.kwargs['delegate_id'],'deputy')

    def test_client_approver_routes_and_public_links(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.persistence.approval_chains import ChainUnavailable
        from ruleledger.persistence.approval_delivery import LinkUnavailable
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        path='/v1/workspaces/admissions/governance'
        headers={'Authorization':f'Bearer {self.token()}'}
        with patch('ruleledger.persistence.approval_delivery.add_client_approver',return_value='client-1') as add:
            body={'display_name':'Anita','company':'Northwind','email':'anita@northwind.example'}
            result=client.post(path+'/client-approvers',json=body,headers=headers)
            self.assertEqual((result.status_code,result.json()),(201,{'principal_id':'client-1'}))
            self.assertEqual(add.call_args.kwargs['company'],'Northwind')
            self.assertEqual(client.post(path+'/client-approvers',json=body).status_code,401)
        with patch('ruleledger.persistence.approval_delivery.share_link',return_value={'token':'t'*43,'expires_at':'2026-12-20T00:00:00Z'}) as share:
            result=client.post(path+'/approvals/cand-1/links',json={'step':'Client','principal_id':'client-1'},headers=headers)
            self.assertEqual((result.status_code,result.json()['token']),(201,'t'*43))
            self.assertEqual(share.call_args.kwargs['candidate_id'],'cand-1')
        token='A'*43
        # Public: no bearer token needed; the token is only in the body.
        with patch('ruleledger.persistence.approval_delivery.link_preview',return_value={'statement':'x','decision_digest':'b'*64}) as preview:
            result=client.post('/v1/approval-links/preview',json={'token':token})
            self.assertEqual((result.status_code,result.json()['statement']),(200,'x'))
            self.assertEqual(preview.call_args.kwargs,{'organization_id':self.settings.organization_id,'token':token})
        for bad in ({'token':'short'},{'token':token,'extra':1},{}):
            self.assertEqual(client.post('/v1/approval-links/preview',json=bad).status_code,422)
        with patch('ruleledger.persistence.approval_delivery.link_preview',side_effect=LinkUnavailable()):
            result=client.post('/v1/approval-links/preview',json={'token':token})
            self.assertEqual(result.status_code,404)
            self.assertIn('not valid any more',result.json()['detail'])
        decision={'token':token,'decision_digest':'b'*64,'approve':True,'rationale':'Agreed'}
        with patch('ruleledger.persistence.approval_delivery.link_decide',return_value='approved') as decide:
            self.assertEqual(client.post('/v1/approval-links/decision',json=decision).json(),{'chain_status':'approved'})
            self.assertIs(decide.call_args.kwargs['approve'],True)
            self.assertEqual(client.post('/v1/approval-links/decision',json={**decision,'approve':'yes'}).status_code,422)
        with patch('ruleledger.persistence.approval_delivery.link_decide',side_effect=ChainUnavailable('The change was edited after you opened it.')):
            self.assertEqual(client.post('/v1/approval-links/decision',json=decision).status_code,409)
        with patch('ruleledger.persistence.approval_delivery.link_decide',side_effect=RuntimeError('db down')):
            result=client.post('/v1/approval-links/decision',json=decision)
            self.assertEqual(result.status_code,503)
            self.assertNotIn('db down',result.text)

    def test_lead_time_route(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        headers={'Authorization':f'Bearer {self.token()}'}
        with patch('ruleledger.persistence.lead_time.lead_times',return_value={'summary':{'published':0}}) as report:
            result=client.get('/v1/workspaces/admissions/governance/lead-times?days=30',headers=headers)
            self.assertEqual((result.status_code,report.call_args.kwargs['days']),(200,30))
            self.assertEqual(client.get('/v1/workspaces/admissions/governance/lead-times?days=0',headers=headers).status_code,422)
            self.assertEqual(client.get('/v1/workspaces/admissions/governance/lead-times').status_code,401)

    def test_answer_trust_route(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        headers={'Authorization':f'Bearer {self.token()}'}
        with patch('ruleledger.persistence.answer_trust.answer_trust',return_value={'days':30}) as report:
            result=client.get('/v1/workspaces/admissions/governance/answer-trust?days=30',headers=headers)
            self.assertEqual((result.status_code,report.call_args.kwargs['days']),(200,30))
            self.assertEqual(client.get('/v1/workspaces/admissions/governance/answer-trust?days=400',headers=headers).status_code,422)
            self.assertEqual(client.get('/v1/workspaces/admissions/governance/answer-trust').status_code,401)

    def test_connection_routes_explain_a_wrong_link(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.persistence.connections import TargetInvalid
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        path='/v1/workspaces/admissions/governance/connections'
        headers={'Authorization':f'Bearer {self.token()}'}
        body={'provider':'slack-channel','label':'Northwind','link':'https://acme.slack.com/archives/C1','authorized':True}
        with patch('ruleledger.persistence.connections.request_connection',side_effect=TargetInvalid('Open the channel in Slack in a browser')):
            result=client.post(path,json=body,headers=headers)
        self.assertEqual((result.status_code,result.json()['detail']),(422,'Open the channel in Slack in a browser'))
        with patch('ruleledger.persistence.connections.request_connection',return_value={'request_id':'r1','status':'awaiting_admin_validation'}) as req:
            self.assertEqual(client.post(path,json=body,headers=headers).status_code,202)
            self.assertEqual(req.call_args.kwargs['label'],'Northwind')
        self.assertEqual(client.post(path,json={**body,'authorized':'yes'},headers=headers).status_code,422)

    def test_source_audience_route(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.persistence.source_audience import AudienceRejected
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        headers={'Authorization':f'Bearer {self.token()}'}
        path='/v1/workspaces/admissions/governance/sources/manual:sop-v4/audience'
        with patch('ruleledger.persistence.source_audience.set_audience',return_value={'source_id':'manual:sop-v4','audience':'workspace'}) as setter:
            self.assertEqual(client.put(path,json={'audience':'workspace','reason':'AP SOP for all'},headers=headers).status_code,200)
            self.assertEqual(setter.call_args.kwargs['source_id'],'manual:sop-v4')
            self.assertEqual(client.put(path,json={'audience':'everyone','reason':'AP SOP for all'},headers=headers).status_code,422)
            self.assertEqual(client.put(path,json={'audience':'workspace','reason':'AP SOP for all'}).status_code,401)
        with patch('ruleledger.persistence.source_audience.set_audience',side_effect=AudienceRejected('Connected sources follow their own access')):
            result=client.put(path,json={'audience':'workspace','reason':'AP SOP for all'},headers=headers)
            self.assertEqual((result.status_code,result.json()['detail']),(409,'Connected sources follow their own access'))

    def test_finding_routes(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        from ruleledger.persistence.knowledge_scan import FindingUnavailable
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        base='/v1/workspaces/admissions/governance/findings'
        headers={'Authorization':f'Bearer {self.token()}'}
        with patch('ruleledger.persistence.knowledge_scan.list_findings',return_value=[]) as listing:
            self.assertEqual(client.get(base,headers=headers).json(),{'findings':[]})
            self.assertEqual(listing.call_args.kwargs['status'],'open')
            self.assertEqual(client.get(base+'?status=cleared',headers=headers).status_code,422)
            self.assertEqual(client.get(base).status_code,401)
        body={'version_id':'v1','retire_on':'2026-12-31','reviewer_id':'reviewer','rationale':'Dropped in v4.0'}
        with patch('ruleledger.api.governance._retire_and_assign',return_value={'candidate_id':'c1'}) as retire:
            result=client.post(base+'/f1/retirement',json=body,headers=headers)
            self.assertEqual((result.status_code,result.json()),(201,{'candidate_id':'c1'}))
            self.assertEqual((retire.call_args.kwargs['finding_id'],str(retire.call_args.kwargs['retire_on'])),('f1','2026-12-31'))
            self.assertEqual(client.post(base+'/f1/retirement',json={**body,'retire_on':'soon'},headers=headers).status_code,422)
            direct=client.post('/v1/workspaces/admissions/governance/rules/retirement',json=body,headers=headers)
            self.assertEqual((direct.status_code,retire.call_args.kwargs['finding_id']),(201,None))
        with patch('ruleledger.api.governance._retire_and_assign',side_effect=FindingUnavailable('The end date must fall while the rule is in force')):
            result=client.post(base+'/f1/retirement',json=body,headers=headers)
            self.assertEqual((result.status_code,result.json()['detail']),(409,'The end date must fall while the rule is in force'))
        with patch('ruleledger.persistence.knowledge_scan.decide_finding') as decide:
            self.assertEqual(client.post(base+'/f1/decision',json={'dismiss':True,'rationale':'Known exception'},headers=headers).json(),{'status':'dismissed'})
            self.assertEqual(client.post(base+'/f1/decision',json={'dismiss':'yes','rationale':'x'},headers=headers).status_code,422)
            self.assertEqual(decide.call_count,1)

    def test_connector_admin_decisions_use_only_deployment_authority(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used',connector_admin_subjects=('staff',)),governance_connection_factory=connection))
        path='/v1/workspaces/admissions/governance/microsoft-admin-reviews/r1'
        headers={'Authorization':f'Bearer {self.token()}'}
        body=dict(approved=True,consent_verified=True,collection_verified=True,identity_mapping_verified=True)
        with patch('ruleledger.api.governance.decide_admin_review',return_value={'status':'awaiting_broker_validation'}) as decision:
            self.assertEqual(client.post(path,json=body).status_code,401)
            self.assertEqual(client.post(path,json={**body,'admin_subjects':['spoof']},headers=headers).status_code,422)
            self.assertEqual(client.post(path,json={**body,'approved':'true'},headers=headers).status_code,422)
            decision.assert_not_called()
            self.assertEqual(client.post(path,json=body,headers=headers).status_code,200)
            self.assertEqual(decision.call_args.kwargs['admin_subjects'],('staff',))
            self.assertEqual(decision.call_args.kwargs['admin_issuer'],self.settings.issuer)
            self.assertEqual(decision.call_args.kwargs['identity'].subject,'staff')

    def test_quarantine_upload_authentication_validation_and_body_limit(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        @contextmanager
        def connection(settings):
            yield object()
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used'),governance_connection_factory=connection))
        path='/v1/workspaces/admissions/governance/uploads'
        headers={'Authorization':f'Bearer {self.token()}'}
        body={'title':'Draft','media_type':'text/plain','content':'Synthetic text','request_key':'upload1','authorized':True}
        with patch('ruleledger.api.governance.submit_upload',return_value={'upload_id':'u1','status':'quarantined'}) as submit:
            self.assertEqual(client.post(path,json=body).status_code,401)
            self.assertEqual(client.post(path,json=body|{'authorized':'yes'},headers=headers).status_code,422)
            self.assertEqual(client.post(path,content=b'x'*400001,headers=headers|{'Content-Type':'application/json'}).status_code,413)
            self.assertEqual(client.post(path,content=b'hello',headers=headers|{'Content-Type':'text/plain'}).status_code,415)
            submit.assert_not_called()
            result=client.post(path,json=body,headers=headers)
            self.assertEqual(result.status_code,202)
            self.assertEqual(result.json(),{'upload_id':'u1','status':'quarantined'})
            self.assertEqual(submit.call_args.kwargs['identity'].subject,'staff')

    def test_binary_upload_opt_in_and_strict_encoding(self):
        from dataclasses import replace
        from base64 import b64encode
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        @contextmanager
        def connection(settings):
            yield object()
        settings=replace(self.settings,governance_database_url='not-used')
        disabled=TestClient(create_app(settings,governance_connection_factory=connection))
        enabled=TestClient(create_app(replace(settings,enable_binary_uploads=True),governance_connection_factory=connection))
        path='/v1/workspaces/admissions/governance/uploads/binary'
        headers={'Authorization':f'Bearer {self.token()}'}
        binary=b'%PDF-1.7\nsynthetic fixture'
        body={'title':'Draft','media_type':'application/pdf','payload_base64':b64encode(binary).decode(),'request_key':'binary1','authorized':True}
        with patch('ruleledger.api.governance.submit_binary_upload',return_value={'upload_id':'u1','status':'quarantined'}) as submit:
            self.assertEqual(disabled.post(path,json=body,headers=headers).status_code,404)
            self.assertEqual(enabled.post(path,json=body).status_code,401)
            self.assertEqual(enabled.post(path,json=body|{'payload_base64':'!invalid'},headers=headers).status_code,422)
            as_json=headers|{'Content-Type':'application/json'}
            self.assertEqual(enabled.post(path,content=b'x'*22375000,headers=as_json).status_code,422)  # read in full, then not JSON
            self.assertEqual(enabled.post(path,content=b'x'*22375001,headers=as_json).status_code,413)
            self.assertEqual(enabled.post(path,content=b'x',headers=headers|{'Content-Type':'text/plain'}).status_code,415)
            self.assertEqual(enabled.post(path,content=b'x',headers=as_json|{'Content-Encoding':'gzip'}).status_code,415)
            submit.assert_not_called()
            self.assertEqual(enabled.post(path,json=body,headers=headers).status_code,202)
            self.assertEqual(submit.call_args.kwargs['payload'],binary)

    def test_raw_binary_upload_validates_length_digest_and_opt_in(self):
        from dataclasses import replace
        from hashlib import sha256
        import json
        from urllib.parse import quote
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        @contextmanager
        def connection(settings):
            yield object()
        settings=replace(self.settings,governance_database_url='not-used')
        disabled=TestClient(create_app(settings,governance_connection_factory=connection))
        enabled=TestClient(create_app(replace(settings,enable_binary_uploads=True),governance_connection_factory=connection))
        path='/v1/workspaces/admissions/governance/uploads/stream'
        binary=b'%PDF-1.7\nsynthetic fixture'
        meta=dict(title='Synthetic policy',media_type='application/pdf',request_key='raw',authorized=True,size_bytes=len(binary),content_sha256=sha256(binary).hexdigest())
        def headers(data):
            return {'Authorization':f'Bearer {self.token()}','Content-Type':'application/octet-stream','X-Ruleledger-Upload-Metadata':quote(json.dumps(data),safe='')}
        with patch('ruleledger.api.governance.submit_binary_upload',return_value={'upload_id':'u1','status':'quarantined'}) as submit:
            self.assertEqual(disabled.post(path,content=binary,headers=headers(meta)).status_code,404)
            self.assertEqual(enabled.post(path,content=binary,headers=headers(meta|{'content_sha256':'0'*64})).status_code,422)
            self.assertEqual(enabled.post(path,content=binary,headers=headers(meta|{'size_bytes':len(binary)+1})).status_code,422)
            self.assertEqual(enabled.post(path,content=binary,headers=headers(meta|{'authorized':False})).status_code,422)
            submit.assert_not_called()
            self.assertEqual(enabled.post(path,content=binary,headers=headers(meta)).status_code,202)
            self.assertEqual(submit.call_args.kwargs['payload'],binary)

    def test_raw_reader_fragmented_body_limit_and_deadline(self):
        import asyncio
        from hashlib import sha256
        from fastapi import HTTPException
        from ruleledger.api.upload_stream import StreamMetadata,read_binary_stream
        binary=b'%PDF-1.7\nfixture'
        meta=StreamMetadata(title='Fixture',media_type='application/pdf',request_key='reader',authorized=True,size_bytes=len(binary),content_sha256=sha256(binary).hexdigest())
        class Request:
            headers={'content-type':'application/octet-stream'}
            def __init__(self,chunks,delay=0):self.chunks=chunks;self.delay=delay
            async def stream(self):
                for chunk in self.chunks:
                    if self.delay:await asyncio.sleep(self.delay)
                    yield chunk
        self.assertEqual(asyncio.run(read_binary_stream(Request([binary[:5],binary[5:]]),meta)),binary)
        for chunks,delay,expected in (([binary,b'x'],0,413),([binary[:-1]],0,422),([binary],0.1,408)):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(read_binary_stream(Request(chunks,delay),meta,deadline_seconds=0.01 if delay else 30))
            self.assertEqual(error.exception.status_code,expected)

    def test_governance_decisions_require_explicit_boolean(self):
        from dataclasses import replace
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        client=TestClient(create_app(replace(self.settings,governance_database_url='not-used')))
        headers={'Authorization':f'Bearer {self.token()}'}
        with patch('ruleledger.api.governance.decide_candidate') as decide:
            result=client.post('/v1/workspaces/admissions/governance/candidates/c1/decision',headers=headers,
                               json={'decision_digest':'a'*64,'approve':'true','rationale':'Review'})
            self.assertEqual(result.status_code,422)
            decide.assert_not_called()
