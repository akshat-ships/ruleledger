"""Immutable quarantine payload identity; adapters are explicitly injected."""

from dataclasses import dataclass
from hashlib import sha256

from ruleledger.ingestion.evidence_objects import ObjectRef,ObjectStorageError


def quarantine_source(workspace_id,upload_id):
    return 'quarantine:'+workspace_id+':'+upload_id


@dataclass(frozen=True,slots=True)
class QuarantineContent:
    digest:str
    inline:bytes|None
    reference:ObjectRef|None

    @classmethod
    def from_row(cls,scope,payload,digest,bucket,key,version,size):
        if payload is not None:
            data=bytes(payload)
            if any(v is not None for v in (bucket,key,version,size)) or sha256(data).hexdigest()!=digest:
                raise ObjectStorageError('Quarantine integrity mismatch')
            return cls(digest,data,None)
        ref=ObjectRef(bucket,key,version,size,digest)
        if not ref.matches(scope[0],quarantine_source(*scope[1:]),digest,digest,size):
            raise ObjectStorageError('Quarantine object identity mismatch')
        return cls(digest,None,ref)

    @property
    def size(self):
        return len(self.inline) if self.inline is not None else self.reference.size

    def load(self,scope,store=None):
        if self.inline is not None:
            return self.inline
        if store is None:
            raise ObjectStorageError('Quarantine storage unavailable')
        data=store.get(scope[0],quarantine_source(*scope[1:]),self.digest,self.reference)
        if not isinstance(data,bytes) or len(data)!=self.size or sha256(data).hexdigest()!=self.digest:
            raise ObjectStorageError('Quarantine integrity mismatch')
        return data
