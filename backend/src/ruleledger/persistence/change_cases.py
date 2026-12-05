"""Change cases: attach each new proposal to an open case for the same change, or open a new one.

Runs inside the extraction transaction, after the proposal row exists. Matching rules live in
`domain.cases`; this module only reads open cases in the same workspace and records the result. Scopes are
compared by canonical name, so "NW" and "Northwind Retail Pvt Ltd" are the same client when an owner has
recorded the alias.
"""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from ruleledger.domain.cases import WINDOW, Mention, matches, relation
from ruleledger.domain.entities import normalize_name
from ruleledger.persistence.entities import UnknownClient, resolve_client
from ruleledger.persistence.publication import _jsonb


def _canonical(cur, scope, hint: dict | None) -> tuple[tuple[str, str], ...]:
    canonical = {}
    for key, value in (hint or {}).items():
        try:
            name = resolve_client(cur, scope, value) if key == 'client' else value
        except UnknownClient:
            name = value
        try:
            canonical[key] = normalize_name(name)
        except ValueError:
            canonical[key] = str(name).strip().lower()
    return tuple(sorted(canonical.items()))


def attach(cur, scope, proposal_id: str, *, subject: str | None, scope_hint: dict | None, value: dict | None,
           sent_at: datetime) -> str | None:
    """Record the proposal's case and relation; returns the case id, or None when it states no subject."""
    if not subject or not subject.strip():
        return None
    mention = Mention(subject.strip()[:120], _canonical(cur, scope, scope_hint), value, sent_at)
    cur.execute("""SELECT id,subject,scope,value,first_mention_at,last_mention_at FROM change_cases
        WHERE organization_id=%s AND workspace_id=%s AND status='open' AND scope=%s::jsonb
          AND last_mention_at BETWEEN %s AND %s
        ORDER BY last_mention_at DESC, id LIMIT 50 FOR UPDATE""",
        (*scope, _jsonb(dict(mention.scope)), sent_at - WINDOW, sent_at + WINDOW))
    for case_id, case_subject, case_scope, case_value, first, last in cur.fetchall():
        case = Mention(case_subject, tuple(sorted(case_scope.items())), case_value, last)
        if matches(case, mention):
            cur.execute("""UPDATE change_cases SET first_mention_at=LEAST(first_mention_at,%s),last_mention_at=GREATEST(last_mention_at,%s),
                value=COALESCE(value,%s) WHERE organization_id=%s AND workspace_id=%s AND id=%s""",
                (sent_at, sent_at, _jsonb(value), *scope, case_id))
            _link(cur, scope, proposal_id, case_id, relation(case_value, value))
            return case_id
    case_id = str(uuid4())
    cur.execute("""INSERT INTO change_cases (organization_id,workspace_id,id,subject,scope,value,first_mention_at,last_mention_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (*scope, case_id, mention.subject, _jsonb(dict(mention.scope)), _jsonb(value), sent_at, sent_at))
    _link(cur, scope, proposal_id, case_id, 'first')
    return case_id


def _link(cur, scope, proposal_id, case_id, how):
    cur.execute('UPDATE extraction_proposals SET case_id=%s,case_relation=%s WHERE organization_id=%s AND workspace_id=%s AND id=%s',
                (case_id, how, *scope, proposal_id))


def close_on_staging(cur, scope, case_id: str | None, candidate_id: str, owner_id: str) -> int:
    """Staging any mention stages the whole case: the other mentions the owner may read become evidence.

    Contradicting mentions are not added as evidence (the owner saw them before choosing the statement);
    they stay linked to the case for the audit trail. Returns how many extra pieces of evidence were added.
    """
    from ruleledger.persistence.authorization import evidence_accessible
    if case_id is None:
        return 0
    cur.execute("""SELECT status FROM change_cases WHERE organization_id=%s AND workspace_id=%s AND id=%s FOR UPDATE""", (*scope, case_id))
    row = cur.fetchone()
    if row is None or row[0] != 'open':
        return 0
    cur.execute("""SELECT DISTINCT p.source_id,p.revision_id,p.locator FROM extraction_proposals p
        WHERE p.organization_id=%s AND p.workspace_id=%s AND p.case_id=%s AND p.candidate_id IS NULL
          AND p.case_relation<>'contradicts'""", (*scope, case_id))
    added = 0
    for source_id, revision_id, locator in cur.fetchall():
        if not evidence_accessible(cur, scope[0], owner_id, [(source_id, revision_id, locator)]):
            continue
        cur.execute("""INSERT INTO candidate_evidence VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (*scope, candidate_id, source_id, revision_id, locator))
        added += cur.rowcount
    cur.execute("""UPDATE change_cases SET status='staged',candidate_id=%s,staged_at=clock_timestamp()
        WHERE organization_id=%s AND workspace_id=%s AND id=%s""", (candidate_id, *scope, case_id))
    return added
