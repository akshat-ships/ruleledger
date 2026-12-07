"""The answer card: what a processor sees for one question.

Ported from the legacy MVP's card (`app/answer/card.py`) onto Ruleledger's verified answers
and capability calculations. Pure assembly; every input is already authorized and verified.

- `rule_text`: verified sentences with [n] markers pointing at `citations`.
- `citations`: one per cited rule version, with its statement, § label, document title,
  locator, scope and validity. Only versions in force at `as_of` are cited.
- `older_sources`: earlier versions of the cited rules, each labelled with when it stopped
  applying and what replaced it. An outdated rule never appears as current (hard rule 5).
- `calculation`: decision, working and exception code when a calculator answered.
- `route`: the role to ask when nothing approved covers the question.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ruleledger.domain.dates import day_label


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _citation(n: int, version_id: str, statement: str, details: dict) -> dict:
    evidence = details.get('evidence') or [{}]
    first = evidence[0]
    return {'n': n, 'version_id': version_id, 'statement': statement, 'citation': first.get('citation'),
            'title': first.get('title'), 'locator': first.get('locator'), 'source_id': first.get('source_id'),
            'sources': len({e.get('source_id') for e in evidence}), 'scope': details.get('scope') or {},
            'valid_from': _iso(details.get('valid_from')), 'valid_to': _iso(details.get('valid_to'))}


def _older(enrichment: dict, cited: list[str]) -> list[dict]:
    out, seen = [], set()
    for version_id in cited:
        for old in enrichment.get(version_id, {}).get('older', []):
            if old['version_id'] in seen:
                continue
            seen.add(old['version_id'])
            first = (old.get('evidence') or [{}])[0]
            out.append({'version_id': old['version_id'], 'statement': old['statement'], 'citation': first.get('citation'),
                        'title': first.get('title'), 'valid_from': _iso(old.get('valid_from')),
                        'valid_to': _iso(old.get('valid_to')), 'superseded_by': version_id,
                        'label': f"No longer applies from {day_label(old.get('valid_to'))}; replaced by [{cited.index(version_id) + 1}]"
                        if old.get('valid_to') else 'Replaced'})
    return out


def answered_card(*, question: str, as_of, known_at, composition: dict, enrichment: dict) -> dict[str, Any]:
    """Card for a model-verified answer over published rules."""
    order: list[str] = []
    for sentence in composition['sentences']:
        for c in sentence['citations']:
            if c['version_id'] not in order:
                order.append(c['version_id'])
    statements = {c['version_id']: c['statement'] for s in composition['sentences'] for c in s['citations']}
    rule_text = ' '.join(
        sentence['text'].rstrip() + ' ' + ''.join(f"[{order.index(c['version_id']) + 1}]" for c in sentence['citations'])
        for sentence in composition['sentences'])
    return {'kind': 'answer', 'question': question, 'as_of': _iso(as_of), 'known_at': _iso(known_at),
            'rule_text': rule_text.strip(),
            'citations': [_citation(i + 1, v, statements[v], enrichment.get(v, {})) for i, v in enumerate(order)],
            'older_sources': _older(enrichment, order), 'calculation': None, 'route': None}


def calculation_card(*, question: str, as_of, known_at, calculation: dict, enrichment: dict) -> dict[str, Any]:
    """Card for a capability calculation; its cited rules are the parameters it read."""
    order = [c['version_id'] for c in calculation['citations']]
    statements = {c['version_id']: c['statement'] for c in calculation['citations']}
    details = {c['version_id']: {**enrichment.get(c['version_id'], {}), 'evidence': c['evidence'], 'scope': c['scope']}
               for c in calculation['citations']}
    markers = ''.join(f'[{i + 1}]' for i in range(len(order)))
    return {'kind': 'calculation', 'question': question, 'as_of': _iso(as_of), 'known_at': _iso(known_at),
            'rule_text': f"{calculation['decision']} {markers}".strip(),
            'citations': [_citation(i + 1, v, statements[v], details[v]) for i, v in enumerate(order)],
            'older_sources': _older(enrichment, order),
            'calculation': {k: calculation[k] for k in ('family', 'decision', 'passed', 'exception_code', 'next_owner',
                                                       'working', 'result', 'notes', 'calculation_id')},
            'route': {'role': calculation['next_owner'], 'reason': 'next owner for this exception'}
            if calculation.get('exception_code') and calculation.get('next_owner') else None}


def not_covered_card(*, question: str, as_of, route: dict | None, detail: str | None = None) -> dict[str, Any]:
    """No approved rule answers this. Never answer from general knowledge; name who to ask."""
    return {'kind': 'not_covered', 'question': question, 'as_of': _iso(as_of),
            'message': 'No approved rule in this workspace answers this question.',
            'detail': detail, 'route': route}
