"""Embedding index maintenance: published versions get embeddings automatically (found missing in M9b)."""

from datetime import UTC, datetime
import os
import unittest

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture


class Counting:
    model_id = 'fixture-embedding'

    def __init__(self, on_call=None):
        self.calls, self.on_call = [], on_call

    def embed(self, text):
        self.calls.append(text)
        if self.on_call:
            self.on_call(text)
        return [1.0] + [0.0] * 1023

    def embed_with_usage(self, text):
        return self.embed(text), 7


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class EmbeddingIndexTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.first = self.publish('Invoices may exceed the PO price by up to 1% of line value.', 'r1', '2025-01-01')[1]
        self.second = self.publish('Invoices may exceed the PO price by up to 2% of line value.', 'r2', '2026-04-01', replaces=self.first)[1]

    def embedded(self):
        return dict(self.db.execute('SELECT version_id,model_id FROM claim_embeddings').fetchall())

    def test_every_version_is_embedded_once(self):
        from ruleledger.persistence.embedding_index import index_pending
        versions = {r[0] for r in self.db.execute('SELECT id FROM claim_versions').fetchall()}
        self.assertGreaterEqual(len(versions), 3)  # supersession re-cuts the first version
        model = Counting()
        self.assertEqual(index_pending(self.db, 'a', model=model), len(versions))
        self.assertEqual(set(self.embedded()), versions)
        self.assertEqual(index_pending(self.db, 'a', model=model), 0)  # nothing left: no further model calls
        self.assertEqual(len(model.calls), len(versions))

    def test_vector_search_now_finds_published_rules(self):
        from ruleledger.persistence.embedding_index import index_pending
        from ruleledger.persistence.hybrid import search_vectors
        args = dict(**self.scope, identity=self.who['ravi'], valid_at=datetime.now(UTC), known_at=datetime.now(UTC), context={},
                    model_id='fixture-embedding', query_vector=[1.0] + [0.0] * 1023)
        self.assertEqual(search_vectors(self.db, **args), [])  # before: nothing indexed, vector search silently empty
        index_pending(self.db, 'a', model=Counting())
        self.assertEqual([h['statement'] for h in search_vectors(self.db, **args)], ['Invoices may exceed the PO price by up to 2% of line value.'])
        self.assertEqual(search_vectors(self.db, **{**args, 'identity': self.who['arjun']}), [])  # still fenced by access

    def test_erased_and_changed_versions_are_not_embedded(self):
        from ruleledger.persistence.embedding_index import index_pending
        self.db.execute("UPDATE claim_versions SET statement='[removed]', purged_at=now() WHERE id=%s", (self.second,))

        def change_meanwhile(text):  # the version changes while the model call is in flight
            if '1%' in text:
                self.db.execute("UPDATE claim_versions SET statement='[removed]', purged_at=now() WHERE statement=%s", (text,))
        model = Counting(on_call=change_meanwhile)
        self.assertEqual(index_pending(self.db, 'a', model=model), 0)
        self.assertEqual(self.embedded(), {})
        self.assertNotIn('[removed]', model.calls)

    def test_indexing_waits_for_an_erasure_in_progress_and_then_skips_it(self):
        import threading
        import psycopg
        from ruleledger.persistence.embedding_index import EMBEDDING_LOCK_EXCLUSIVE, index_pending
        eraser = psycopg.connect(os.environ['RULELEDGER_TEST_DATABASE_URL'])  # explicit transaction, like purge_source
        self.addCleanup(eraser.close)
        eraser.execute('SET search_path TO "%s", public' % self.schema)
        eraser.execute(EMBEDDING_LOCK_EXCLUSIVE, ('a',))
        eraser.execute("UPDATE claim_versions SET statement='[removed]', purged_at=now()")  # not committed yet
        results = []
        indexer = threading.Thread(target=lambda: results.append(index_pending(self.db, 'a', model=Counting())))
        indexer.start()
        indexer.join(1.0)
        self.assertTrue(indexer.is_alive())  # blocked behind the erasure, not writing
        eraser.commit()
        indexer.join(10)
        self.assertEqual(results, [0])
        self.assertEqual(self.embedded(), {})

    def test_governed_indexing_is_metered_and_respects_the_budget(self):
        from ruleledger.ai.governance import BudgetDenied, Route
        from ruleledger.persistence.embedding_index import index_governed
        routes, models = {'embedding': Route('fixture-embedding', 1000, 0, 1, 0)}, {'embedding': Counting()}
        with self.assertRaises(BudgetDenied):  # no budget configured: nothing is embedded for free
            index_governed(self.db, 'a', approved_routes=routes, models=models)
        self.db.execute("INSERT INTO inference_budgets VALUES ('a',1000000,100)")
        written = index_governed(self.db, 'a', approved_routes=routes, models=models)
        self.assertGreater(written, 0)
        self.assertEqual(self.db.execute("SELECT count(*), sum(input_tokens) FROM inference_usage WHERE stage='embedding'").fetchone(), (written, 7 * written))

    def test_worker_answer_lane_runs_the_index_stage(self):
        from ruleledger.worker import LANES
        self.assertIn('index', LANES['answer'])
        self.assertIn('index', LANES['all'])


if __name__ == '__main__':
    unittest.main()
