"""Read-only Microsoft Graph drive delta adapter with injected transport and ACL policy."""

import re
from hashlib import sha256
from typing import Protocol
from urllib.parse import urlsplit

from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.ingestion.connector_contract import AccessRevoked, ChangePage, ConnectorRejected, ConnectorThrottled, ResourceSnapshot, identifier


class GraphError(RuntimeError):
    def __init__(self,status,retry_after=None):
        super().__init__('Graph request failed')
        self.status=status
        self.retry_after=retry_after


class CursorExpired(ConnectorRejected):
    pass


class GraphReader(Protocol):
    """Trusted transport: authenticate only Graph URLs, bound responses and never log URLs/tokens.

    Download redirects require an explicitly approved HTTPS destination, no bearer
    credentials on the redirect, and a streaming byte limit. See microsoft_transport.
    """
    def get_json(self,url: str) -> dict: ...
    def download(self,url: str, *, max_bytes: int) -> bytes: ...


class EffectiveAccess(Protocol):
    """Independent tenant-approved proof of effective individual access, not raw Graph shares.

    Return None for unknown/incomplete access, or an exact tuple of mapped issuer
    subjects (including empty if no eligible user). Never infer from names/email.
    """
    def subjects(self, *, drive_id: str, item_id: str, etag: str) -> tuple[str,...] | None: ...


def _segment(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9!._~-]{1,512}',value) or value in ('.','..'):
        raise ConnectorRejected('Unsupported Graph identifier')
    return value


class MicrosoftDriveAdapter:
    provider='microsoft-drive'

    def __init__(self, *, drive_id, reader: GraphReader, access: EffectiveAccess | None = None):
        self.collection_id=_segment(drive_id)
        self._base='https://graph.microsoft.com/v1.0/drives/'+self.collection_id
        self._delta_path=urlsplit(self._base+'/root/delta').path
        self._reader,self._access=reader,access
        self.identity_issuer=getattr(access,'identity_issuer',None)
        access_tenant=getattr(access,'tenant_id',None)
        if access_tenant is not None and getattr(reader,'tenant_id',None)!=access_tenant:
            raise ConnectorRejected('Application and delegated access tenant mismatch')

    def _cursor(self,url):
        if not isinstance(url,str) or len(url)>8192 or any(ord(c)<33 or ord(c)==127 for c in url):
            raise ConnectorRejected('Invalid Graph continuation')
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.netloc!='graph.microsoft.com' or parsed.path!=self._delta_path or parsed.fragment or not parsed.query:
            raise ConnectorRejected('Graph continuation outside selected drive')
        return url

    def fetch_page(self,cursor):
        url=self._base+'/root/delta?$top=5' if cursor is None else self._cursor(cursor)
        try:
            page=self._reader.get_json(url)
        except GraphError as exc:
            if exc.status==429 or (exc.status==503 and exc.retry_after is not None):
                raise ConnectorThrottled(exc.retry_after) from None
            if exc.status in (401,403):
                raise AccessRevoked('Drive access unavailable') from None
            if exc.status==410:
                raise CursorExpired('Controlled resynchronization required') from None
            raise ConnectorRejected('Graph delta unavailable') from None
        if not isinstance(page,dict) or not isinstance(page.get('value'),list) or len(page['value'])>50:
            raise ConnectorRejected('Malformed or oversized Graph page')
        links=[page[k] for k in ('@odata.nextLink','@odata.deltaLink') if k in page]
        if len(links)!=1:
            raise ConnectorRejected('Missing or ambiguous continuation')
        next_cursor=self._cursor(links[0])
        # Delta is a hint. Refetch current metadata instead of trusting stale entries.
        items={}
        for item in page['value']:
            if not isinstance(item,dict):
                raise ConnectorRejected('Invalid Graph item')
            items[_segment(item.get('id'))]=item
        if len(items)>5:
            raise ConnectorRejected('Graph page exceeds payload capacity')
        resources=[]
        for item_id,hint in items.items():
            result=self._snapshot(item_id,hint)
            if result is not None:
                resources.append(result)
        return ChangePage(next_cursor,tuple(resources))

    def _metadata(self,item_id):
        return self._reader.get_json(self._base+'/items/'+item_id)

    def refresh_resource(self,item_id):
        """Recheck a previously registered item even if delta returns no change."""
        item_id=_segment(item_id)
        return self._snapshot(item_id,{}) or ResourceSnapshot(item_id,'access_revoked')

    def _file_state(self,item_id,data):
        if not isinstance(data,dict) or data.get('id')!=item_id:
            raise ConnectorRejected('Graph item identity mismatch')
        if 'remoteItem' in data or 'package' in data:
            return None
        parent=data.get('parentReference')
        if not isinstance(parent,dict) or parent.get('driveId')!=self.collection_id:
            raise ConnectorRejected('Graph item outside selected drive')
        file=data.get('file')
        if not isinstance(file,dict):
            return None
        etag,size,media=data.get('eTag'),data.get('size'),file.get('mimeType')
        if not isinstance(etag,str) or not etag or len(etag)>512 or type(size) is not int or not 0<size<=MAX_PAYLOAD or not isinstance(media,str) or not media.strip() or len(media)>128:
            return None
        return etag,size,media

    def _snapshot(self,item_id,hint):
        unavailable=ResourceSnapshot(item_id,'access_revoked')
        try:
            metadata=self._metadata(item_id)
            if isinstance(metadata,dict) and metadata.get('id')==item_id and 'folder' in metadata and 'remoteItem' not in metadata:
                return None  # folders are not evidence; descendant revocation needs reconciliation
            state=self._file_state(item_id,metadata)
            if state is None or self._access is None:
                return unavailable
            etag,size,media=state
            subjects=self._access.subjects(drive_id=self.collection_id,item_id=item_id,etag=etag)
            if subjects is None or subjects==():
                return unavailable
            if not isinstance(subjects,tuple) or len(subjects)>1000:
                raise ConnectorRejected('Invalid effective access proof')
            for subject in subjects:
                identifier(subject)
            if len(set(subjects))!=len(subjects):
                raise ConnectorRejected('Invalid effective access proof')
            payload=self._reader.download(self._base+'/items/'+item_id+'/content',max_bytes=MAX_PAYLOAD)
            if not isinstance(payload,bytes) or len(payload)!=size or self._file_state(item_id,self._metadata(item_id))!=state:
                raise ConnectorRejected('Graph file changed during fetch')
            # Reconcile effective access again; metadata ETag alone is not ACL proof.
            if self._access.subjects(drive_id=self.collection_id,item_id=item_id,etag=etag)!=subjects:
                return unavailable
            revision=sha256(etag.encode()).hexdigest()
            return ResourceSnapshot(item_id,'active',revision,media,payload,subjects)
        except GraphError as exc:
            if exc.status==429 or (exc.status==503 and exc.retry_after is not None):
                raise ConnectorThrottled(exc.retry_after) from None
            if exc.status==401:
                raise AccessRevoked('Drive authentication unavailable') from None
            if exc.status in (403,404):
                return ResourceSnapshot(item_id,'deleted') if exc.status==404 and 'deleted' in hint else unavailable
            raise ConnectorRejected('Graph item unavailable') from None
