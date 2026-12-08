"""Post-deploy smoke test for a staging window (ADR-111). Standard library only; no credentials.

    python ops/aws/smoke.py --host staging.example.com --connect <load balancer DNS name> --workspace ap

Connects to the load balancer itself but verifies TLS for --host, so a stale DNS answer between windows cannot fail
or fool it. Waits up to --wait seconds for the services to become healthy, then checks once.
"""

import argparse
import http.client
import json
import socket
import ssl
import sys
import time


def https_fetcher(host, connect, *, timeout=10):
    context = ssl.create_default_context()

    def fetch(path, headers=None):
        sock = socket.create_connection((connect, 443), timeout=timeout)
        conn = http.client.HTTPSConnection(host, timeout=timeout, context=context)
        conn.sock = context.wrap_socket(sock, server_hostname=host)
        try:
            conn.request('GET', path, headers={'Host': host, **(headers or {})})
            response = conn.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read(65536)
        finally:
            conn.close()
    return fetch


def port_closed(connect, port, *, timeout=5):
    try:
        socket.create_connection((connect, port), timeout=timeout).close()
        return False
    except OSError:
        return True


def checks(fetch, workspace):
    """Each check: (name, passed, detail). Never sends or prints a credential."""
    results = []

    def check(name, test):
        try:
            ok, detail = test()
        except Exception as exc:  # a failed connection is a failed check, reported by type only
            ok, detail = False, type(exc).__name__
        results.append((name, ok, detail))

    def json_status(path, status, expected):
        code, _, body = fetch(path)
        return code == status and json.loads(body or b'{}').get('status') == expected, f'HTTP {code}'
    check('API is alive', lambda: json_status('/health/live', 200, 'ok'))
    check('API reaches the database as its restricted role', lambda: json_status('/health/ready', 200, 'ready'))

    def refuses(headers):
        code, response_headers, _ = fetch(f'/v1/workspaces/{workspace}/answers', headers)
        return code == 401 and response_headers.get('www-authenticate', '').startswith('Bearer'), f'HTTP {code}'
    check('API refuses a request without sign-in', lambda: refuses(None))
    check('API refuses a forged token', lambda: refuses({'Authorization': 'Bearer not.a.token'}))

    def sign_in():
        code, headers, _ = fetch('/signin')
        return code == 200 and 'max-age=' in headers.get('strict-transport-security', ''), f'HTTP {code}'
    check('Sign-in page loads over HTTPS with HSTS', sign_in)

    def home():
        code, headers, _ = fetch('/')
        return code == 200 or (300 <= code < 400 and 'signin' in headers.get('location', '')), f'HTTP {code}'
    check('Home page loads or sends you to sign in', home)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description='Staging window smoke test')
    parser.add_argument('--host', required=True)
    parser.add_argument('--connect', required=True, help='load balancer DNS name')
    parser.add_argument('--workspace', required=True)
    parser.add_argument('--wait', type=int, default=600)
    args = parser.parse_args(argv)
    fetch = https_fetcher(args.host, args.connect)
    deadline = time.monotonic() + args.wait
    while True:
        results = checks(fetch, args.workspace)
        if all(ok for _, ok, _ in results) or time.monotonic() > deadline:
            break
        time.sleep(15)
    results.append(('Nothing but HTTPS listens (port 80 closed)', port_closed(args.connect, 80), ''))
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail else ''}")
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == '__main__':
    sys.exit(main())
