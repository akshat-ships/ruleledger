"""Trusted worker adapter factory; provider/vault wiring must be supplied explicitly."""

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_access import MicrosoftEffectiveAccess
from ruleledger.ingestion.microsoft_drive import MicrosoftDriveAdapter
from ruleledger.ingestion.microsoft_transport import MicrosoftGraphReader, https_request
from ruleledger.persistence.microsoft_consent import ConsentBroker, Registration, current_cohort


class MicrosoftAdapterFactory:
    """Construct only from a live activation linked to current broker registration.

    The trusted deployment supplies an app-token source and consented vault reader.
    Nothing starts a real provider call on construction. No default credentials.
    """
    def __init__(self, *, organization_id, connection_factory, app_token_source,
                 read_credential, download_hosts, enabled=False, request=https_request):
        if enabled is not True or not all(callable(v) for v in (connection_factory,app_token_source,read_credential,request)):
            raise ConnectorRejected('Microsoft runtime disabled')
        self._org, self._connect = organization_id, connection_factory
        self._app, self._read, self._hosts, self._request = app_token_source, read_credential, download_hosts, request

    def __call__(self, organization_id, connection_id):
        if organization_id != self._org:
            raise ConnectorRejected('Microsoft runtime scope unavailable')
        with self._connect() as connection, connection.transaction(), connection.cursor() as cur:
            cur.execute('''SELECT b.organization_id,b.workspace_id,b.request_id,b.registration_id::text,
                b.collection_id,b.tenant_id::text,b.identity_issuer,c.provider,f.domains
                FROM connector_activations a JOIN connector_connections c ON (c.organization_id,c.id)=(a.organization_id,a.connection_id)
                JOIN microsoft_broker_registrations b ON (b.organization_id,b.workspace_id,b.request_id)=(a.organization_id,a.workspace_id,a.request_id)
                LEFT JOIN connection_sender_filters f ON (f.organization_id,f.workspace_id,f.request_id)=(a.organization_id,a.workspace_id,a.request_id)
                WHERE a.organization_id=%s AND a.connection_id=%s AND c.status IN ('active','degraded')
                AND a.broker_registration_id=b.registration_id AND a.tenant_id=b.tenant_id
                AND a.collection_id=b.collection_id AND c.identity_issuer=b.identity_issuer''',
                (organization_id,connection_id))
            row = cur.fetchone()
            if not row:
                raise ConnectorRejected('Activated Microsoft registration unavailable')
            reg,provider,senders=Registration(*row[:7]),row[7],tuple(row[8] or ())
            if reg.identity_issuer != f'https://login.microsoftonline.com/{reg.tenant_id}/v2.0':
                raise ConnectorRejected('Microsoft issuer mismatch')
            employees=current_cohort(cur,reg)
        token_source=self._app(reg)
        if getattr(token_source,'tenant_id',None)!=reg.tenant_id:
            raise ConnectorRejected('Application tenant mismatch')
        broker=ConsentBroker(registration=reg,connection_factory=self._connect,read_credential=self._read,enabled=True)
        if provider!='microsoft-drive':
            return conversation_adapter(provider,reg,token_source=token_source,employees=employees,broker=broker,request=self._request,
                                        sender_domains=senders)
        reader=MicrosoftGraphReader(drive_id=reg.collection_id,token_source=token_source,
                                    download_hosts=self._hosts,enabled=True,request=self._request)
        access=MicrosoftEffectiveAccess(tenant_id=reg.tenant_id,drive_id=reg.collection_id,employees=employees,
            broker=broker,download_hosts=self._hosts,enabled=True,request=self._request)
        return MicrosoftDriveAdapter(drive_id=reg.collection_id,reader=reader,access=access)


def conversation_adapter(provider, reg, *, token_source, employees, broker, request=https_request, sender_domains=()):
    """Teams channel, transcript or mailbox adapter with its path-scoped reader and access proof."""
    from ruleledger.ingestion.microsoft_access import DelegatedConversationAccess, OrganizerAccess
    from ruleledger.ingestion.microsoft_conversations import ADAPTERS, MeetingTranscriptAdapter, parse_collection
    from ruleledger.ingestion.microsoft_transport import ScopedGraphReader
    if provider not in ADAPTERS:
        raise ConnectorRejected('Unsupported Microsoft provider')
    args = parse_collection(provider, reg.collection_id)
    prefixes = ADAPTERS[provider](**args, reader=None).graph_prefixes
    reader = ScopedGraphReader(prefixes=prefixes, token_source=token_source, enabled=True, request=request)
    pilot = dict(tenant_id=reg.tenant_id, employees=employees, broker=broker, enabled=True, request=request)
    if provider == MeetingTranscriptAdapter.provider:
        access = OrganizerAccess(organizer_id=args['organizer_id'], **pilot)
    else:
        access = DelegatedConversationAccess(prefixes=prefixes, **pilot)
    if provider == 'microsoft-mailbox':
        args = dict(args, sender_domains=sender_domains)  # owner's sender filter (ADR-115)
    adapter = ADAPTERS[provider](**args, reader=reader, access=access)
    if adapter.collection_id != reg.collection_id:
        raise ConnectorRejected('Non-canonical collection identifier')
    return adapter
