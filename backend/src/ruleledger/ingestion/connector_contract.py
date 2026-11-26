"""Provider-neutral authoritative current-state snapshots, not webhook payloads."""

from dataclasses import dataclass
from typing import Protocol

from ruleledger.ingestion.blocks import MAX_PAYLOAD


class ConnectorRejected(ValueError):
    pass


class AccessRevoked(RuntimeError):
    pass


class ConnectorThrottled(ConnectorRejected):
    def __init__(self, retry_after=None):
        super().__init__('Provider throttled')
        self.retry_after=retry_after if type(retry_after) is int and 0<=retry_after<=604800 else None


def identifier(value, limit=512):
    if not isinstance(value,str) or not value.strip() or len(value)>limit or '\x00' in value:
        raise ConnectorRejected('Invalid connector identifier')
    return value


@dataclass(frozen=True, slots=True)
class ResourceSnapshot:
    resource_id: str
    status: str
    revision_id: str | None = None
    media_type: str | None = None
    payload: bytes | None = None
    subjects: tuple[str,...] = ()

    def __post_init__(self):
        identifier(self.resource_id)
        if self.status not in ('active','deleted','access_revoked') or not isinstance(self.subjects,tuple):
            raise ConnectorRejected('Invalid resource state')
        if self.status=='active':
            identifier(self.revision_id)
            identifier(self.media_type,128)
            if not isinstance(self.payload,bytes) or not 0<len(self.payload)<=MAX_PAYLOAD or len(self.subjects)>1000:
                raise ConnectorRejected('Resource snapshot limit')
            for subject in self.subjects:
                identifier(subject)
            if len(set(self.subjects))!=len(self.subjects):
                raise ConnectorRejected('Duplicate subject')
        elif any(x is not None for x in (self.revision_id,self.media_type,self.payload)) or self.subjects:
            raise ConnectorRejected('Tombstone cannot contain content or grants')


@dataclass(frozen=True, slots=True)
class ChangePage:
    next_cursor: str
    resources: tuple[ResourceSnapshot,...]

    def __post_init__(self):
        identifier(self.next_cursor,8192)
        if not isinstance(self.resources,tuple) or len(self.resources)>50 or any(not isinstance(r,ResourceSnapshot) for r in self.resources):
            raise ConnectorRejected('Invalid change page')
        if len({r.resource_id for r in self.resources})!=len(self.resources) or sum(len(r.payload or b'') for r in self.resources)>5*MAX_PAYLOAD:
            raise ConnectorRejected('Page limit or duplicate resources')


class ConnectorAdapter(Protocol):
    provider: str
    collection_id: str
    def fetch_page(self, cursor: str | None) -> ChangePage: ...
