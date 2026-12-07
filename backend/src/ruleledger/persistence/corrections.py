"""Owner corrections as a labelled evaluation set (ADR-106).

Every time an owner fixes what the model extracted, the product learns a labelled example of its own real failure
distribution. This module exports those examples in the capture-suite format so they can be run against a model
(the separate evaluation harness reads this format). The file contains customer text: it is written only outside the repository,
identifiers are redacted the same way as before any model call, and each export is audited.

Examples, from the owner's own decisions in [since, until):

- a proposal the owner staged as a rule: the staged value, client and start date are the truth; what the model
  proposed is kept beside it, and the fields the owner changed are listed;
- an item the model could not check that the owner judged a real change (a missed change) or not a change.
"""

from datetime import datetime
from hashlib import sha256
from pathlib import Path

from ruleledger.ai.redaction import redact_spans
from ruleledger.domain.dates import time_zone
from ruleledger.domain.temporal import utc_instant
from ruleledger.persistence.audit import record as audit

MAX_EXAMPLES = 5000
REPOSITORY = Path(__file__).resolve().parents[4]


class CorrectionsRejected(ValueError):
    pass


def _value(typed):
    if not isinstance(typed, dict) or typed.get('number') is None:
        return None
    return {k: typed[k] for k in ('type', 'number', 'unit') if k in typed}


def _ref(*parts):
    return sha256('/'.join(map(str, parts)).encode()).hexdigest()[:12]


def export_corrections(connection, *, organization_id, workspace_id, actor, since, until):
    since, until = utc_instant(since), utc_instant(until)
    if until <= since:
        raise CorrectionsRejected('Invalid window')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        cur.execute("""SELECT 1 FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
            WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s AND m.role='owner' AND m.active AND p.active""", (*scope, actor))
        if cur.fetchone() is None:
            raise CorrectionsRejected('Only an active owner of the workspace can export its corrections')
        cur.execute('SELECT time_zone FROM workspaces WHERE organization_id=%s AND id=%s', scope)
        zone_name = cur.fetchone()[0]
        zone = time_zone(zone_name)
        # Staged proposals: the owner's staged candidate is the truth.
        cur.execute("""SELECT p.id,b.content,coalesce(p.effective_reference,r.received_at),p.kind,p.typed_value,p.scope_hint->>'client',
                p.effective_date_hint,c.typed_value,cl.applicability->>'client',c.valid_from,coalesce(cat.label,p.parameter),
                EXISTS (SELECT 1 FROM extraction_drops d WHERE (d.organization_id,d.workspace_id,d.proposal_id)=(p.organization_id,p.workspace_id,p.id))
            FROM extraction_proposals p
            JOIN candidates c ON (c.organization_id,c.workspace_id,c.id)=(p.organization_id,p.workspace_id,p.candidate_id)
            JOIN claims cl ON (cl.organization_id,cl.workspace_id,cl.id)=(c.organization_id,c.workspace_id,c.claim_id)
            LEFT JOIN claim_catalog cat ON (cat.organization_id,cat.workspace_id,cat.claim_id)=(c.organization_id,c.workspace_id,c.claim_id)
            JOIN canonical_blocks b ON (b.organization_id,b.source_id,b.revision_id,b.locator)=(p.organization_id,p.source_id,p.revision_id,p.locator)
            JOIN source_revisions r ON (r.organization_id,r.source_id,r.id)=(p.organization_id,p.source_id,p.revision_id)
            WHERE p.organization_id=%s AND p.workspace_id=%s AND c.submitted_at>=%s AND c.submitted_at<%s
            ORDER BY c.submitted_at,p.id LIMIT %s""", (*scope, since, until, MAX_EXAMPLES + 1))
        staged = cur.fetchall()
        # Unchecked items the owner judged, except those already exported above as staged proposals.
        cur.execute("""SELECT d.id,d.decision,b.content,r.received_at FROM extraction_drops d
            JOIN canonical_blocks b ON (b.organization_id,b.source_id,b.revision_id,b.locator)=(d.organization_id,d.source_id,d.revision_id,d.locator)
            JOIN source_revisions r ON (r.organization_id,r.source_id,r.id)=(d.organization_id,d.source_id,d.revision_id)
            WHERE d.organization_id=%s AND d.workspace_id=%s AND d.decided_at>=%s AND d.decided_at<%s
              AND NOT EXISTS (SELECT 1 FROM extraction_proposals p WHERE (p.organization_id,p.workspace_id,p.id)=(d.organization_id,d.workspace_id,d.proposal_id)
                              AND p.candidate_id IS NOT NULL)
            ORDER BY d.decided_at,d.id LIMIT %s""", (*scope, since, until, MAX_EXAMPLES + 1))
        judged = cur.fetchall()
        if len(staged) + len(judged) > MAX_EXAMPLES:
            raise CorrectionsRejected('Too many examples; export a shorter period')
        messages, clients, edits = [], set(), {'value': 0, 'client': 0, 'date': 0}
        for n, (pid, text, sent, kind, model_value, model_client, model_date, value, client, valid_from, subject, from_drop) in enumerate(staged, 1):
            truth = {'value': _value(value), 'client': client, 'date': valid_from.astimezone(zone).date().isoformat()}
            proposed = {'value': _value(model_value), 'client': model_client, 'date': model_date.isoformat() if model_date else None}
            changed = [k for k in ('value', 'client', 'date') if truth[k] != proposed[k] and not (k == 'value' and truth[k] is None)]
            for k in changed:
                edits[k] += 1
            if client:
                clients.add(client)
            messages.append({'id': f'corr-{n:04d}', 'ref': _ref(organization_id, workspace_id, pid), 'thread': f'corr-{n:04d}',
                             'channel': 'correction', 'sent_at': sent.astimezone(zone).isoformat(), 'author': 'unknown',
                             'text': redact_spans(text).text, 'label': 'change', 'case': f'corr-{n:04d}', 'subject': subject or 'unnamed',
                             'client': client, **({'value': truth['value']} if truth['value'] else {}),
                             'effective': {'date': truth['date']}, 'origin': 'missed_then_confirmed' if from_drop else 'staged',
                             'proposed': proposed, 'corrected': changed})
        offset = len(messages)
        for n, (did, decision, text, sent) in enumerate(judged, offset + 1):
            real = decision == 'real_change'
            messages.append({'id': f'corr-{n:04d}', 'ref': _ref(organization_id, workspace_id, did), 'thread': f'corr-{n:04d}',
                             'channel': 'correction', 'sent_at': sent.astimezone(zone).isoformat(), 'author': 'unknown',
                             'text': redact_spans(text).text, 'label': 'change' if real else 'chatter',
                             **({'case': f'corr-{n:04d}', 'subject': 'unnamed', 'client': None} if real else {}),
                             'origin': 'missed_then_confirmed' if real else 'flagged_not_a_change'})
        audit(cur, scope, actor=actor, action='export_corrections', subject_type='workspace', subject_id=workspace_id,
              since=since, until=until, examples=len(messages))
    staged_count = len(staged)
    return {'suite': 'corrections', 'parts': ['extraction'], 'company': 'withheld', 'time_zone': zone_name, 'clients': sorted(clients),
            'window': {'since': since.isoformat(), 'until': until.isoformat()},
            'summary': {'staged': staged_count, 'judged_unchecked': len(judged),
                        'owner_changed': {k: {'count': v, 'share': round(v / staged_count, 3) if staged_count else None} for k, v in edits.items()}},
            'messages': messages}


def write(suite: dict, path: Path) -> dict:
    """Write the export, refusing any place inside this repository (customer text never enters source control)."""
    import json
    target = path.resolve()
    if target == REPOSITORY or REPOSITORY in target.parents:
        raise CorrectionsRejected('Write corrections outside the repository; they contain customer text')
    target.write_text(json.dumps(suite, indent=2, ensure_ascii=False) + '\n')
    return {'file': str(target), 'examples': len(suite['messages']), 'sha256': sha256(target.read_bytes()).hexdigest(),
            'written_at': datetime.now().astimezone().isoformat(), **suite['summary']}
