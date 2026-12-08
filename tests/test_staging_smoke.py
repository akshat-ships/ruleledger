"""The staging smoke test passes a healthy deployment and fails each kind of broken one (ADR-111)."""

import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('smoke', Path(__file__).resolve().parents[1] / 'ops/aws/smoke.py')
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)

HEALTHY = {
    '/health/live': (200, {}, json.dumps({'status': 'ok'}).encode()),
    '/health/ready': (200, {}, json.dumps({'status': 'ready'}).encode()),
    '/v1/workspaces/ap/answers': (401, {'www-authenticate': 'Bearer'}, b'{}'),
    '/signin': (200, {'strict-transport-security': 'max-age=63072000; includeSubDomains'}, b''),
    '/': (307, {'location': '/signin?callbackUrl=%2F'}, b''),
}


def fetcher(routes):
    def fetch(path, headers=None):
        if isinstance(routes.get(path), Exception):
            raise routes[path]
        return routes[path]
    return fetch


class SmokeTests(unittest.TestCase):
    def test_a_healthy_window_passes(self):
        results = smoke.checks(fetcher(HEALTHY), 'ap')
        self.assertTrue(all(ok for _, ok, _ in results), results)

    def test_each_broken_deployment_fails(self):
        broken = {
            'database unreachable': {'/health/ready': (503, {}, json.dumps({'status': 'unavailable'}).encode())},
            'API open without sign-in': {'/v1/workspaces/ap/answers': (200, {}, b'[]')},
            'no HSTS': {'/signin': (200, {}, b'')},
            'web app down': {'/': (502, {}, b'')},
            'connection refused': {'/health/live': ConnectionRefusedError()},
        }
        for name, change in broken.items():
            with self.subTest(name):
                results = smoke.checks(fetcher({**HEALTHY, **change}), 'ap')
                self.assertFalse(all(ok for _, ok, _ in results))

    def test_a_closed_port_is_reported_closed(self):
        self.assertTrue(smoke.port_closed('127.0.0.1', 9, timeout=1))


if __name__ == '__main__':
    unittest.main()
