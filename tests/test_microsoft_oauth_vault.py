import importlib.util
import unittest
from unittest.mock import Mock
from uuid import uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee
from ruleledger.ingestion.microsoft_oauth import MicrosoftOAuth, SCOPES
from ruleledger.ingestion.microsoft_vault import MicrosoftCacheVault
from ruleledger.persistence.microsoft_consent import Registration


class OAuthVaultTests(unittest.TestCase):
    def setUp(self):
        tenant=str(uuid4())
        self.reg=Registration('org','workspace','request',str(uuid4()),'drive',tenant,
                              f'https://login.microsoftonline.com/{tenant}/v2.0')
        self.employee=ApprovedEmployee('employee',str(uuid4()))
        self.client_id=str(uuid4())
        self.client=Mock()
        self.cache=Mock()
        self.cache.serialize.return_value='synthetic-cache'
        self.client.initiate_auth_code_flow.return_value={'state':'synthetic-state',
            'auth_uri':f'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize?state=synthetic-state'}
        self.client.acquire_token_by_auth_code_flow.return_value={'access_token':'synthetic',
            'id_token_claims':{'tid':tenant,'oid':self.employee.object_id,'iss':self.reg.identity_issuer,'aud':self.client_id}}
        self.store=Mock(return_value=str(uuid4()))
        self.oauth=MicrosoftOAuth(registration=self.reg,client_id=self.client_id,credential_provider=lambda:'synthetic',
            redirect_uri='https://example.test/callback',store_cache=self.store,enabled=True,
            sdk_factory=lambda:(lambda *a,**k:self.client,lambda:self.cache))

    def test_successful_consent_is_single_use_and_scope_bound(self):
        flow=self.oauth.begin(self.employee)
        self.client.initiate_auth_code_flow.assert_called_once_with(list(SCOPES),redirect_uri='https://example.test/callback')
        response={'state':'synthetic-state','code':'synthetic-code'}
        self.assertEqual(self.oauth.complete(flow,response),self.store.return_value)
        self.store.assert_called_once_with(self.reg,self.employee,'synthetic-cache')
        with self.assertRaises(ConnectorRejected):
            self.oauth.complete(flow,response)

    def test_wrong_state_or_identity_never_stores_cache(self):
        with self.assertRaises(ConnectorRejected):
            self.oauth.complete(self.oauth.begin(self.employee),{'state':'wrong','code':'synthetic-code'})
        self.client.acquire_token_by_auth_code_flow.assert_not_called()
        self.client.acquire_token_by_auth_code_flow.return_value['id_token_claims']['oid']=str(uuid4())
        with self.assertRaises(ConnectorRejected):
            self.oauth.complete(self.oauth.begin(self.employee),{'state':'synthetic-state','code':'synthetic-code'})
        self.store.assert_not_called()

    def test_export_disarms_original_and_resume_rebuilds_sdk_client(self):
        pending=self.oauth.begin(self.employee)
        exported=self.oauth.export_flow(pending)
        response={'state':'synthetic-state','code':'synthetic-code'}
        with self.assertRaises(ConnectorRejected):
            self.oauth.complete(pending,response)
        self.assertEqual(self.oauth.resume(self.employee,exported,response),self.store.return_value)
        self.store.assert_called_once_with(self.reg,self.employee,'synthetic-cache')

    def test_renewal_uses_only_exact_account_and_reports_cache_change(self):
        account={'realm':self.reg.tenant_id,'local_account_id':self.employee.object_id}
        self.client.get_accounts.return_value=[account]
        self.client.acquire_token_silent_with_error.return_value={'access_token':'synthetic-token'}
        self.cache.has_state_changed=True
        result=self.oauth.renew(self.employee,'prior-synthetic-cache')
        self.assertEqual(result.credential.subject,self.employee.subject)
        self.assertEqual(result.changed_cache,'synthetic-cache')
        self.client.acquire_token_silent_with_error.assert_called_once_with(list(SCOPES),account=account)
        self.client.get_accounts.return_value=[dict(account,realm=str(uuid4()))]
        with self.assertRaises(ConnectorRejected):
            self.oauth.renew(self.employee,'prior-synthetic-cache')
        self.client.acquire_token_silent_with_error.assert_called_once()

    def test_vault_roundtrip_requires_exact_identity_and_version(self):
        client=Mock()
        def create(**kwargs):
            client.get_secret_value.return_value={'VersionId':kwargs['ClientRequestToken'],'SecretString':kwargs['SecretString']}
            return {'VersionId':kwargs['ClientRequestToken']}
        client.create_secret.side_effect=create
        vault=MicrosoftCacheVault(client=client,kms_key_arn=f'arn:aws:kms:us-east-1:123456789012:key/{uuid4()}',
                                  organization_id='org',enabled=True)
        ref=vault.store(self.reg,self.employee,'synthetic-cache')
        self.assertEqual(vault.load(self.reg,self.employee,ref),'synthetic-cache')
        with self.assertRaises(ConnectorRejected):
            vault.load_flow(self.reg,self.employee,ref)
        with self.assertRaises(ConnectorRejected):
            vault.load(self.reg,ApprovedEmployee('other',str(uuid4())),ref)
        client.get_secret_value.return_value['VersionId']=str(uuid4())
        with self.assertRaises(ConnectorRejected):
            vault.load(self.reg,self.employee,ref)

    @unittest.skipUnless(importlib.util.find_spec('msal'), 'optional Microsoft SDK not installed')
    def test_pinned_sdk_exposes_required_contract(self):
        from ruleledger.ingestion.microsoft_oauth import _sdk
        app,cache=_sdk()
        self.assertTrue(callable(app.initiate_auth_code_flow))
        self.assertTrue(callable(app.acquire_token_by_auth_code_flow))
        self.assertTrue(callable(app.acquire_token_silent_with_error))
        self.assertTrue(callable(app.get_accounts))
        self.assertTrue(callable(cache().serialize))
        self.assertTrue(callable(cache().deserialize))
