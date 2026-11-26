from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ruleledger.ai.governance import Route
from ruleledger.worker import Worker,WorkerConfig


class WorkerTests(unittest.TestCase):
    def test_fair_ingestion_and_sanitized_failure_backoff(self):
        calls=[]
        @contextmanager
        def connect():
            yield SimpleNamespace(autocommit=True,info=SimpleNamespace(transaction_status=SimpleNamespace(name='IDLE')))
        config=WorkerConfig('a',connect,extraction_route=Route('fixture',10,5,2,3),extraction_model=SimpleNamespace(model_id='fixture'))
        clock=[0]
        worker=Worker(config,lane='ingestion',clock=lambda:clock[0])
        def fail(*args):
            calls.append('parse')
            raise RuntimeError('sensitive synthetic payload')
        with patch('ruleledger.worker.intake.process_one',side_effect=fail), \
             patch('ruleledger.worker.extraction_jobs.discover',side_effect=lambda *args: calls.append('discover') or 1), \
             patch('ruleledger.worker.extraction_jobs.process_one',side_effect=lambda *args,**kwargs: calls.append('extract') or True):
            with self.assertLogs('ruleledger.worker',level='WARNING') as captured:
                self.assertTrue(worker.pass_once())
            self.assertNotIn('sensitive synthetic payload',' '.join(captured.output))
            self.assertEqual(calls,['parse','discover','extract'])
            worker.pass_once()
            self.assertEqual(calls,['parse','discover','extract','discover','extract'])
        self.assertEqual(worker.metrics()['parse']['errors'],1)

    def test_stop_prevents_additional_stages(self):
        stop=Event()
        @contextmanager
        def connect():
            yield SimpleNamespace(autocommit=True,info=SimpleNamespace(transaction_status=SimpleNamespace(name='IDLE')))
        config=WorkerConfig('a',connect,extraction_route=Route('fixture',10,5,2,3),extraction_model=SimpleNamespace(model_id='fixture'))
        worker=Worker(config,lane='ingestion')
        with patch('ruleledger.worker.intake.process_one',side_effect=lambda *a:stop.set() or True), \
             patch('ruleledger.worker.extraction_jobs.discover') as discover:
            worker.run(stop)
        discover.assert_not_called()

    def test_missing_model_configuration_fails_before_connecting(self):
        with self.assertRaises(ValueError):
            Worker(WorkerConfig('a',lambda:None),lane='answer')
