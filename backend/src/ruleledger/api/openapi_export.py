"""Write the full API description (all optional routers enabled) to a file: python -m ruleledger.api.openapi_export docs/api/openapi.json

The web app generates its typed client from this file; tests/test_api_knowledge.py fails when it is out of date.
"""
import json, sys
from contextlib import contextmanager
from dataclasses import replace
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from ruleledger.api.config import Settings
from ruleledger.api.main import create_app

def spec():
    public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
    @contextmanager
    def c(_): yield object()
    settings = replace(Settings('org', 'https://identity.example', 'ruleledger-api', public, 'not-used'),
                       governance_database_url='not-used', answer_database_url='not-used')
    return create_app(settings, connection_factory=c, governance_connection_factory=c, job_connection_factory=c).openapi()

if __name__ == '__main__':
    open(sys.argv[1], 'w').write(json.dumps(spec(), indent=1, sort_keys=True) + '\n')
