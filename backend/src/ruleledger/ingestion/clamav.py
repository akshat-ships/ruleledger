"""Bounded local-only ClamD adapter for the trusted screening worker."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import re
import socket
import struct
from time import monotonic

from ruleledger.ingestion.screening import ScreeningResult
from ruleledger.persistence.quarantine import MAX_BINARY_BYTES


class ClamAVScanner:
    scanner_id = 'clamav-local'

    def __init__(self, socket_path, *, timeout=15, now=lambda:datetime.now(UTC)):
        """`socket_path` is an absolute Unix socket path, or `127.0.0.1:<port>` for a daemon in the same task (ADR-109):
        loopback only, so the scanner never sends a document off the host."""
        if not isinstance(socket_path,str) or '\x00' in socket_path or not 1<=timeout<=30:
            raise ValueError('Invalid scanner configuration')
        loopback=re.fullmatch(r'127\.0\.0\.1:([0-9]{1,5})',socket_path)
        if loopback and 1<=int(loopback[1])<=65535:
            self.family,self.address=socket.AF_INET,('127.0.0.1',int(loopback[1]))
        elif Path(socket_path).is_absolute():
            self.family,self.address=socket.AF_UNIX,socket_path
        else:
            raise ValueError('Invalid scanner configuration')
        self.socket_path,self.timeout,self.now=socket_path,timeout,now

    def _exchange(self, message, deadline):
        def remaining():
            duration=deadline-monotonic()
            if duration<=0:
                raise TimeoutError('Screening deadline exceeded')
            return duration
        with socket.socket(self.family,socket.SOCK_STREAM) as client:
            client.settimeout(remaining())
            client.connect(self.address)
            client.settimeout(remaining())
            client.sendall(message)
            reply=bytearray()
            while True:
                client.settimeout(remaining())
                chunk=client.recv(1024)
                if not chunk:
                    break
                reply.extend(chunk)
                if len(reply)>1024:
                    raise ValueError('Oversized scanner response')
            if not reply.endswith(b'\x00') or reply.count(b'\x00')!=1:
                raise ValueError('Invalid scanner framing')
            return bytes(reply[:-1])

    def _version(self, deadline):
        response=self._exchange(b'zVERSION\x00',deadline)
        match=re.fullmatch(rb'ClamAV ([0-9]+\.[0-9]+\.[0-9]+(?:[-.][A-Za-z0-9]+)?)/([0-9]{1,12})/([A-Za-z]{3} [A-Za-z]{3} [ 0-9][0-9] [0-9]{2}:[0-9]{2}:[0-9]{2} [0-9]{4})',response)
        if not match:
            raise ValueError('Unknown scanner version or database')
        # Deployment contract: clamd uses UTC and an English locale for VERSION.
        stamp=datetime.strptime(match[3].decode('ascii'),'%a %b %d %H:%M:%S %Y').replace(tzinfo=UTC)
        age=self.now()-stamp
        if age>timedelta(hours=48) or age< -timedelta(minutes=5):
            raise ValueError('Scanner signatures are stale or unverified')
        version=f'clamav-{match[1].decode()}-db{match[2].decode()}'
        return response,version

    def __call__(self,payload):
        if not isinstance(payload,bytes) or not 0<len(payload)<=MAX_BINARY_BYTES:
            return ScreeningResult('unavailable','unknown')
        deadline=monotonic()+self.timeout
        try:
            before,version=self._version(deadline)
            response=self._exchange(b'zINSTREAM\x00'+struct.pack('>I',len(payload))+payload+b'\x00'*4,deadline)
            after,_=self._version(deadline)
            if before!=after:
                return ScreeningResult('unavailable','unknown')
            if response==b'stream: OK':
                return ScreeningResult('clean',version)
            if re.fullmatch(rb'stream: [ -~]+ FOUND',response):
                return ScreeningResult('blocked',version)
            return ScreeningResult('unavailable',version)
        except (OSError,ValueError,TypeError,OverflowError):
            return ScreeningResult('unavailable','unknown')
