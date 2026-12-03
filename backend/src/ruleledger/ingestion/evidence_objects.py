"""Version-pinned, tenant-bound original evidence storage. No live client initialization."""

from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from ruleledger.ingestion.blocks import MAX_PAYLOAD


class ObjectStorageError(RuntimeError):
    pass


def object_key(organization_id,source_id,revision_id,digest):
    if any(not isinstance(v,str) or not v.strip() for v in (organization_id,source_id,revision_id)) or not re.fullmatch('[0-9a-f]{64}',digest):
        raise ObjectStorageError('Invalid evidence identity')
    def hashed(value):
        return sha256(json.dumps(value,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    return f'evidence/{hashed(organization_id)}/{hashed([source_id,revision_id])}/{digest}'


@dataclass(frozen=True,slots=True)
class ObjectRef:
    bucket: str
    key: str
    version: str
    size: int
    digest: str

    def __post_init__(self):
        if (not isinstance(self.bucket,str) or not re.fullmatch('[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]',self.bucket)
                or not isinstance(self.key,str) or not re.fullmatch(r'evidence/[0-9a-f]{64}/[0-9a-f]{64}/[0-9a-f]{64}',self.key)
                or not isinstance(self.version,str) or not self.version.strip() or self.version=='null' or len(self.version)>1024
                or type(self.size) is not int or not 0<self.size<=MAX_PAYLOAD or not isinstance(self.digest,str)
                or not re.fullmatch('[0-9a-f]{64}',self.digest)):
            raise ObjectStorageError('Invalid evidence object reference')

    def matches(self,organization_id,source_id,revision_id,digest,size):
        return self.digest==digest and self.size==size and self.key==object_key(organization_id,source_id,revision_id,digest)


class S3EvidenceStore:
    """Trusted injected client; versioning and expected bucket owner are mandatory."""
    def __init__(self,client,*,organization_id,bucket,account_id,region,enabled=False):
        if enabled is not True or not isinstance(account_id,str) or not re.fullmatch('[0-9]{12}',account_id) or not region or client.meta.region_name!=region:
            raise ObjectStorageError('Evidence storage not approved')
        if not isinstance(bucket,str) or not re.fullmatch('[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]',bucket) or not organization_id:
            raise ObjectStorageError('Invalid evidence storage scope')
        self._client,self.organization_id,self.bucket,self._owner=client,organization_id,bucket,account_id

    def put(self,organization_id,source_id,revision_id,payload):
        if organization_id!=self.organization_id or not isinstance(payload,bytes) or not 0<len(payload)<=MAX_PAYLOAD:
            raise ObjectStorageError('Evidence write outside approved scope')
        digest=sha256(payload).hexdigest()
        key=object_key(organization_id,source_id,revision_id,digest)
        checksum=b64encode(bytes.fromhex(digest)).decode('ascii')
        args=dict(Bucket=self.bucket,Key=key,ExpectedBucketOwner=self._owner)
        try:
            result=self._client.put_object(**args,Body=payload,ContentType='application/octet-stream',
                ChecksumSHA256=checksum,IfNoneMatch='*',ServerSideEncryption='AES256')
            version=result.get('VersionId')
            if result.get('ChecksumSHA256')!=checksum:
                raise ObjectStorageError('Evidence checksum response unavailable')
        except ObjectStorageError:
            raise
        except Exception as exc:
            if getattr(exc,'response',{}).get('ResponseMetadata',{}).get('HTTPStatusCode')!=412:
                raise ObjectStorageError('Evidence upload unavailable') from None
            # Reuse a matching existing object, never overwrite it.
            try:
                result=self._client.head_object(**args,ChecksumMode='ENABLED')
                if result.get('ChecksumSHA256')!=checksum or result.get('ContentLength')!=len(payload):
                    raise ObjectStorageError('Existing evidence does not match')
                version=result.get('VersionId')
            except Exception:
                raise ObjectStorageError('Evidence reconciliation unavailable') from None
        return ObjectRef(self.bucket,key,version,len(payload),digest)

    def get(self,organization_id,source_id,revision_id,reference):
        if organization_id!=self.organization_id or reference.bucket!=self.bucket or not reference.matches(organization_id,source_id,revision_id,reference.digest,reference.size):
            raise ObjectStorageError('Evidence read outside approved scope')
        body=None
        try:
            result=self._client.get_object(Bucket=self.bucket,Key=reference.key,VersionId=reference.version,
                                           ExpectedBucketOwner=self._owner,ChecksumMode='ENABLED')
            body=result['Body']
            if result.get('VersionId')!=reference.version or result.get('ContentLength')!=reference.size:
                raise ObjectStorageError('Evidence object metadata mismatch')
            payload=body.read(reference.size+1)
            if len(payload)!=reference.size or sha256(payload).hexdigest()!=reference.digest:
                raise ObjectStorageError('Evidence object integrity mismatch')
            return payload
        except ObjectStorageError:
            raise
        except Exception:
            raise ObjectStorageError('Evidence download unavailable') from None
        finally:
            if body is not None:
                body.close()


class S3ObjectDeleter:
    """Permanently deletes one object version (used only by administrator purges, with separately granted rights)."""

    def __init__(self, client):
        self._client = client

    def delete_version(self, *, bucket, key, version):
        if not bucket or not key or not version or version == 'null':
            raise ObjectStorageError('A specific object version is required')
        self._client.delete_object(Bucket=bucket, Key=key, VersionId=version)
