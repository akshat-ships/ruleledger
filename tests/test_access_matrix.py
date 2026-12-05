"""Permission regression suite (ACL-01): every path that shows knowledge, evidence or someone's question,
for every kind of person, and every way access ends.

Two published rules: R1 cites the SOP, R2 cites a client memo only some people may read. Each path is
probed for the set of rules (or the private item) a persona can see; the expected table below is the
specification and `docs/security/ACCESS_MATRIX.md` is generated from it (a test keeps them in sync).
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import unittest
from uuid import uuid4

try:
    from test_changes import ChangeFixture
except ImportError:
    from tests.test_changes import ChangeFixture

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 'docs/security/ACCESS_MATRIX.md'
ISSUER = 'https://id.example'
R1, R2 = 'R1', 'R2'
STATEMENTS = {R1: 'Price tolerance is 2% of line value.', R2: 'Northwind invoices have a price tolerance of 3% of line value.'}

PERSONAS = {
    'owner': 'Process owner, reads both sources',
    'priya': 'Reviewer, reads both sources',
    'ravi': 'Employee, reads both sources',
    'meena': 'Employee, reads the SOP only',
    'arjun': 'Employee, reads neither source',
    'outsider': 'Member of another workspace only, reads both sources',
    'gone': 'Deactivated person (still listed as a member, grants intact)',
    'unbound': 'Identity link turned off',
    'stranger': 'Identity from another organization',
}
ALL = tuple(PERSONAS)
BOTH, SOP_ONLY, NONE = {R1, R2}, {R1}, set()
READERS = {'owner': BOTH, 'priya': BOTH, 'ravi': BOTH, 'meena': SOP_ONLY}


def rules(readers=READERS):
    return {p: readers.get(p, NONE) for p in ALL}


def only(*people):
    return {p: p in people for p in ALL}


# path -> (what it is, expected per persona). Rule paths expect a set of visible rules; the rest expect True/False.
MATRIX = {
    'lookup': ('Exact rule lookup "as of" a date (API, web)', rules()),
    'search': ('Lexical search (API, web, agents)', rules()),
    'vector_search': ('Semantic search over embeddings', rules()),
    'hybrid_search': ('Hybrid search used to answer', rules()),
    'answer': ("Reading one's own answer that cites the rule (web, history)", rules()),
    'teams_reply': ('Teams answer card sent by the worker', rules()),
    'change_feed': ('Rule changes feed (web, agents)', rules()),
    'notifications': ('In-app notifications', rules()),
    'delivery': ('Email/Teams notification sent by the worker', rules()),
    'agent_api': ('Agent API (MCP) search_rules, with a real token', rules()),
    'question_history': ("Someone else's question text (ravi asked it)", only('ravi')),
    'my_escalations': ("An escalated question's status (ravi escalated it)", only('ravi')),
    'expert_question': ('The escalated question, to the expert it was sent to (priya)', only('priya')),
    'review_evidence': ('Evidence passages of a candidate assigned to priya (cites the memo)', only('priya')),
    'pending_reviews': ('List of reviews assigned to me', only('priya')),
    'source_inventory': ('Document inventory', only('owner')),
    'acknowledgements': ('Who acknowledged a change', only('owner')),
    'review_queue': ('Review deadlines across reviewers', only('owner')),
    'submissions': ('Expert answers and know-how waiting for the owner', only('owner')),
    'workspace_setup': ('Topic owners, members and contacts', only('owner')),
    'audit_export': ('Governance audit export', only('owner')),
}

REVOCATIONS = {
    'grant_revoked': ('Read grant for the memo revoked', SOP_ONLY),
    'grant_expired': ('Read grant for the memo expired', SOP_ONLY),
    'membership_ended': ('Workspace membership ended', NONE),
    'person_deactivated': ('Person deactivated', NONE),
    'identity_unlinked': ('Identity link turned off', NONE),
    'person_suspended': ('Person suspended by an administrator (admin suspend-person)', NONE),
}
REVOKED_PATHS = ('lookup', 'search', 'vector_search', 'hybrid_search', 'answer', 'teams_reply', 'change_feed', 'notifications', 'delivery', 'agent_api')
SCIM_PATHS = ('lookup', 'search', 'vector_search', 'hybrid_search', 'change_feed', 'notifications')  # checked directly for a provisioned person


def render_doc() -> str:
    def cell(value):
        if isinstance(value, set):
            return ', '.join(sorted(value)) or '—'
        return 'yes' if value else '—'
    lines = ['# Access matrix (ACL-01)', '',
             'Generated from `tests/test_access_matrix.py`, which checks every cell against PostgreSQL. Do not edit by hand.', '',
             'R1 is a rule citing the SOP; R2 is a rule citing a client memo. A cell lists what that person sees on that path.', '',
             '## People', '', '| Persona | Who |', '| --- | --- |']
    lines += [f'| {p} | {d} |' for p, d in PERSONAS.items()]
    lines += ['', '## Paths', '', '| Path | What | ' + ' | '.join(ALL) + ' |', '| --- | --- |' + ' --- |' * len(ALL)]
    lines += [f'| {path} | {what} | ' + ' | '.join(cell(expected[p]) for p in ALL) + ' |' for path, (what, expected) in MATRIX.items()]
    lines += ['', '## When access ends', '',
              'Starting from ravi (reads both sources), with an answer, a Teams reply, a subscription and a pending notification',
              'already created, each change below is applied and every path is checked again. Disabling a person in Entra',
              '(SCIM) is checked directly on the paths marked —, under both their sign-in and Teams identities; it works by',
              'deactivating the person and turning off their identity links, so the other paths follow from the rows above.', '',
              '| Change | ' + ' | '.join(REVOKED_PATHS) + ' |',
              '| --- |' + ' --- |' * len(REVOKED_PATHS)]
    lines += [f'| {what} | ' + ' | '.join(cell(left) for _ in REVOKED_PATHS) + ' |' for what, left in REVOCATIONS.values()]
    lines += ['| Disabled in Entra (SCIM) | ' + ' | '.join(cell(NONE) if path in SCIM_PATHS else 'as deactivated' for path in REVOKED_PATHS) + ' |', '']
    return '\n'.join(lines)


class MatrixDocumentTests(unittest.TestCase):
    def test_document_matches_the_suite(self):
        if os.environ.get('RULELEDGER_WRITE_ACCESS_MATRIX') == '1':
            DOC.parent.mkdir(parents=True, exist_ok=True)
            DOC.write_text(render_doc())
        self.assertEqual(DOC.read_text(), render_doc(), 'Regenerate with RULELEDGER_WRITE_ACCESS_MATRIX=1')


class Embedding:
    model_id = 'fixture-embedding-v1'

    def embed(self, text):
        from ruleledger.ai.embeddings import DIMENSIONS
        vector = [0.0] * DIMENSIONS
        vector[1] = 1.0
        return vector


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL') and importlib.util.find_spec('fastapi') and importlib.util.find_spec('jwt'),
                     'PostgreSQL and API dependencies required')
class AccessMatrixTests(ChangeFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from ruleledger.persistence.authorization import IdentityReference
        from ruleledger.persistence.catalog import register_catalog_claim
        from ruleledger.persistence.changes import fan_out, subscribe
        from ruleledger.persistence.hybrid import index_claim
        db = self.db
        db.execute("INSERT INTO source_resources VALUES ('a','memo','synthetic:memo')")
        db.execute("INSERT INTO source_revisions VALUES ('a','memo','r1',repeat('b',64),now())")
        db.execute("INSERT INTO workspace_sources VALUES ('a','ap','memo')")
        db.execute("INSERT INTO workspaces VALUES ('a','tax','Tax')")
        db.execute("INSERT INTO organizations VALUES ('b','B')")
        for person, role, workspace in (('outsider', 'employee', 'tax'), ('gone', 'employee', 'ap'), ('unbound', 'employee', 'ap')):
            db.execute("INSERT INTO principals VALUES ('a',%s,true)", (person,))
            db.execute("INSERT INTO workspace_memberships VALUES ('a',%s,%s,%s,true)", (workspace, person, role))
            db.execute("INSERT INTO identity_bindings VALUES ('a',%s,%s,%s,true)", (ISSUER, person, person))
        db.execute("INSERT INTO principals VALUES ('b','stranger',true)")
        db.execute("INSERT INTO identity_bindings VALUES ('b',%s,'stranger','stranger',true)", (ISSUER,))
        for person in ('owner', 'priya', 'ravi', 'outsider', 'gone', 'unbound'):
            for source, revision in (('memo', 'r1'), ('sop', 'r1'), ('sop', 'r2')):
                db.execute("""INSERT INTO revision_access_grants VALUES ('a',%s,%s,%s,now()+interval '1 day',NULL)
                    ON CONFLICT DO NOTHING""", (source, revision, person))
        self.who.update({p: IdentityReference(ISSUER, p) for p in ('outsider', 'gone', 'unbound', 'stranger')})
        for person in ('owner', 'priya', 'ravi', 'meena', 'arjun', 'gone', 'unbound'):
            subscribe(db, **self.scope, identity=self.who[person])
        self.claims = {R1: self.claim, R2: register_catalog_claim(db, **self.scope, owner_id='owner', topic='Price tolerance',
                                                                  label='Northwind percent', applicability={})}
        self.changes, self.versions = {}, {}
        for rule, source in ((R1, 'sop'), (R2, 'memo')):
            self.changes[rule], self.versions[rule] = self.publish_rule(rule, source)
        now = datetime.now(UTC)
        for rule in (R1, R2):
            index_claim(db, model=Embedding(), **self.scope, identity=self.who['owner'], claim_id=self.claims[rule], valid_at=now, known_at=now, context={})
        fan_out(db, 'a', limit=20)
        # Activate the two people whose access is turned off after setup (so their rows exist like everyone else's).
        db.execute("UPDATE principals SET active=false WHERE organization_id='a' AND id='gone'")
        db.execute("UPDATE identity_bindings SET active=false WHERE organization_id='a' AND subject='unbound'")
        self.jobs = {}

    def publish_rule(self, rule, source):
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        cid = str(uuid4())
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','ap',%s,%s,%s,'2026-01-01','owner',now())""", (cid, self.claims[rule], STATEMENTS[rule]))
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,%s,'r1','line:1')", (cid, source))
        assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=cid, reviewer_id='priya', rationale='route')
        preview = preview_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid)
        decide_candidate(self.db, **self.scope, identity=self.who['priya'], candidate_id=cid, decision_digest=preview['decision_digest'],
                         approve=True, rationale='Checked')
        return self.db.execute('SELECT p.id,v.id FROM publications p JOIN claim_versions v ON v.publication_id=p.id WHERE p.candidate_id=%s',
                               (cid,)).fetchone()

    # --- helpers

    def seen(self, text: str) -> set:
        return {r for r, s in STATEMENTS.items() if s in text}

    def scope_for(self, person):
        now = datetime.now(UTC)
        return dict(**self.scope, identity=self.who[person], valid_at=now, known_at=now, context={})

    def answered_jobs(self, person):
        """One answered job per rule owned by this person (as the answer worker would have stored it)."""
        from ruleledger.persistence.answer_jobs import _digest
        from ruleledger.persistence.knowledge_read import read_claim
        if person in self.jobs:
            return self.jobs[person]
        exists = self.db.execute("SELECT 1 FROM principals WHERE organization_id='a' AND id=%s", (person,)).fetchone()
        jobs = {}
        for rule in (R1, R2):
            if not exists:
                continue
            current = read_claim(self.db, **self.scope_for('owner'), claim_id=self.claims[rule])
            if current is None:  # nothing to answer from (e.g. the rule was erased)
                continue
            jid = str(uuid4())
            card = {'kind': 'answer', 'question': 'q', 'as_of': None, 'rule_text': STATEMENTS[rule], 'citations': [], 'older_sources': [], 'calculation': None}
            self.db.execute("""INSERT INTO answer_jobs (organization_id,workspace_id,id,principal_id,issuer,subject,request_key,question,valid_at,known_at,
                context,status,result,manifest) VALUES ('a','ap',%s,%s,%s,%s,%s,'What is the tolerance?',now(),now(),'{}','answered',%s::jsonb,%s::jsonb)""",
                            (jid, person, ISSUER, person, jid, json.dumps({'card': card}),
                             json.dumps([{'claim_id': self.claims[rule], 'digest': _digest(current)}])))
            jobs[rule] = jid
        self.jobs[person] = jobs
        return jobs

    @contextmanager
    def same_db(self, *_a, **_k):
        yield self.db

    def agent_client(self):
        if not hasattr(self, '_agent'):
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
            from fastapi.testclient import TestClient
            from ruleledger.api.config import Settings
            from ruleledger.api.main import create_app
            self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            public = self._key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()
            settings = Settings('a', ISSUER, 'api', public, 'x', enable_agent_api=True)
            self._agent = TestClient(create_app(settings, connection_factory=self.same_db))
        return self._agent

    def token(self, person):
        import jwt
        now = datetime.now(UTC)
        return jwt.encode(dict(iss=ISSUER, aud='api', sub=person, iat=now, exp=now + timedelta(minutes=5)), self._key, algorithm='RS256',
                          headers={'typ': 'at+jwt'})

    def denied(self, fn):
        from ruleledger.persistence.answer_jobs import JobUnavailable
        from ruleledger.persistence.changes import ChangeUnavailable
        from ruleledger.persistence.publication import PublicationRejected
        try:
            value = fn()
        except (PublicationRejected, ChangeUnavailable, JobUnavailable, ValueError):
            return True
        return not value

    # --- probes: what this person sees on this path

    def probe(self, path, person):
        from ruleledger.persistence import changes, delivery, teams
        from ruleledger.persistence.answer_jobs import get_result, list_jobs
        from ruleledger.persistence.hybrid import hybrid_search, search_vectors
        from ruleledger.persistence.knowledge_read import read_claim, search_claims
        db, scope, ident = self.db, self.scope, self.who[person]
        if path == 'lookup':
            return {r for r in (R1, R2) if read_claim(db, **self.scope_for(person), claim_id=self.claims[r])}
        if path == 'search':
            return self.seen(json.dumps([h['statement'] for h in search_claims(db, **self.scope_for(person), question='price tolerance line value')]))
        if path in ('vector_search', 'hybrid_search'):
            vector = Embedding().embed('x')
            if path == 'vector_search':
                hits = search_vectors(db, **self.scope_for(person), model_id=Embedding.model_id, query_vector=vector)
            else:
                hits = hybrid_search(db, **self.scope_for(person), question='price tolerance', query_vector=vector, model_id=Embedding.model_id)
            return self.seen(json.dumps([h['statement'] for h in hits]))
        if path == 'answer':
            return {r for r, j in self.answered_jobs(person).items()
                    if (get_result(db, **scope, identity=ident, job_id=j) or {}).get('status') == 'answered'}
        if path == 'teams_reply':
            out = set()
            for rule, job in self.answered_jobs(person).items():
                row = (scope['workspace_id'], job, ISSUER, person, None, None, None, 1, 'answered', False)
                _, activity = teams.render(db, 'a', row, app_url='https://app.example', detail='full')
                out |= self.seen(json.dumps(activity))
            return out
        if path == 'change_feed':
            try:
                return self.seen(json.dumps(changes.change_feed(db, **scope, identity=ident), default=str))
            except (changes.ChangeUnavailable, ValueError):
                return set()
        if path == 'notifications':
            try:
                items = changes.my_notifications(db, **scope, identity=ident)
            except (changes.ChangeUnavailable, ValueError):
                return set()
            return {r for r in (R1, R2) if self.changes[r] in json.dumps(items, default=str)}
        if path == 'delivery':
            sent = []
            # Delivery is a worker pass over everyone; collect what this person would have been sent.
            delivery_sent = getattr(self, '_delivered', None)
            if delivery_sent is None:
                delivery_sent = self._delivered = []
                changes.deliver(db, 'a', lambda principal, kind, message: delivery_sent.append((principal, message)) or 'test', limit=100)
            sent = [m for p, m in delivery_sent if p == person]
            return self.seen(json.dumps(sent, default=str))
        if path == 'agent_api':
            client = self.agent_client()
            reply = client.post('/v1/workspaces/ap/mcp', headers={'Authorization': 'Bearer ' + self.token(person), 'Accept': 'application/json',
                                'MCP-Protocol-Version': '2025-11-25'},
                                json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'search_rules', 'arguments': {'question': 'price tolerance line value'}}})
            return self.seen(json.dumps(reply.json().get('result', {}).get('structuredContent', {})))
        if path == 'question_history':
            if 'question' not in self.__dict__:
                self.question = self.answered_jobs('ravi')[R1]
            return not self.denied(lambda: [j for j in list_jobs(db, **scope, identity=ident) if j['job_id'] == self.question])
        if path in ('my_escalations', 'expert_question'):
            job = self.escalated()
            if path == 'my_escalations':
                from ruleledger.persistence.capture import my_escalations
                return not self.denied(lambda: [q for q in my_escalations(db, **scope, identity=ident) if q['job_id'] == job])
            from ruleledger.persistence.human_review import preview_question
            return not self.denied(lambda: preview_question(db, **scope, identity=ident, job_id=job))
        if path in ('review_evidence', 'pending_reviews'):
            from ruleledger.persistence.human_review import list_pending, preview_candidate
            candidate = self.pending_candidate()
            if path == 'review_evidence':
                return not self.denied(lambda: STATEMENTS[R2] in json.dumps(preview_candidate(db, **scope, identity=ident, candidate_id=candidate), default=str))
            return not self.denied(lambda: candidate in list_pending(db, **scope, identity=ident)['candidates'])
        owner_only = {
            'source_inventory': lambda: __import__('ruleledger.persistence.source_inventory', fromlist=['x']).list_revisions(db, **scope, identity=ident),
            'acknowledgements': lambda: changes.acknowledgement_report(db, **scope, identity=ident, change_id=self.changes[R2]),
            'review_queue': lambda: __import__('ruleledger.persistence.review_operations', fromlist=['x']).review_queue(db, **scope, identity=ident) or [1],
            'submissions': lambda: __import__('ruleledger.persistence.capture', fromlist=['x']).list_submissions(db, **scope, identity=ident) or [1],
            'workspace_setup': lambda: __import__('ruleledger.persistence.workspace_setup', fromlist=['x']).workspace_setup(db, **scope, identity=ident),
            'audit_export': lambda: __import__('ruleledger.persistence.review_operations', fromlist=['x']).export_audit(
                db, **scope, identity=ident, since=datetime.now(UTC) - timedelta(days=1), until=datetime.now(UTC) + timedelta(minutes=1)) or [1],
        }
        _ = delivery
        return not self.denied(owner_only[path])

    def escalated(self):
        from ruleledger.persistence.human_review import escalate_question
        if not hasattr(self, '_escalated'):
            job = str(uuid4())
            self.db.execute("""INSERT INTO answer_jobs (organization_id,workspace_id,id,principal_id,issuer,subject,request_key,question,valid_at,known_at,
                context,status) VALUES ('a','ap',%s,'ravi',%s,'ravi',%s,'Does the memo apply to Contoso?',now(),now(),'{}','needs_review')""", (job, ISSUER, job))
            escalate_question(self.db, **self.scope, identity=self.who['ravi'], job_id=job, reviewer_id='priya', consent=True)
            self._escalated = job
        return self._escalated

    def pending_candidate(self):
        from ruleledger.persistence.human_review import assign_candidate
        if not hasattr(self, '_candidate'):
            cid = str(uuid4())
            self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at,replaces_version_id)
                VALUES ('a','ap',%s,%s,%s,'2026-06-01','owner',now(),%s)""", (cid, self.claims[R2], STATEMENTS[R2], self.versions[R2]))
            self.db.execute("INSERT INTO candidate_evidence VALUES ('a','ap',%s,'memo','r1','line:1')", (cid,))
            assign_candidate(self.db, **self.scope, identity=self.who['owner'], candidate_id=cid, reviewer_id='priya', rationale='route')
            self._candidate = cid
        return self._candidate

    # --- the suite

    def test_every_path_for_every_person(self):
        failures = []
        for path, (_, expected) in MATRIX.items():
            for person in ALL:
                got = self.probe(path, person)
                if got != expected[person]:
                    failures.append(f'{path} / {person}: expected {expected[person]}, got {got}')
        self.assertEqual(failures, [])

    def revoke(self, how, person='ravi'):
        db = self.db
        if how == 'grant_revoked':
            db.execute("UPDATE revision_access_grants SET revoked_at=now() WHERE principal_id=%s AND source_id='memo'", (person,))
        elif how == 'grant_expired':
            db.execute("UPDATE revision_access_grants SET expires_at=now()-interval '1 second' WHERE principal_id=%s AND source_id='memo'", (person,))
        elif how == 'membership_ended':
            db.execute("UPDATE workspace_memberships SET active=false WHERE principal_id=%s", (person,))
        elif how == 'person_deactivated':
            db.execute("UPDATE principals SET active=false WHERE organization_id='a' AND id=%s", (person,))
        elif how == 'identity_unlinked':
            db.execute("UPDATE identity_bindings SET active=false WHERE organization_id='a' AND subject=%s", (person,))
        elif how == 'person_suspended':
            from ruleledger.persistence.suspension import suspend_person
            suspend_person(db, organization_id='a', principal_id=person, actor='admin', reason='Incident containment test')

    def test_access_ends_on_every_path_after_it_is_revoked(self):
        for how, (_, left) in REVOCATIONS.items():
            with self.subTest(how):
                self.tearDown_and_setUp()
                for path in REVOKED_PATHS:  # before: ravi sees both rules everywhere
                    if path not in ('delivery',):
                        self.assertEqual(self.probe(path, 'ravi'), BOTH, f'{how}: {path} before')
                self.revoke(how)
                for path in REVOKED_PATHS:
                    self.assertEqual(self.probe(path, 'ravi'), left, f'{how}: {path} after')

    def tearDown_and_setUp(self):
        for name in ('_delivered', 'jobs', '_escalated', '_candidate', '_agent', 'question'):
            self.__dict__.pop(name, None)
        self.doCleanups()
        self.setUp()

    def test_reviewer_loses_evidence_when_the_grant_ends(self):
        self.assertTrue(self.probe('review_evidence', 'priya'))
        self.revoke('grant_revoked', 'priya')
        self.assertFalse(self.probe('review_evidence', 'priya'))

    def test_deprovisioning_in_entra_ends_access(self):
        from ruleledger.persistence import provisioning as prov
        from ruleledger.persistence.authorization import IdentityReference
        tenant = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
        oid = '0f0f0f0f-1111-2222-3333-444444444444'
        user = prov.create_user(self.db, organization_id='a', tenant_id=tenant, body={'userName': 'anita@contoso.example', 'externalId': oid})
        prov.create_group(self.db, organization_id='a', tenant_id=tenant, body={'displayName': 'AP Team', 'members': [{'value': user['id']}]})
        prov.map_group(self.db, organization_id='a', tenant_id=tenant, workspace_id='ap', group_name='AP Team', role='employee', actor='owner')
        for source, revision in (('memo', 'r1'), ('sop', 'r1'), ('sop', 'r2')):
            self.db.execute("INSERT INTO revision_access_grants VALUES ('a',%s,%s,'anita',now()+interval '1 day',NULL)", (source, revision))
        for issuer in (f'https://login.microsoftonline.com/{tenant}/v2.0', f'urn:ruleledger:teams:{tenant}'):
            self.who['anita'] = IdentityReference(issuer, oid)
            self.assertEqual(self.probe('lookup', 'anita'), BOTH)
        prov.update_user(self.db, organization_id='a', tenant_id=tenant, user_id=user['id'], operations=[{'op': 'replace', 'path': 'active', 'value': 'False'}])
        for issuer in (f'https://login.microsoftonline.com/{tenant}/v2.0', f'urn:ruleledger:teams:{tenant}'):
            self.who['anita'] = IdentityReference(issuer, oid)
            for path in SCIM_PATHS:
                self.assertEqual(self.probe(path, 'anita'), NONE, f'{issuer}: {path}')


if __name__ == '__main__':
    unittest.main()
