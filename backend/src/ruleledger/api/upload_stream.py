"""Bounded raw binary intake transport. Admission/authorization remains separate."""

from asyncio import timeout
from hashlib import sha256
import re
from urllib.parse import unquote_to_bytes

from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field,StrictBool,ValidationError
from starlette.requests import ClientDisconnect
from typing import Annotated

from ruleledger.persistence.quarantine import BINARY_MEDIA,MAX_BINARY_BYTES


class StreamMetadata(BaseModel):
    model_config=ConfigDict(extra='forbid')
    title:Annotated[str,Field(min_length=1,max_length=200)]
    media_type:Annotated[str,Field(min_length=1,max_length=128)]
    request_key:Annotated[str,Field(pattern='^[A-Za-z0-9_-]{1,128}$')]
    authorized:StrictBool
    size_bytes:Annotated[int,Field(strict=True,ge=1,le=MAX_BINARY_BYTES)]
    content_sha256:Annotated[str,Field(pattern='^[0-9a-f]{64}$')]


def parse_metadata(value):
    if not isinstance(value,str) or not 0<len(value)<=8192 or not value.isascii() or re.search(r'%(?![0-9a-fA-F]{2})',value):
        raise HTTPException(422,'Invalid stream metadata')
    try:
        meta=StreamMetadata.model_validate_json(unquote_to_bytes(value))
    except (ValidationError,ValueError):
        raise HTTPException(422,'Invalid stream metadata') from None
    if meta.authorized is not True or meta.media_type not in BINARY_MEDIA:
        raise HTTPException(422,'Invalid stream metadata')
    return meta


async def read_bounded_body(request,limit):
    """The request body, refused as soon as more than `limit` bytes arrive (a client's Content-Length is not trusted)."""
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>limit:
            raise HTTPException(413,'Upload request too large')
        raw.extend(chunk)
    return raw


async def read_binary_stream(request,meta,*,deadline_seconds=30):
    if request.headers.get('content-type','').lower()!='application/octet-stream' or request.headers.get('content-encoding','identity').lower()!='identity':
        raise HTTPException(415,'Unsupported upload encoding')
    declared=request.headers.get('content-length')
    if declared is not None:
        if not re.fullmatch(r'[0-9]{1,10}',declared) or int(declared)!=meta.size_bytes:
            raise HTTPException(422,'Upload length mismatch')
    payload=bytearray();digest=sha256()
    try:
        async with timeout(deadline_seconds):
            async for chunk in request.stream():
                if len(payload)+len(chunk)>meta.size_bytes:
                    raise HTTPException(413,'Upload request too large')
                payload.extend(chunk);digest.update(chunk)
    except TimeoutError:
        raise HTTPException(408,'Upload timed out') from None
    except ClientDisconnect:
        raise HTTPException(400,'Upload interrupted') from None
    if len(payload)!=meta.size_bytes or digest.hexdigest()!=meta.content_sha256:
        raise HTTPException(422,'Upload integrity mismatch')
    return bytes(payload)
