from datetime import UTC,datetime
import struct
import unittest
from unittest.mock import patch

from ruleledger.ingestion.clamav import ClamAVScanner
from ruleledger.persistence.quarantine import MAX_BINARY_BYTES


VERSION=b'ClamAV 1.4.3/12345/Fri Nov 27 09:00:00 2026'


class ClamAVTests(unittest.TestCase):
    def scanner(self):
        return ClamAVScanner('/run/clamav/clamd.sock',now=lambda:datetime(2026,11,27,10,tzinfo=UTC))

    def test_scan_protocol_and_version_pin(self):
        scanner=self.scanner()
        with patch.object(scanner,'_exchange',side_effect=[VERSION,b'stream: OK',VERSION]) as exchange:
            result=scanner(b'ordinary synthetic document')
        self.assertEqual(result.verdict,'clean')
        self.assertEqual(result.scanner_version,'clamav-1.4.3-db12345')
        body=b'ordinary synthetic document'
        self.assertEqual(exchange.call_args_list[1].args[0],b'zINSTREAM\x00'+struct.pack('>I',len(body))+body+b'\x00'*4)

    def test_unknown_stale_timeout_and_changed_version_fail_closed(self):
        for replies in ([b'COMMAND UNAVAILABLE'],[VERSION.replace(b'27',b'20')],
                        [VERSION,b'stream: OK',VERSION.replace(b'12345',b'12346')],
                        [VERSION,b'stream: ERROR',VERSION],[TimeoutError()]):
            scanner=self.scanner()
            with patch.object(scanner,'_exchange',side_effect=replies):
                self.assertEqual(scanner(b'synthetic').verdict,'unavailable')

    def test_detection_response_and_payload_bound(self):
        scanner=self.scanner()
        with patch.object(scanner,'_exchange',side_effect=[VERSION,b'stream: Synthetic-Fixture FOUND',VERSION]) as exchange:
            self.assertEqual(scanner(b'ordinary fixture').verdict,'blocked')
            self.assertEqual(scanner(b'x'*(MAX_BINARY_BYTES+1)).verdict,'unavailable')
            self.assertEqual(exchange.call_count,3)

    def test_local_socket_framing_and_limit(self):
        scanner=self.scanner()
        from time import monotonic
        for reply,valid in (([b'stream: ',b'OK\x00',b''],True),([b'no terminator',b''],False),([b'x'*1024,b'x',b''],False),([b'OK\x00extra\x00',b''],False)):
            with patch('ruleledger.ingestion.clamav.socket.socket') as factory:
                client=factory.return_value.__enter__.return_value
                client.recv.side_effect=reply
                if valid:
                    self.assertEqual(scanner._exchange(b'zPING\x00',monotonic()+1),b'stream: OK')
                else:
                    with self.assertRaises(ValueError):
                        scanner._exchange(b'zPING\x00',monotonic()+1)


class ScannerAddressTests(unittest.TestCase):
    """A Unix socket path, or a daemon on loopback in the same task; never a remote host."""

    def test_unix_and_loopback_addresses(self):
        import socket
        from time import monotonic
        from ruleledger.ingestion.clamav import ClamAVScanner
        for address, family, target in (('/run/clamav/clamd.sock', socket.AF_UNIX, '/run/clamav/clamd.sock'),
                                         ('127.0.0.1:3310', socket.AF_INET, ('127.0.0.1', 3310))):
            scanner = ClamAVScanner(address)
            with patch('ruleledger.ingestion.clamav.socket.socket') as factory:
                client = factory.return_value.__enter__.return_value
                client.recv.side_effect = [b'PONG\x00', b'']
                self.assertEqual(scanner._exchange(b'zPING\x00', monotonic() + 1), b'PONG')
                factory.assert_called_once_with(family, socket.SOCK_STREAM)
                client.connect.assert_called_once_with(target)

    def test_remote_or_malformed_addresses_are_refused(self):
        from ruleledger.ingestion.clamav import ClamAVScanner
        for address in ('10.0.0.5:3310', 'clamav:3310', 'localhost:3310', '127.0.0.1:0', '127.0.0.1:70000', 'relative/clamd.sock', '0.0.0.0:3310'):
            with self.subTest(address=address), self.assertRaises(ValueError):
                ClamAVScanner(address)
