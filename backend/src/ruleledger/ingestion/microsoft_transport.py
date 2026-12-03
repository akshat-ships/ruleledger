"""Opt-in tenant-bound Microsoft Graph HTTPS transport; no network activity on import."""

from dataclasses import dataclass, field
import http.client
import json
import re
import ssl
from threading import Lock
from time import monotonic
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from ruleledger.ingestion.blocks import MAX_PAYLOAD
from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_drive import GraphError, _segment


@dataclass(frozen=True, slots=True)
class HttpResult:
    status: int
    body: bytes = field(default=b'', repr=False)
    location: str | None = field(default=None, repr=False)
    retry_after: int | None = None


def _https_url(url):
    if not isinstance(url,str) or not 0<len(url)<=8192 or any(not 33<=ord(c)<=126 for c in url) or '\\' in url:
        raise ConnectorRejected('Invalid HTTPS destination')
    try:
        p=urlsplit(url)
        if p.scheme!='https' or not p.hostname or p.netloc!=p.hostname or p.fragment or not p.path.startswith('/'):
            raise ValueError('Invalid destination')
    except ValueError:
        raise ConnectorRejected('Invalid HTTPS destination') from None
    return p


def https_request(method,url,*,headers,body=None,max_bytes):
    """Single TLS-verified request, no redirects, proxies, decompression or retries."""
    p=_https_url(url)
    conn=None
    try:
        conn=http.client.HTTPSConnection(p.hostname,timeout=15,context=ssl.create_default_context())
        conn.set_debuglevel(0)
        conn.request(method,p.path+('?' + p.query if p.query else ''),body=body,headers={**headers,'Accept-Encoding':'identity'})
        with conn.getresponse() as response:
            if response.status==302:
                locations=response.headers.get_all('Location') or []
                return HttpResult(302,location=locations[0] if len(locations)==1 else None)
            if response.status!=200:
                delay=response.getheader('Retry-After','')
                retry_after=int(delay) if isinstance(delay,str) and delay.isascii() and delay.isdecimal() and len(delay)<=6 else None
                return HttpResult(response.status,retry_after=retry_after)
            if response.getheader('Content-Encoding','identity').lower()!='identity':
                raise ConnectorRejected('Unexpected response encoding')
            declared=response.getheader('Content-Length')
            if declared is not None and (not declared.isdecimal() or int(declared)>max_bytes):
                raise ConnectorRejected('Response size limit')
            data=response.read(max_bytes+1)
            if len(data)>max_bytes:
                raise ConnectorRejected('Response size limit')
            return HttpResult(200,data)
    except ConnectorRejected:
        raise
    except Exception:
        raise GraphError(503) from None
    finally:
        if conn is not None:
            conn.close()


def _call(request,method,url,*,headers,body=None,max_bytes):
    try:
        result=request(method,url,headers=headers,body=body,max_bytes=max_bytes)
    except GraphError as exc:
        raise GraphError(exc.status,exc.retry_after) from None
    except Exception:
        raise ConnectorRejected('HTTPS request unavailable') from None
    if not isinstance(result,HttpResult) or not isinstance(result.body,bytes) or len(result.body)>max_bytes:
        raise ConnectorRejected('Invalid HTTP response')
    return result


def _object(data):
    try:
        value=json.loads(data)
        if not isinstance(value,dict):
            raise ValueError('Invalid JSON')
        return value
    except (ValueError,UnicodeError,RecursionError):
        raise ConnectorRejected('Invalid JSON response') from None


class EntraApplicationToken:
    """Dedicated tenant/app credential source. Secret provider is deployment-owned."""
    SCOPES = ('https://graph.microsoft.com/.default', 'https://api.botframework.com/.default')

    def __init__(self, *, tenant_id, client_id, secret_provider, enabled=False, request=https_request, clock=monotonic,
                 scope='https://graph.microsoft.com/.default'):
        if enabled is not True or not callable(secret_provider) or scope not in self.SCOPES:
            raise ConnectorRejected('Entra authentication disabled')
        try:
            self.tenant_id=str(UUID(tenant_id))
            self._client_id=str(UUID(client_id))
        except (ValueError,TypeError,AttributeError):
            raise ConnectorRejected('Invalid Entra tenant or app identity') from None
        self._secret_provider,self._request,self._clock,self._scope=secret_provider,request,clock,scope
        self._lock=Lock()
        self._token,self._expiry=None,0

    def token(self):
        with self._lock:
            now=self._clock()
            if self._token is not None and now<self._expiry:
                return self._token
            self._token=None
            try:
                secret=self._secret_provider()
            except Exception:
                raise ConnectorRejected('Application credential unavailable') from None
            if not isinstance(secret,str) or not secret or len(secret)>4096:
                raise ConnectorRejected('Application credential unavailable')
            body=urlencode({'client_id':self._client_id,'client_secret':secret,'grant_type':'client_credentials',
                            'scope':self._scope}).encode('ascii')
            response=_call(self._request,'POST','https://login.microsoftonline.com/'+self.tenant_id+'/oauth2/v2.0/token',
                           headers={'Content-Type':'application/x-www-form-urlencoded','Accept':'application/json'},body=body,max_bytes=65536)
            if response.status!=200:
                raise GraphError(response.status,response.retry_after)
            data=_object(response.body)
            token,expires=data.get('access_token'),data.get('expires_in')
            if (not isinstance(token,str) or not 0<len(token)<=16384 or not re.fullmatch(r'[A-Za-z0-9._~+/=-]+',token)
                    or type(expires) is not int or not 60<expires<=86400 or str(data.get('token_type')).lower()!='bearer'):
                raise ConnectorRejected('Invalid application token response')
            self._token,self._expiry=token,now+expires-60
            if self._clock()>=self._expiry:
                self._token=None
                raise ConnectorRejected('Application token expired')
            return token


class MicrosoftGraphReader:
    """Read-only selected-drive client. Download destinations are exact allowlisted hosts."""
    def __init__(self, *, drive_id, token_source, download_hosts: frozenset[str], enabled=False, request=https_request):
        if enabled is not True or not isinstance(download_hosts,frozenset) or len(download_hosts)>32:
            raise ConnectorRejected('Graph reader disabled or invalid host policy')
        for host in download_hosts:
            if (not isinstance(host,str) or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',host)
                    or '..' in host or not host.endswith(('.sharepoint.com','.files.1drv.com'))):
                raise ConnectorRejected('Invalid download host policy')
        self._base='/v1.0/drives/'+_segment(drive_id)
        self.tenant_id=getattr(token_source,'tenant_id',None)
        self._token_source,self._hosts,self._request=token_source,download_hosts,request

    def _graph(self,url,*,content=False,max_bytes=524288):
        p=_https_url(url)
        if p.hostname!='graph.microsoft.com':
            raise ConnectorRejected('Graph destination unavailable')
        item_pattern=re.escape(self._base)+r'/items/([A-Za-z0-9!._~-]{1,512})'+('/content' if content else '')
        match=re.fullmatch(item_pattern,p.path)
        if match:
            _segment(match.group(1))
            if p.query:
                raise ConnectorRejected('Unexpected item query')
        elif content or p.path!=self._base+'/root/delta' or not p.query:
            raise ConnectorRejected('Graph path outside selected drive')
        token=self._token_source.token()
        if not isinstance(token,str) or not 0<len(token)<=16384 or not re.fullmatch(r'[A-Za-z0-9._~+/=-]+',token):
            raise ConnectorRejected('Invalid application token')
        return _call(self._request,'GET',url,headers={'Authorization':'Bearer '+token,'Accept':'application/octet-stream' if content else 'application/json'},
                     max_bytes=max_bytes)

    def get_json(self,url):
        result=self._graph(url)
        if result.status!=200:
            raise GraphError(result.status,result.retry_after)
        return _object(result.body)

    def download(self,url,*,max_bytes):
        if type(max_bytes) is not int or not 0<max_bytes<=MAX_PAYLOAD:
            raise ConnectorRejected('Invalid download size limit')
        result=self._graph(url,content=True,max_bytes=max_bytes)
        if result.status==302:
            p=_https_url(result.location)
            if p.hostname not in self._hosts:
                raise ConnectorRejected('Download destination not approved')
            # No authorization or cookies forwarded, no further redirects.
            result=_call(self._request,'GET',result.location,headers={'Accept':'application/octet-stream'},max_bytes=max_bytes)
        if result.status!=200:
            raise GraphError(result.status,result.retry_after)
        if len(result.body)>max_bytes:
            raise ConnectorRejected('Download size limit')
        return result.body


class ScopedGraphReader:
    """Read-only Graph client confined to an adapter's path prefixes; no redirects are followed.

    Used by the conversation adapters (Teams channel, transcripts, mailbox). Paths with dot
    segments or encoded separators are refused so a continuation cannot escape its prefix.
    """
    def __init__(self, *, prefixes, token_source, enabled=False, request=https_request):
        if enabled is not True or not isinstance(prefixes, tuple) or not 1 <= len(prefixes) <= 4:
            raise ConnectorRejected('Graph reader disabled or invalid scope')
        for prefix in prefixes:
            if not isinstance(prefix, str) or not prefix.startswith('/v1.0/') or len(prefix) > 1024:
                raise ConnectorRejected('Invalid Graph scope')
        self.tenant_id = getattr(token_source, 'tenant_id', None)
        self._prefixes, self._token_source, self._request = prefixes, token_source, request

    def _url(self, url):
        p = _https_url(url)
        path = p.path
        if p.hostname != 'graph.microsoft.com' or '/../' in path + '/' or '/./' in path + '/' or re.search(r'%(2f|2e|5c)', url, re.I):
            raise ConnectorRejected('Graph destination unavailable')
        if not any(path == prefix or path.startswith(prefix + '/') or path.startswith(prefix + '(') for prefix in self._prefixes):
            raise ConnectorRejected('Graph path outside selected collection')
        token = self._token_source.token()
        if not isinstance(token, str) or not 0 < len(token) <= 16384 or not re.fullmatch(r'[A-Za-z0-9._~+/=-]+', token):
            raise ConnectorRejected('Invalid application token')
        return token

    def get_json(self, url, *, page_size=None):
        headers = {'Authorization': 'Bearer ' + self._url(url), 'Accept': 'application/json'}
        if page_size is not None:
            if type(page_size) is not int or not 1 <= page_size <= 50:
                raise ConnectorRejected('Invalid page size')
            headers['Prefer'] = f'odata.maxpagesize={page_size}'
        result = _call(self._request, 'GET', url, headers=headers, max_bytes=524288)
        if result.status != 200:
            raise GraphError(result.status, result.retry_after)
        return _object(result.body)

    def download(self, url, *, max_bytes, accept):
        if type(max_bytes) is not int or not 0 < max_bytes <= MAX_PAYLOAD or accept not in ('text/vtt', 'message/rfc822'):
            raise ConnectorRejected('Invalid download request')
        result = _call(self._request, 'GET', url, headers={'Authorization': 'Bearer ' + self._url(url), 'Accept': accept}, max_bytes=max_bytes)
        if result.status != 200:  # a redirect is refused: content must come from Graph itself
            raise GraphError(result.status, result.retry_after)
        return result.body
