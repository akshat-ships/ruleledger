"""Pinned-key access-token verification; no discovery or network fetches."""

import jwt
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from ruleledger.api.config import Settings
from ruleledger.persistence.authorization import IdentityReference


class AuthenticationDenied(ValueError):
    pass


class TokenVerifier:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._key = load_pem_public_key(settings.public_key.encode())
        if not isinstance(self._key, RSAPublicKey) or self._key.key_size < 2048:
            raise ValueError("Configured verification key must be RSA of at least 2048 bits")

    def verify(self, token: str) -> IdentityReference:
        if not token or len(token) > 16384:
            raise AuthenticationDenied("Invalid access token")
        try:
            decoded = jwt.decode_complete(token, self._key, algorithms=['RS256'],
                issuer=self._settings.issuer, audience=self._settings.audience,
                options={'require': ['exp', 'iat', 'iss', 'aud', 'sub']})
            if decoded['header'].get('typ', '').lower() not in ('at+jwt', 'application/at+jwt'):
                raise AuthenticationDenied("Invalid access token")
            claims = decoded['payload']
            if not isinstance(claims['sub'], str) or not claims['sub'].strip():
                raise AuthenticationDenied("Invalid access token")
            return IdentityReference(claims['iss'], claims['sub'])
        except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError) as exc:
            raise AuthenticationDenied("Invalid access token") from exc
