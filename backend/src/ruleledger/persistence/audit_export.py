"""Organization-wide audit export: governance and identity audit logs plus purge and erasure tombstones.

Written as JSON Lines in time order. Each line carries the SHA-256 of the previous line's hash and its own
record, so removing, reordering or editing any line breaks the chain; the manifest records the count and the
final hash. `verify` checks a file against its manifest.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

GENESIS = '0' * 64
_QUERIES = {
    'governance': '''SELECT recorded_at,id,workspace_id,actor_id,action,subject_type,subject_id,details FROM governance_audit
        WHERE organization_id=%s AND recorded_at>=%s AND recorded_at<%s''',
    'identity': '''SELECT recorded_at,id,NULL,actor,action,subject_type,subject_id,details FROM identity_audit
        WHERE organization_id=%s AND recorded_at>=%s AND recorded_at<%s''',
    'source_purge': '''SELECT purged_at,id,NULL,requested_by,'source_purged','source',source_id,
            jsonb_build_object('approved_by',approved_by,'reason',reason,'reference',reference,'revisions',revision_ids,'content_digests',content_digests,'counts',counts)
        FROM source_purges WHERE organization_id=%s AND purged_at>=%s AND purged_at<%s''',
    'person_erasure': '''SELECT erased_at,id,NULL,requested_by,'person_erased','principal',principal_id,
            jsonb_build_object('approved_by',approved_by,'reason',reason,'reference',reference,'counts',counts)
        FROM person_erasures WHERE organization_id=%s AND erased_at>=%s AND erased_at<%s''',
}


def records(connection, *, organization_id, since: datetime, until: datetime):
    if since.tzinfo is None or until.tzinfo is None or until <= since:
        raise ValueError('Give an aware time range')
    rows = []
    for stream, sql in _QUERIES.items():
        for at, id_, workspace, actor, action, subject_type, subject_id, details in connection.execute(sql, (organization_id, since, until)).fetchall():
            rows.append({'stream': stream, 'at': at.isoformat(), 'id': id_, 'workspace_id': workspace, 'actor': actor, 'action': action,
                         'subject_type': subject_type, 'subject_id': subject_id, 'details': details or {}})
    return sorted(rows, key=lambda r: (r['at'], r['stream'], r['id']))


def _line(prev, record):
    body = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    digest = sha256((prev + body).encode()).hexdigest()
    return digest, json.dumps({'prev': prev, 'hash': digest, 'record': record}, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def write(rows, path: Path, *, organization_id, since, until) -> dict:
    prev, count = GENESIS, 0
    with open(path, 'w', encoding='utf-8') as out:
        for row in rows:
            prev, line = _line(prev, row)
            out.write(line + '\n')
            count += 1
    manifest = {'organization_id': organization_id, 'since': since.isoformat(), 'until': until.isoformat(), 'records': count,
                'final_hash': prev, 'file_sha256': sha256(path.read_bytes()).hexdigest(), 'format': 'ruleledger-audit-export/1'}
    Path(str(path) + '.manifest.json').write_text(json.dumps(manifest, indent=2))
    return manifest


def verify(path: Path) -> int:
    manifest = json.loads(Path(str(path) + '.manifest.json').read_text())
    if sha256(path.read_bytes()).hexdigest() != manifest['file_sha256']:
        raise ValueError('File does not match its manifest')
    prev, count = GENESIS, 0
    for raw in path.read_text(encoding='utf-8').splitlines():
        line = json.loads(raw)
        expected, _ = _line(prev, line['record'])
        if line['prev'] != prev or line['hash'] != expected:
            raise ValueError(f'Chain broken at record {count + 1}')
        prev, count = expected, count + 1
    if count != manifest['records'] or prev != manifest['final_hash']:
        raise ValueError('Record count or final hash does not match the manifest')
    return count
