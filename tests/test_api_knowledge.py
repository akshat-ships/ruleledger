"""API contract for change, capture, triage, edit-draft and review-operation routes (no database)."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import importlib.util
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('jwt') and importlib.util.find_spec('fastapi'), 'API dependencies not installed')
class KnowledgeApiTests(unittest.TestCase):
    W = '/v1/workspaces/ap'

    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from fastapi.testclient import TestClient
        from ruleledger.api.config import Settings
        from ruleledger.api.main import create_app
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
        self.settings = Settings('a', 'https://identity.example', 'ruleledger-api', public, 'not-used')

        @contextmanager
        def connection(_settings):
            yield object()
        self.disabled = TestClient(create_app(self.settings, connection_factory=connection))
        self.client = TestClient(create_app(replace(self.settings, governance_database_url='not-used'), governance_connection_factory=connection))

    def headers(self):
        import jwt
        now = datetime.now(UTC)
        token = jwt.encode(dict(iss=self.settings.issuer, aud=self.settings.audience, sub='ravi', iat=now, exp=now + timedelta(minutes=5)),
                           self.key, algorithm='RS256', headers={'typ': 'at+jwt'})
        return {'Authorization': f'Bearer {token}'}

    def test_routes_need_governance_database_and_a_verified_identity(self):
        self.assertEqual(self.disabled.get(self.W + '/changes', headers=self.headers()).status_code, 404)
        with patch('ruleledger.persistence.changes.change_feed', return_value=[]) as feed:
            self.assertEqual(self.client.get(self.W + '/changes').status_code, 401)
            feed.assert_not_called()
            self.assertEqual(self.client.get(self.W + '/changes?limit=5', headers=self.headers()).json(), {'changes': []})
            kwargs = feed.call_args.kwargs
            self.assertEqual((kwargs['organization_id'], kwargs['workspace_id'], kwargs['identity'].subject, kwargs['limit']), ('a', 'ap', 'ravi', 5))
            self.assertEqual(self.client.get(self.W + '/changes?limit=500', headers=self.headers()).status_code, 422)

    def test_each_route_group_calls_its_persistence_function(self):
        h = self.headers()
        calls = [
            ('post', '/changes/pub-1/acknowledgement', None, 'changes.acknowledge', None, {'change_id': 'pub-1'}),
            ('get', '/notifications', None, 'changes.my_notifications', [], {'limit': 50}),
            ('get', '/notification-preferences', None, 'delivery.my_settings', {}, {}),
            ('post', '/subscriptions', {'topic': 'Price tolerance', 'active': False}, 'changes.unsubscribe', None, {'topic': 'Price tolerance'}),
            ('put', '/notification-preferences', {'mode': 'daily_digest'}, 'delivery.set_preference', None, {'mode': 'daily_digest', 'channel': 'email'}),
            ('post', '/capture/know-how', {'answers': {'subject': 'Northwind', 'habit': 'x', 'what_to_do': 'y'}}, 'capture.capture_know_how', 's1', None),
            ('get', '/questions/escalated', None, 'capture.my_escalations', [], {}),
            ('post', '/governance/questions/job-1/reply', {'reply': 'Yes, same 2%.'}, 'capture.reply_to_question', 's2', {'job_id': 'job-1', 'reply': 'Yes, same 2%.'}),
            ('get', '/governance/changes/pub-1/acknowledgements', None, 'changes.acknowledgement_report', {}, {'change_id': 'pub-1'}),
            ('put', '/governance/contacts/priya', {'channel': 'email', 'address': 'priya@example.com'}, 'delivery.set_contact', None,
             {'principal_id': 'priya', 'channel': 'email', 'address': 'priya@example.com'}),
            ('get', '/governance/submissions?status=accepted', None, 'capture.list_submissions', [], {'status': 'accepted'}),
            ('post', '/governance/submissions/s1/decision', {'accept': True, 'rationale': 'Useful'}, 'capture.decide_submission', {'status': 'accepted'},
             {'submission_id': 's1', 'accept': True}),
            ('get', '/governance/sources/teams/revisions/r1/triage', None, 'triage.triage_overview', [], {'source_id': 'teams', 'revision_id': 'r1'}),
            ('post', '/governance/triage/relabel', {'source_id': 'teams', 'revision_id': 'r1', 'unit': 'message:6@2026-04-20T15:00:00Z',
                                                    'label': 'practice', 'rationale': 'Know-how'}, 'triage.relabel_unit', None, {'label': 'practice'}),
            ('get', '/governance/questions-asked', None, 'triage.open_questions', [], {'limit': 100}),
            ('get', '/governance/edit-drafts', None, 'document_edits.list_edit_drafts', [], {'status': 'pending'}),
            ('post', '/governance/edit-drafts/decision', {'change_id': 'p', 'source_id': 's', 'revision_id': 'r', 'locator': 'line:3',
                                                          'applied': True, 'rationale': 'Issued'}, 'document_edits.decide_edit_draft', None, {'applied': True}),
            ('get', '/governance/extraction-drops', None, 'extraction_drops.list_drops', {'drops': [], 'measures': {}}, {'limit': 100}),
            ('post', '/governance/extraction-drops/d1/decision', {'decision': 'real_change', 'statement': 'Tolerance is 2%.'},
             'extraction_drops.decide_drop', 'p1', {'drop_id': 'd1', 'decision': 'real_change', 'statement': 'Tolerance is 2%.', 'kind': None}),
            ('get', '/governance/review-queue', None, 'review_operations.review_queue', [], {}),
            ('put', '/governance/review-targets', {'high_risk_days': 1, 'normal_days': 2}, 'review_operations.set_review_targets', None, {'normal_days': 2}),
            ('get', '/governance/audit-export?since=2026-11-01T00:00:00Z&until=2026-12-01T00:00:00Z', None, 'review_operations.export_audit', [], {}),
            ('put', '/governance/topics/risk', {'topic': 'Vendor bank details', 'risk': 'high', 'rationale': 'Fraud'}, 'review_policy.set_topic_risk', None, {'risk': 'high'}),
            ('post', '/governance/topic-owners', {'topic': 'Vendor bank details', 'principal_id': 'priya', 'active': False},
             'review_policy.revoke_topic_owner', None, {'principal_id': 'priya', 'applicability': '*'}),
            ('post', '/governance/topic-owners', {'topic': 'Price tolerance', 'principal_id': 'priya', 'applicability': {'client': 'Northwind'}},
             'review_policy.grant_topic_owner', None, {'applicability': {'client': 'Northwind'}}),
            ('get', '/governance/setup', None, 'workspace_setup.workspace_setup', {'topics': []}, {}),
            ('get', '/governance/catalog-suggestions', None, 'schema_suggestions.catalog_suggestions', [], {'limit': 50}),
            ('post', '/governance/entities', {'kind': 'client', 'canonical_name': 'Northwind', 'aliases': ['NW']}, 'entities.create_entity',
             ('e1', [{'entity_id': 'e0', 'canonical_name': 'Northwind Retail', 'similarity': 0.9}]), {'aliases': ('NW',)}),
            ('post', '/governance/entities/e1/merge', {'merge_id': 'e2', 'rationale': 'Same client'}, 'entities.merge_entities', None, {'keep_id': 'e1', 'merge_id': 'e2'}),
        ]
        for method, path, body, target, result, expected in calls:
            with self.subTest(path=path), patch('ruleledger.persistence.' + target, return_value=result) as fn:
                response = getattr(self.client, method)(self.W + path, headers=h, **({'json': body} if body is not None else {}))
                self.assertIn(response.status_code, (200, 201), response.text)
                kwargs = fn.call_args.kwargs
                self.assertEqual((kwargs['organization_id'], kwargs['identity'].subject), ('a', 'ravi'))
                for key, value in (expected or {}).items():
                    self.assertEqual(kwargs[key], value)

    def test_me_reports_role_from_membership(self):
        with patch('ruleledger.api.knowledge.whoami', return_value={'principal_id': 'ravi', 'role': 'employee', 'workspace_id': 'ap'}) as fn:
            self.assertEqual(self.client.get(self.W + '/me', headers=self.headers()).json()['role'], 'employee')
            self.assertEqual(fn.call_args.kwargs['identity'].subject, 'ravi')

    def test_validation_and_error_mapping_never_echo_content(self):
        from psycopg import IntegrityError
        from ruleledger.persistence.changes import ChangeUnavailable
        from ruleledger.persistence.publication import PublicationRejected
        h = self.headers()
        for body in ({'reply': 'x', 'reviewer_id': 'spoof'}, {'reply': ''}):
            self.assertEqual(self.client.post(self.W + '/governance/questions/j/reply', json=body, headers=h).status_code, 422)
        self.assertEqual(self.client.post(self.W + '/governance/triage/relabel', headers=h, json={
            'source_id': 's', 'revision_id': 'r', 'unit': 'u', 'label': 'approved', 'rationale': 'x'}).status_code, 422)
        self.assertEqual(self.client.post(self.W + '/capture/know-how', headers=h, json={'answers': {'colour': 'blue'}}).status_code, 422)
        for error, status in ((ChangeUnavailable('private change text'), 404), (PublicationRejected('private evidence'), 404),
                              (IntegrityError('private row'), 409), (ValueError('private value'), 422), (RuntimeError('private trace'), 503)):
            with self.subTest(error=type(error).__name__), patch('ruleledger.persistence.changes.acknowledge', side_effect=error):
                response = self.client.post(self.W + '/changes/p/acknowledgement', headers=h)
                self.assertEqual(response.status_code, status)
                self.assertNotIn('private', response.text)

    def test_microsoft_onboarding_accepts_conversation_providers(self):
        h = self.headers()
        path = self.W + '/governance/microsoft-onboarding'
        body = {'collection_id': '11111111-1111-4111-8111-111111111111!!19!capchannel01!athread.tacv2', 'authorized': True,
                'provider': 'microsoft-teams-channel'}
        with patch('ruleledger.api.governance.request_microsoft_collection', return_value={'request_id': 'r', 'status': 'awaiting_admin_validation'}) as fn:
            self.assertEqual(self.client.post(path, json=body, headers=h).status_code, 202)
            self.assertEqual(fn.call_args.kwargs['provider'], 'microsoft-teams-channel')
            self.client.post(path, json={k: v for k, v in body.items() if k != 'provider'}, headers=h)
            self.assertEqual(fn.call_args.kwargs['provider'], 'microsoft-drive')  # existing clients unchanged
        self.assertEqual(self.client.post(path, json=dict(body, provider='slack'), headers=h).status_code, 422)

    def test_committed_openapi_description_is_current(self):
        import json
        from pathlib import Path
        from ruleledger.api.openapi_export import spec
        committed = json.loads((Path(__file__).resolve().parents[1] / 'docs/api/openapi.json').read_text())
        self.assertEqual(committed, json.loads(json.dumps(spec(), sort_keys=True)),
                         'Run: PYTHONPATH=backend/src python -m ruleledger.api.openapi_export docs/api/openapi.json')


if __name__ == '__main__':
    unittest.main()
