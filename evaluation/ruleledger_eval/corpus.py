"""Build a suite's corpus in a fresh schema through the product's own publication path."""

from datetime import UTC, date, datetime, time, timedelta
import json
from pathlib import Path
import time as clock
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
ISSUER = 'https://eval.example'
ORG, WORKSPACE = 'eval', 'ops'


def load_suite(path) -> dict:
    suite = json.loads(Path(path).read_text(encoding='utf-8'))
    rules, people, sources = suite['rules'], suite['people'], suite['sources']
    for rule in rules.values():
        for v in rule['versions']:
            if v['source'] not in sources or v['revision'] not in sources[v['source']]['revisions']:
                raise ValueError(f"Unknown source revision in {rule['topic']}")
    published = [item for item in suite['publish_order'] if item != 'MARKER']
    if sorted(map(tuple, published)) != sorted((k, i) for k, r in rules.items() for i in range(len(r['versions']))):
        raise ValueError('publish_order must publish every version exactly once')
    ids = [c['id'] for c in suite['cases']]
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate case id')
    for case in suite['cases']:
        if case['persona'] not in people:
            raise ValueError(f"Unknown persona in {case['id']}")
        expect = case['expect']
        if 'rule' in expect and (expect['rule'] not in rules or expect['version'] >= len(rules[expect['rule']]['versions'])):
            raise ValueError(f"Unknown expected rule in {case['id']}")
        if sum(k in expect for k in ('rule', 'abstain', 'any')) != 1:
            raise ValueError(f"Case {case['id']} must expect exactly one of rule, abstain, any")
    return suite


def noon(day: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), time(12), UTC)


class Corpus:
    """A migrated schema holding the suite's people, sources, rules and embeddings."""

    def __init__(self, connection, suite, *, embedding):
        from psycopg import sql
        self.db, self.suite, self.embedding = connection, suite, embedding
        self.schema = 'ruleledger_eval_' + uuid4().hex
        connection.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        connection.execute(sql.SQL('SET search_path TO {}, public').format(sql.Identifier(self.schema)))
        for migration in sorted((ROOT / 'backend/migrations').glob('*.sql')):
            connection.execute(migration.read_text())
        self.marker = None
        self._build()

    def drop(self):
        from psycopg import sql
        self.db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def identity(self, person):
        from ruleledger.persistence.authorization import IdentityReference
        return IdentityReference(ISSUER, person)

    def _build(self):
        from ruleledger.persistence.catalog import register_catalog_claim
        db, suite = self.db, self.suite
        db.execute('INSERT INTO organizations VALUES (%s,%s)', (ORG, 'Halden Instruments (synthetic)'))
        db.execute('INSERT INTO workspaces VALUES (%s,%s,%s)', (ORG, WORKSPACE, 'Operations'))
        for person, spec in suite['people'].items():
            db.execute('INSERT INTO principals VALUES (%s,%s,true)', (ORG, person))
            db.execute('INSERT INTO workspace_memberships VALUES (%s,%s,%s,%s,true)', (ORG, WORKSPACE, person, spec['role']))
            db.execute('INSERT INTO identity_bindings VALUES (%s,%s,%s,%s,true)', (ORG, ISSUER, person, person))
        for source, spec in suite['sources'].items():
            db.execute('INSERT INTO source_resources VALUES (%s,%s,%s)', (ORG, source, f'synthetic:{source}'))
            db.execute('INSERT INTO workspace_sources VALUES (%s,%s,%s)', (ORG, WORKSPACE, source))
            for revision in spec['revisions']:
                db.execute('INSERT INTO source_revisions VALUES (%s,%s,%s,repeat(%s,64),now())', (ORG, source, revision, 'e'))
                for person in spec['readers']:
                    db.execute("INSERT INTO revision_access_grants VALUES (%s,%s,%s,%s,now()+interval '30 days',NULL)",
                               (ORG, source, revision, person))
        self.claims = {key: register_catalog_claim(db, organization_id=ORG, workspace_id=WORKSPACE, owner_id='owner',
                                                   topic=rule['topic'], label=rule['label'], applicability=rule.get('applicability', {}))
                       for key, rule in suite['rules'].items()}
        latest = {}
        for item in suite['publish_order']:
            if item == 'MARKER':
                clock.sleep(0.01)
                self.marker = db.execute('SELECT clock_timestamp()').fetchone()[0]
                clock.sleep(0.01)
                continue
            key, index = item
            latest[key] = self._publish(key, index, latest.get(key))
        self._index()

    def _publish(self, key, index, replaces):
        from ruleledger.persistence.human_review import assign_candidate, decide_candidate, preview_candidate
        version = self.suite['rules'][key]['versions'][index]
        cid, scope = str(uuid4()), dict(organization_id=ORG, workspace_id=WORKSPACE)
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at,replaces_version_id)
            VALUES (%s,%s,%s,%s,%s,%s,'owner',now(),%s)""", (ORG, WORKSPACE, cid, self.claims[key], version['statement'], version['valid_from'], replaces))
        self.db.execute('INSERT INTO candidate_evidence VALUES (%s,%s,%s,%s,%s,%s)', (ORG, WORKSPACE, cid, version['source'], version['revision'], 'line:1'))
        assign_candidate(self.db, **scope, identity=self.identity('owner'), candidate_id=cid, reviewer_id='rita', rationale='Evaluation corpus')
        preview = preview_candidate(self.db, **scope, identity=self.identity('rita'), candidate_id=cid)
        decide_candidate(self.db, **scope, identity=self.identity('rita'), candidate_id=cid, decision_digest=preview['decision_digest'],
                         approve=True, rationale='Evaluation corpus')
        return self.db.execute('SELECT v.id FROM publications p JOIN claim_versions v ON v.publication_id=p.id WHERE p.candidate_id=%s',
                               (cid,)).fetchone()[0]

    def _index(self):
        """Embed every version as it is seen at each point in valid time, now and at the marker."""
        from ruleledger.persistence.hybrid import index_claim
        now = datetime.now(UTC)
        for key, rule in self.suite['rules'].items():
            for version in rule['versions']:
                for known_at in filter(None, (now, self.marker)):
                    index_claim(self.db, model=self.embedding, organization_id=ORG, workspace_id=WORKSPACE, identity=self.identity('owner'),
                                claim_id=self.claims[key], valid_at=noon(version['valid_from']) + timedelta(days=1), known_at=known_at,
                                context=rule.get('applicability', {}))

    def other_version_id(self, *, before_marker):
        """A real version ID that a question at this knowledge time can never retrieve."""
        if before_marker:  # published after the marker: not known yet
            row = self.db.execute('SELECT id FROM claim_versions WHERE recorded_at > %s ORDER BY id LIMIT 1', (self.marker,)).fetchone()
        else:  # replaced by a later correction of the record
            row = self.db.execute('SELECT id FROM claim_versions WHERE retracted_at IS NOT NULL ORDER BY id LIMIT 1').fetchone()
        return row[0]
