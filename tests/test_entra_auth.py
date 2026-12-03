"""Entra ID access tokens for the API: synthetic tenant keys, no Microsoft endpoints."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import importlib.util
import json
import unittest
from unittest.mock import patch

TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
API = '99999999-8888-7777-6666-555555555555'
OID = '0f0f0f0f-1111-2222-3333-444444444444'
ISSUER = f'https://login.microsoftonline.com/{TENANT}/v2.0'


@unittest.skipUnless(importlib.util.find_spec('jwt') and importlib.util.find_spec('fastapi'), 'API dependencies not installed')
class EntraTokenTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        import jwt
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        self.jwks = {'keys': [dict(jwk, kid='k1', use='sig')]}
        self.fetches = []

    def request(self, method, url, *, headers, body=None, max_bytes):
        from ruleledger.ingestion.microsoft_transport import HttpResult
        self.fetches.append(url)
        return HttpResult(200, json.dumps(self.jwks).encode())

    def settings(self, **extra):
        from ruleledger.api.config import Settings
        return Settings('org', ISSUER, API, '', 'not-used', entra_tenant_id=TENANT, entra_scope='access_as_user', **extra)

    def token(self, key=None, kid='k1', **claims):
        import jwt
        now = datetime.now(UTC)
        body = dict(iss=ISSUER, aud=API, tid=TENANT, oid=OID, sub='pairwise-per-app', ver='2.0', scp='access_as_user User.Read',
                    iat=now, nbf=now, exp=now + timedelta(minutes=30))
        body.update(claims)
        body = {k: v for k, v in body.items() if v is not None}
        return jwt.encode(body, key or self.key, algorithm='RS256', headers={'kid': kid, 'typ': 'JWT'})

    def verifier(self, clock=None):
        from ruleledger.api.entra_auth import EntraTokenVerifier, TenantKeys
        keys = TenantKeys(TENANT, request=self.request, **({'clock': clock} if clock else {}))
        return EntraTokenVerifier(self.settings(), keys=keys)

    def test_a_person_is_identified_by_their_object_id(self):
        identity = self.verifier().verify(self.token())
        self.assertEqual((identity.issuer, identity.subject), (ISSUER, OID))  # oid, not the per-app sub
        self.assertEqual(self.fetches, [f'https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys'])

    def test_only_this_tenant_this_api_and_user_tokens_with_our_scope(self):
        from ruleledger.api.authentication import AuthenticationDenied
        verify = self.verifier().verify
        cases = {
            'other tenant issuer': self.token(iss='https://login.microsoftonline.com/ffffffff-ffff-ffff-ffff-ffffffffffff/v2.0'),
            'other tenant claim': self.token(tid='ffffffff-ffff-ffff-ffff-ffffffffffff'),
            'v1 token': self.token(ver='1.0'),
            'another API': self.token(aud='11111111-1111-1111-1111-111111111111'),
            'app-only token (roles, no scp)': self.token(scp=None, roles=['Rules.Read']),
            'missing our scope': self.token(scp='User.Read'),
            'scope as substring': self.token(scp='access_as_user_extra'),
            'expired': self.token(exp=datetime.now(UTC) - timedelta(minutes=10)),
            'no object ID': self.token(oid=None),
            'object ID not a GUID': self.token(oid='admin'),
            'signed by someone else': self.token(key=self.other),
            'unknown key': self.token(kid='k9'),
            'garbage': 'not.a.token',
        }
        for name, token in cases.items():
            with self.subTest(name), self.assertRaises(AuthenticationDenied):
                verify(token)
        import jwt
        hs = jwt.encode({'iss': ISSUER, 'aud': API, 'oid': OID, 'tid': TENANT}, 'x' * 40, algorithm='HS256', headers={'kid': 'k1'})
        with self.assertRaises(AuthenticationDenied):
            verify(hs)

    def test_keys_are_cached_and_refreshed(self):
        now = [0.0]
        verify = self.verifier(clock=lambda: now[0]).verify
        verify(self.token())
        verify(self.token())
        self.assertEqual(len(self.fetches), 1)
        from ruleledger.api.authentication import AuthenticationDenied
        with self.assertRaises(AuthenticationDenied):
            verify(self.token(kid='k9'))
        self.assertEqual(len(self.fetches), 1)  # unknown keys refetch at most every 5 minutes
        now[0] += 24 * 3600 + 1
        verify(self.token())
        self.assertEqual(len(self.fetches), 2)

    def test_settings_must_match_the_tenant(self):
        from ruleledger.api.config import Settings
        good = dict(entra_tenant_id=TENANT, entra_scope='access_as_user')
        cases = (('https://login.microsoftonline.com/common/v2.0', good), (ISSUER, dict(good, entra_scope='api://x/access_as_user')),
                 (ISSUER, dict(good, entra_scope=None)), (ISSUER, dict(good, entra_tenant_id='contoso')))
        for issuer, extra in cases:
            with self.subTest(issuer=issuer, extra=extra), self.assertRaises(ValueError):
                Settings('org', issuer, API, '', 'x', **extra)
        with self.assertRaises(ValueError):  # pinned-key mode still needs its key
            Settings('org', 'https://identity.example', API, '', 'x')

    def test_the_api_accepts_entra_tokens_end_to_end(self):
        from fastapi.testclient import TestClient
        from ruleledger.api.entra_auth import TenantKeys
        from ruleledger.api.main import create_app

        @contextmanager
        def connection(_settings):
            yield object()
        app = TestClient(create_app(self.settings(), connection_factory=connection, entra_keys=TenantKeys(TENANT, request=self.request)))
        body = {'valid_at': '2026-11-15T00:00:00Z', 'known_at': '2026-11-26T00:00:00Z'}
        with patch('ruleledger.api.main.read_claim', return_value={'statement': 'synthetic rule'}) as reader:
            ok = app.post('/v1/workspaces/ap/claims/c/lookup', json=body, headers={'Authorization': 'Bearer ' + self.token()})
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(reader.call_args.kwargs['identity'].subject, OID)
            denied = app.post('/v1/workspaces/ap/claims/c/lookup', json=body, headers={'Authorization': 'Bearer ' + self.token(scp=None, roles=['x'])})
            self.assertEqual(denied.status_code, 401)


if __name__ == '__main__':
    unittest.main()
