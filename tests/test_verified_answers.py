import json
import unittest

from ruleledger.ai.gateway import ModelReply
from ruleledger.domain.verified_answers import compose_answer


class Stage:
    def __init__(self, model_id, response, callback=None):
        self.model_id, self.response, self.callback = model_id, response, callback
        self.calls = 0

    def complete(self, system, document):
        self.calls += 1
        self.payload = json.loads(document)
        if self.callback:
            self.callback()
        response = self.response(self.payload) if callable(self.response) else self.response
        return ModelReply(json.dumps(response), 0, 0)


class VerifiedAnswerTests(unittest.TestCase):
    def setUp(self):
        self.hits = [{'version_id': 'v1', 'statement': 'Deadline is November 30', 'evidence': [{'locator': 'section 2'}]},
                     {'version_id': 'v2', 'statement': 'Finance cutoff is December 5', 'evidence': [{'locator': 'section 3'}]}]
        self.reranker = Stage('rank', ['v1'])
        self.generator = Stage('gen', [{'text': 'Submit by November 30.', 'version_ids': ['v1']}])
        self.verifier = Stage('verify', {'sentences': ['supported'], 'complete': True})

    def answer(self, **kwargs):
        return compose_answer(**{**dict(question='When is the deadline?', hits=self.hits, reranker=self.reranker,
                                     generator=self.generator, verifier=self.verifier, still_authorized=lambda: True), **kwargs})

    def test_success_with_database_citations_and_full_verification_context(self):
        result = self.answer()
        self.assertEqual(result['status'], 'model_verified')
        self.assertEqual(result['sentences'][0]['citations'][0]['evidence'], self.hits[0]['evidence'])
        self.assertEqual(len(self.generator.payload['claims']), 1)
        self.assertEqual(len(self.verifier.payload['claims']), 2)

    def test_invalid_rank_abstains_without_generator(self):
        for value in (['v3'], ['v1', 'v1'], [], {'id': 'v1'}):
            self.reranker.response = value
            self.assertEqual(self.answer()['status'], 'abstained')
        self.assertEqual(self.generator.calls, 0)

    def test_unknown_citation_and_invented_number_abstain(self):
        for text, refs in [('Submit by November 30.', ['v2']), ('Submit by November 29.', ['v1']), ('Submit.', [])]:
            self.generator.response = [{'text': text, 'version_ids': refs}]
            self.assertEqual(self.answer()['status'], 'abstained')
        self.assertEqual(self.verifier.calls, 0)

    def test_unclear_or_incomplete_or_invalid_verdict_abstains(self):
        for verdict in ({'sentences': ['unclear'], 'complete': True}, {'sentences': ['unsupported'], 'complete': True},
                        {'sentences': ['supported'], 'complete': False}, {'sentences': ['supported'], 'complete': 1}, []):
            self.verifier.response = verdict
            self.assertEqual(self.answer()['status'], 'abstained')

    def test_revocation_after_synthesis_prevents_verifier(self):
        checks = iter([True, True, False])
        self.assertEqual(self.answer(still_authorized=lambda: next(checks))['status'], 'abstained')
        self.assertEqual(self.verifier.calls, 0)

    def test_revocation_before_delivery_abstains(self):
        checks = iter([True, True, True, False])
        self.assertEqual(self.answer(still_authorized=lambda: next(checks))['status'], 'abstained')

    def test_empty_evidence_and_same_model(self):
        self.assertEqual(self.answer(hits=[])['status'], 'abstained')
        self.assertEqual(self.reranker.calls, 0)
        with self.assertRaises(ValueError):
            self.answer(verifier=self.generator)
