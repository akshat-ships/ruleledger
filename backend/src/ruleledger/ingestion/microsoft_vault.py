"""Opt-in AWS Secrets Manager storage for one consented MSAL cache per version.

Only a dedicated deployment-owned broker role should have these permissions.
The graph worker and ordinary governance role must not enumerate/read secrets.
"""

import json
import re
from uuid import UUID, uuid4

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import ApprovedEmployee
from ruleledger.persistence.microsoft_consent import Registration


class MicrosoftCacheVault:
    def __init__(self, *, client, kms_key_arn, organization_id, enabled=False):
        if enabled is not True or not isinstance(kms_key_arn,str) or not re.fullmatch(
            r'arn:aws:kms:[a-z0-9-]+:[0-9]{12}:key/[a-f0-9-]{36}',kms_key_arn
        ):
            raise ConnectorRejected('Microsoft vault disabled or invalid KMS key')
        self._client,self._kms,self._org=client,kms_key_arn,organization_id

    def _binding(self, reg, employee, ref, purpose):
        if not isinstance(reg,Registration) or reg.organization_id!=self._org or not isinstance(employee,ApprovedEmployee):
            raise ConnectorRejected('Vault scope unavailable')
        try:
            ref=str(UUID(ref))
        except (ValueError,TypeError,AttributeError):
            raise ConnectorRejected('Vault reference unavailable') from None
        return ref, {'organization':reg.organization_id,'workspace':reg.workspace_id,
                     'request':reg.request_id,'registration':reg.registration_id,'tenant':reg.tenant_id,
                     'collection':reg.collection_id,'issuer':reg.identity_issuer,'subject':employee.subject,
                     'object':employee.object_id,'reference':ref,'purpose':purpose}

    @staticmethod
    def _name(reg,ref):
        return f'ruleledger/microsoft/{reg.registration_id}/{ref}'

    def store(self, reg, employee, serialized_cache):
        return self._store(reg,employee,serialized_cache,'cache')

    def store_flow(self, reg, employee, serialized_flow):
        return self._store(reg,employee,serialized_flow,'flow')

    def _store(self, reg, employee, serialized_cache, purpose):
        ref,binding=self._binding(reg,employee,str(uuid4()),purpose)
        if not isinstance(serialized_cache,str) or not serialized_cache:
            raise ConnectorRejected('Invalid cache')
        payload=json.dumps({'binding':binding,'cache':serialized_cache},separators=(',',':'))
        if len(payload.encode())>65_536:
            raise ConnectorRejected('Cache exceeds vault limit')
        try:
            result=self._client.create_secret(Name=self._name(reg,ref),KmsKeyId=self._kms,
                ClientRequestToken=ref,SecretString=payload)
            if result.get('VersionId')!=ref:
                raise ValueError()
        except Exception:
            raise ConnectorRejected('Vault write unavailable') from None
        return ref

    def load(self, reg, employee, ref):
        return self._load(reg,employee,ref,'cache')

    def load_flow(self, reg, employee, ref):
        return self._load(reg,employee,ref,'flow')

    def _load(self, reg, employee, ref, purpose):
        ref,binding=self._binding(reg,employee,ref,purpose)
        try:
            result=self._client.get_secret_value(SecretId=self._name(reg,ref),VersionId=ref)
            raw=result['SecretString']
            if result.get('VersionId')!=ref or not isinstance(raw,str) or len(raw.encode())>65_536:
                raise ValueError()
            payload=json.loads(raw)
            if payload.get('binding')!=binding or not isinstance(payload.get('cache'),str) or not payload['cache']:
                raise ValueError()
            return payload['cache']
        except Exception:
            raise ConnectorRejected('Vault read unavailable') from None
