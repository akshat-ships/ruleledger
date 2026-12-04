"""Observability (M9c): structured logs that cannot carry content, metric lines, readiness, worker metrics."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import importlib.util
import io
import json
import logging
import os
import unittest
from unittest.mock import patch

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

CANARY = 'ZEBRA-9182 vendor bank 0012345678'


class LogFormatTests(unittest.TestCase):
    def record(self, msg, fields=None, exc=None, args=()):
        record = logging.LogRecord('ruleledger.test', logging.WARNING, __file__, 1, msg, args, exc)
        if fields is not None:
            record.fields = fields
        return record

    def test_only_allow_listed_scalar_fields_reach_a_log_line(self):
        from ruleledger.observability import JsonFormatter
        line = json.loads(JsonFormatter().format(self.record('answer.done', {
            'stage': 'answer', 'status': 200, 'duration_ms': 1.5, 'question': CANARY, 'route': CANARY + '\nx',
            'error': 'x' * 500, 'outcome': ['list']})))
        self.assertEqual(line['event'], 'answer.done')
        self.assertEqual({k: line[k] for k in ('stage', 'status', 'duration_ms')}, {'stage': 'answer', 'status': 200, 'duration_ms': 1.5})
        self.assertNotIn(CANARY.split()[0], json.dumps(line))
        self.assertFalse({'question', 'route', 'error', 'outcome'} & set(line))

    def test_exceptions_and_arguments_are_reduced_to_the_class_name(self):
        from ruleledger.observability import JsonFormatter
        try:
            raise ValueError(CANARY)
        except ValueError:
            import sys
            record = self.record('worker.failed %s', exc=sys.exc_info(), args=(CANARY,))
        text = JsonFormatter().format(record)
        self.assertNotIn('ZEBRA', text)
        self.assertEqual(json.loads(text)['error'], 'ValueError')

    def test_metric_lines_are_embedded_metric_format(self):
        from ruleledger.observability import metric_line
        doc = json.loads(metric_line('Ruleledger', {'Organization': 'a', 'Lane': 'answer'},
                                     {'answers_queued': (3, 'Count'), 'budget_used_ratio': (None, 'None'), 'flag': (True, 'Count')},
                                     timestamp_ms=1))
        spec = doc['_aws']['CloudWatchMetrics'][0]
        self.assertEqual((doc['_aws']['Timestamp'], spec['Namespace'], spec['Dimensions']), (1, 'Ruleledger', [['Lane', 'Organization']]))
        self.assertEqual(spec['Metrics'], [{'Name': 'answers_queued', 'Unit': 'Count'}])  # None and booleans are dropped
        self.assertEqual((doc['answers_queued'], doc['Organization'], doc['Lane']), (3, 'a', 'answer'))


@unittest.skipUnless(importlib.util.find_spec('jwt') and importlib.util.find_spec('fastapi'), 'API dependencies not installed')
class ApiObservabilityTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from ruleledger.api.config import Settings
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        self.settings = Settings('a', 'https://identity.example', 'ruleledger-api', public, 'not-used', answer_database_url='not-used')

    def client(self, **factories):
        from fastapi.testclient import TestClient
        from ruleledger.api.main import create_app
        return TestClient(create_app(self.settings, **factories))

    def token(self):
        import jwt
        now = datetime.now(UTC)
        return jwt.encode(dict(iss=self.settings.issuer, aud=self.settings.audience, sub='staff', iat=now, exp=now + timedelta(minutes=5)),
                          self.key, algorithm='RS256', headers={'typ': 'at+jwt'})

    def test_access_log_has_the_route_template_and_never_the_content(self):
        from ruleledger.observability import JsonFormatter

        @contextmanager
        def jobs(settings, identity, *, write):
            yield object()
        client = self.client(job_connection_factory=jobs)
        body = {'request_key': 'req', 'question': f'What about {CANARY}?', 'valid_at': '2026-11-15T00:00:00Z', 'known_at': '2026-11-26T00:00:00Z'}
        with self.assertLogs('ruleledger.api', level='INFO') as logs, patch('ruleledger.api.main.submit', return_value='job-1'):
            ok = client.post('/v1/workspaces/admissions/answers?note=ZEBRA-9182', json=body,
                             headers={'Authorization': f'Bearer {self.token()}', 'X-Request-Id': 'trace-12345678'})
            denied = client.post('/v1/workspaces/admissions/answers', json=body, headers={'X-Request-Id': 'bad id with spaces'})
        self.assertEqual((ok.status_code, ok.headers['X-Request-Id']), (202, 'trace-12345678'))
        self.assertEqual(denied.status_code, 401)
        self.assertNotEqual(denied.headers['X-Request-Id'], 'bad id with spaces')  # untrusted ids are replaced
        lines = [json.loads(JsonFormatter().format(r)) for r in logs.records]
        self.assertEqual([(l['event'], l['route'], l['status']) for l in lines],
                         [('http.request', '/v1/workspaces/{workspace_id}/answers', 202), ('http.request', '/v1/workspaces/{workspace_id}/answers', 401)])
        self.assertNotIn('ZEBRA', json.dumps(lines))
        self.assertNotIn('Bearer', json.dumps(lines))

    def test_readiness_reports_the_database_without_details(self):
        @contextmanager
        def up(settings):
            yield type('C', (), {'execute': lambda self, sql: None})()

        @contextmanager
        def down(settings):
            raise RuntimeError(f'connection to db failed: password for {CANARY}')
            yield
        self.assertEqual(self.client(connection_factory=up).get('/health/ready').json(), {'status': 'ready'})
        result = self.client(connection_factory=down).get('/health/ready')
        self.assertEqual((result.status_code, result.json()), (503, {'status': 'unavailable'}))


class Model:
    def __init__(self, model_id='m'):
        self.model_id = model_id


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class WorkerMetricsTests(ChangeFixture, unittest.TestCase):
    """A normal fixture subclass, so its cleanups (dropping the test schema) run. Driving the fixture by hand skipped
    them, and on a fresh database the next test then could not see the vector type (CI, 2026-12-04)."""

    @property
    def fixture(self):
        return self

    def test_snapshot_counts_queues_backlog_and_spend(self):
        from ruleledger.persistence.answer_jobs import submit
        from ruleledger.persistence.ops_metrics import UNITS, snapshot
        f = self.fixture
        f.publish('Invoices may exceed the PO price by up to 2% of line value.', 'r1', '2025-01-01')
        now = datetime.now(UTC)
        for key in ('k1', 'k2'):
            submit(self.db, **f.scope, identity=f.who['ravi'], request_key=key, question=CANARY, valid_at=now, known_at=now, context={})
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000,100)")
        self.db.execute("INSERT INTO inference_usage VALUES ('a','u1',now(),'generate','m',10,250,'completed',5,5)")
        result = snapshot(self.db, 'a')
        self.assertEqual(set(result), set(UNITS))
        self.assertEqual((result['answers_queued'], result['answers_running'], result['index_backlog']), (2, 0, 1))
        self.assertEqual((result['model_calls_1h'], result['budget_used_ratio']), (1, 0.25))
        self.assertNotIn('ZEBRA', json.dumps(result))

    def test_worker_emits_stage_counters_and_snapshot_and_logs_failures_by_class(self):
        from ruleledger.ai.governance import Route
        from ruleledger.observability import JsonFormatter
        from ruleledger.worker import Worker, WorkerConfig

        @contextmanager
        def connect():
            yield self.db
        models = {s: Model(f'm-{s}') for s in ('embedding', 'rerank', 'generate', 'verify')}
        routes = {s: Route(f'm-{s}', 100, 0 if s == 'embedding' else 10, 1, 0 if s == 'embedding' else 1) for s in models}
        worker = Worker(WorkerConfig('a', connect, lambda *_: None, Route('m', 100, 10, 1, 1), Model(), routes, models), lane='answer')
        with patch('ruleledger.worker.embedding_index.index_governed', side_effect=RuntimeError(CANARY)), \
             self.assertLogs('ruleledger.worker', level='WARNING') as logs:
            worker.pass_once()
        failure = json.loads(JsonFormatter().format(logs.records[0]))
        self.assertEqual((failure['event'], failure['stage'], failure['error']), ('worker.stage_failed', 'index', 'RuntimeError'))
        self.assertNotIn('ZEBRA', json.dumps(failure))
        stream = io.StringIO()
        worker.emit_metrics(stream=stream)
        counters, snap = [json.loads(l) for l in stream.getvalue().splitlines()]
        self.assertEqual((counters['Lane'], counters['stage_index_errors']), ('answer', 1))
        self.assertIn('answers_queued', snap)
        stream = io.StringIO()
        worker.emit_metrics(stream=stream)  # counters are deltas since the last emission
        self.assertEqual(json.loads(stream.getvalue().splitlines()[0])['stage_index_errors'], 0)


if __name__ == '__main__':
    unittest.main()
