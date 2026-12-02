"""Conservative delegated evidence access checks for a small approved pilot cohort."""

from dataclasses import dataclass, field
import re
from typing import Protocol
from uuid import UUID

from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.ingestion.connector_contract import ConnectorRejected, ConnectorThrottled, identifier
from ruleledger.ingestion.microsoft_drive import GraphError, _segment
from ruleledger.ingestion.microsoft_transport import MicrosoftGraphReader, _call, _object, https_request


def _uuid(value):
    try:
        return str(UUID(value))
    except (ValueError,TypeError,AttributeError):
        raise ConnectorRejected('Invalid Entra identity') from None


@dataclass(frozen=True, slots=True)
class ApprovedEmployee:
    subject: str
    object_id: str

    def __post_init__(self):
        identifier(self.subject)
        object.__setattr__(self,'object_id',_uuid(self.object_id))


@dataclass(frozen=True, slots=True)
class DelegatedCredential:
    """From a trusted consent/token broker, not from client-supplied identity fields."""
    tenant_id: str
    object_id: str
    subject: str
    access_token: str = field(repr=False)


class DelegatedBroker(Protocol):
    def credential(self, employee: ApprovedEmployee) -> DelegatedCredential | None: ...


class _FixedToken:
    def __init__(self,value):
        self._value=value

    def token(self):
        return self._value


class MicrosoftEffectiveAccess:
    """Check the actual bounded document using each consenting employee's delegated token.

    An app-only token or raw sharing permission listing never grants access. The
    broker must independently verify tenant, subject, object ID and consent.
    This intentionally does not enumerate groups or all tenant employees.
    """
    def __init__(self, *, tenant_id,drive_id,employees,broker,download_hosts,enabled=False,request=https_request):
        if enabled is not True or not isinstance(employees,tuple) or not 1<=len(employees)<=5 or any(not isinstance(e,ApprovedEmployee) for e in employees):
            raise ConnectorRejected('Effective access pilot not approved')
        if len({e.subject for e in employees})!=len(employees) or len({e.object_id for e in employees})!=len(employees):
            raise ConnectorRejected('Duplicate employee identities')
        self.tenant_id=_uuid(tenant_id)
        self.identity_issuer=f'https://login.microsoftonline.com/{self.tenant_id}/v2.0'
        self._drive=_segment(drive_id)
        self._employees,self._broker,self._hosts,self._request=employees,broker,download_hosts,request

    def subjects(self, *, drive_id,item_id,etag):
        if drive_id!=self._drive:
            raise ConnectorRejected('Access check outside selected drive')
        item_id=_segment(item_id)
        if not isinstance(etag,str) or not etag or len(etag)>512:
            raise ConnectorRejected('Invalid evidence version')
        verified=[]
        for employee in self._employees:
            try:
                if self._check(employee,item_id,etag):
                    verified.append(employee.subject)
            except GraphError as exc:
                if exc.status==429 or (exc.status==503 and exc.retry_after is not None):
                    raise ConnectorThrottled(exc.retry_after) from None
                continue
            except ConnectorRejected:
                # Unknown/denied user never gets a cached grant. Others can still be proven.
                continue
        return tuple(sorted(verified))

    def _check(self,employee,item_id,etag):
        try:
            credential=self._broker.credential(employee)
        except Exception:
            return False
        if not isinstance(credential,DelegatedCredential) or (credential.tenant_id,credential.object_id,credential.subject)!=(self.tenant_id,employee.object_id,employee.subject):
            return False
        token=credential.access_token
        if not isinstance(token,str) or not 0<len(token)<=16384 or not re.fullmatch(r'[A-Za-z0-9._~+/=-]+',token):
            return False
        # /me requires a signed-in user; verify object ID using the same fixed token.
        me=_call(self._request,'GET','https://graph.microsoft.com/v1.0/me?$select=id',
                 headers={'Authorization':'Bearer '+token,'Accept':'application/json'},max_bytes=65536)
        if me.status!=200:
            raise GraphError(me.status,me.retry_after)
        if _object(me.body).get('id')!=employee.object_id:
            return False
        reader=MicrosoftGraphReader(drive_id=self._drive,token_source=_FixedToken(token),download_hosts=self._hosts,
                                    enabled=True,request=self._request)
        url=f'https://graph.microsoft.com/v1.0/drives/{self._drive}/items/{item_id}'
        def state(data):
            parent=data.get('parentReference')
            size=data.get('size')
            if (data.get('id')!=item_id or data.get('eTag')!=etag or not isinstance(data.get('file'),dict)
                    or 'remoteItem' in data or 'package' in data or not isinstance(parent,dict)
                    or parent.get('driveId')!=self._drive or type(size) is not int or not 0<size<=MAX_PAYLOAD):
                return None
            return size
        size=state(reader.get_json(url))
        if size is None:
            return False
        payload=reader.download(url+'/content',max_bytes=size)
        # Discard delegated bytes immediately; only the grant decision is retained.
        return len(payload)==size and state(reader.get_json(url))==size


def _employee_token(broker, tenant_id, employee, request):
    """A consenting employee's delegated token, verified against /me; None when unavailable."""
    try:
        credential = broker.credential(employee)
    except Exception:
        return None
    if not isinstance(credential, DelegatedCredential) or (credential.tenant_id, credential.object_id, credential.subject) != (tenant_id, employee.object_id, employee.subject):
        return None
    token = credential.access_token
    if not isinstance(token, str) or not 0 < len(token) <= 16384 or not re.fullmatch(r'[A-Za-z0-9._~+/=-]+', token):
        return None
    me = _call(request, 'GET', 'https://graph.microsoft.com/v1.0/me?$select=id',
               headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}, max_bytes=65536)
    if me.status != 200:
        raise GraphError(me.status, me.retry_after)
    return token if _object(me.body).get('id') == employee.object_id else None


class _Pilot:
    def __init__(self, *, tenant_id, employees, broker, enabled, request):
        if enabled is not True or not isinstance(employees, tuple) or not 1 <= len(employees) <= 5 or any(not isinstance(e, ApprovedEmployee) for e in employees):
            raise ConnectorRejected('Effective access pilot not approved')
        if len({e.subject for e in employees}) != len(employees) or len({e.object_id for e in employees}) != len(employees):
            raise ConnectorRejected('Duplicate employee identities')
        self.tenant_id = _uuid(tenant_id)
        self.identity_issuer = f'https://login.microsoftonline.com/{self.tenant_id}/v2.0'
        self._employees, self._broker, self._request = employees, broker, request

    def _each(self, check):
        verified = []
        for employee in self._employees:
            try:
                token = _employee_token(self._broker, self.tenant_id, employee, self._request)
                if token is not None and check(employee, token):
                    verified.append(employee.subject)
            except GraphError as exc:
                if exc.status == 429 or (exc.status == 503 and exc.retry_after is not None):
                    raise ConnectorThrottled(exc.retry_after) from None
            except ConnectorRejected:
                continue  # an unknown or denied employee never gets a grant; others can still be proven
        return tuple(sorted(verified))


class DelegatedConversationAccess(_Pilot):
    """Teams threads and shared-mailbox messages: each consenting employee must be able to read
    the exact resource with their own delegated token (channel membership, mailbox permission)."""

    def __init__(self, *, prefixes, **kwargs):
        super().__init__(**kwargs)
        self._prefixes = prefixes

    def subjects(self, *, url, matches):
        from ruleledger.ingestion.microsoft_transport import ScopedGraphReader

        def check(employee, token):
            reader = ScopedGraphReader(prefixes=self._prefixes, token_source=_FixedToken(token), enabled=True, request=self._request)
            data = reader.get_json(url)
            return isinstance(data, dict) and matches(data) is True
        return self._each(check)


class OrganizerAccess(_Pilot):
    """Meeting transcripts: Microsoft offers no delegated transcript access, so only the organizer,
    when an approved and currently consenting employee, is granted. Attendees need a separate proof."""

    def __init__(self, *, organizer_id, **kwargs):
        super().__init__(**kwargs)
        self._organizer = _uuid(organizer_id)

    def subjects(self, *, url, matches):
        return self._each(lambda employee, token: employee.object_id == self._organizer)
