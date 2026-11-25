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
