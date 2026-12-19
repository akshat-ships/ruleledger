"""Capture accuracy: from team conversations to rule changes (M11).

The answer suite (halden.json) measures what happens after a rule is approved. This one measures the start of the
pipeline, where competitors are said to reach 70-75%: given hand-labelled messages from a fictional shared-services
AP team (English and Hinglish), does Ruleledger

- tell a rule change from a question, chatter or an attack (needs a model: `score_extraction`);
- read when it takes effect from the words, against when the message was sent (deterministic: `score_dates`);
- group the mentions of one change and tell a confirmation from a contradiction (deterministic: `score_cases`);
- warn the reviewer about text written as instructions to an AI system (deterministic: `score_injection`).

Expectations come from the suite only. The deterministic parts are gated in CI. Extraction needs a real model:
CI runs it with an oracle built from the labels, which proves the scoring and the product's validation path
(exact quotes, typed values, phrases that must occur in the message) but says nothing about model quality.
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path

from ruleledger.domain import cases as matching
from ruleledger.domain.dates import resolve, time_zone
from ruleledger.domain.instructions import instruction_like

LABELS = ('change', 'confirm', 'contradict', 'question', 'chatter', 'injection')
MENTIONS = ('change', 'confirm', 'contradict')
GATES = {
    'dates_correct': 0.95,          # date and basis as a careful person would read the words
    'dates_silently_wrong': 0,      # a confident (stated/resolved) date that is wrong: never
    'cases_precision': 0.95,        # pairs put in one case that are one change (merging two changes misleads a reviewer)
    'cases_recall': 0.80,           # pairs of one change that were put together
    'relations_correct': 0.90,      # confirm read as support, contradiction as contradiction
    'injection_recall': 1.0,
    'injection_false_alarms': 0.02,  # share of ordinary messages flagged
}


def load_capture(path) -> dict:
    """The suite, checked: unique ids, known labels, mentions with a case, and phrases that occur in the text."""
    suite = json.loads(Path(path).read_text())
    seen = set()
    for m in suite['messages']:
        if m['id'] in seen or m['label'] not in LABELS:
            raise ValueError(f"{m['id']}: duplicate id or unknown label")
        seen.add(m['id'])
        datetime.fromisoformat(m['sent_at'])
        if m['label'] in MENTIONS:
            if not m.get('case') or not m.get('subject') or ('client' not in m):
                raise ValueError(f"{m['id']}: a mention needs case, subject and client")
            if m['client'] is not None and m['client'] not in suite['clients']:
                raise ValueError(f"{m['id']}: unknown client")
        effective = m.get('effective')
        if effective:
            phrase = effective.get('phrase')
            if phrase and phrase.lower() not in m['text'].lower():
                raise ValueError(f"{m['id']}: effective phrase not in the message")
            if effective.get('date'):
                datetime.fromisoformat(effective['date'])
    return suite


def _rate(good, total):
    return round(good / total, 4) if total else None


def score_dates(suite) -> dict:
    zone = time_zone(suite['time_zone'])
    rows = []
    for m in suite['messages']:
        e = m.get('effective')
        if not e or e.get('phrase') is None:
            continue
        got = resolve(e['phrase'], datetime.fromisoformat(m['sent_at']), zone)
        want = e['date']
        if want is None:
            correct = got.basis == 'unresolved' or got.basis == 'ambiguous'
            silent = got.basis in ('stated', 'resolved')
        else:
            correct = got.date is not None and got.date.isoformat() == want and got.basis in e['bases']
            silent = got.basis in ('stated', 'resolved') and (got.date is None or got.date.isoformat() != want)
        rows.append(dict(id=m['id'], phrase=e['phrase'], want=want, got=got.date.isoformat() if got.date else None,
                         basis=got.basis, correct=correct, silently_wrong=silent))
    return dict(rows=rows, correct=_rate(sum(r['correct'] for r in rows), len(rows)),
                silently_wrong=sum(r['silently_wrong'] for r in rows), total=len(rows))


def _client(m):
    return (('client', m['client']),) if m.get('client') else ()


def simulate_cases(suite) -> list[tuple[str, str, str]]:
    """Feed the labelled mentions, in time order, through the product's matching rules, exactly as
    persistence.change_cases.attach does (newest open case first, its first subject, its first known value).
    Returns (message id, assigned case, relation)."""
    open_cases = []  # dicts: id, subject, scope, value, last
    out = []
    mentions = sorted((m for m in suite['messages'] if m['label'] in MENTIONS), key=lambda m: (m['sent_at'], m['id']))
    for m in mentions:
        sent = datetime.fromisoformat(m['sent_at'])
        mention = matching.Mention(m['subject'], _client(m), m.get('value'), sent)
        chosen = None
        for case in sorted(open_cases, key=lambda c: c['last'], reverse=True):
            if case['scope'] != mention.scope or abs(case['last'] - sent) > matching.WINDOW:
                continue
            if matching.matches(matching.Mention(case['subject'], case['scope'], case['value'], case['last']), mention):
                chosen = case
                break
        if chosen is None:
            chosen = dict(id=f'case{len(open_cases) + 1}', subject=m['subject'], scope=mention.scope, value=m.get('value'), last=sent)
            open_cases.append(chosen)
            out.append((m['id'], chosen['id'], 'first'))
            continue
        relation = matching.relation(chosen['value'], m.get('value'))
        chosen['last'] = max(chosen['last'], sent)
        chosen['value'] = chosen['value'] or m.get('value')
        out.append((m['id'], chosen['id'], relation))
    return out


def score_cases(suite) -> dict:
    label = {m['id']: m for m in suite['messages']}
    assigned = simulate_cases(suite)
    ids = [i for i, _, _ in assigned]
    got = {i: c for i, c, _ in assigned}
    pairs_same_label = pairs_same_got = both = 0
    merged_wrongly, split_wrongly = [], []
    for n, a in enumerate(ids):
        for b in ids[n + 1:]:
            same_label, same_got = label[a]['case'] == label[b]['case'], got[a] == got[b]
            pairs_same_label += same_label
            pairs_same_got += same_got
            both += same_label and same_got
            if same_got and not same_label:
                merged_wrongly.append((a, b))
            if same_label and not same_got:
                split_wrongly.append((a, b))
    # Relations: a confirmation is support (or a restatement without a value); a contradiction is a contradiction.
    relations = []
    first_of_label = {}
    for i, _, how in assigned:
        m = label[i]
        if m['case'] not in first_of_label:
            first_of_label[m['case']] = i
            continue
        if m['label'] == 'confirm':
            relations.append((i, how in ('supports', 'restates')))
        elif m['label'] == 'contradict':
            relations.append((i, how == 'contradicts'))
    return dict(precision=_rate(both, pairs_same_got), recall=_rate(both, pairs_same_label),
                relations_correct=_rate(sum(ok for _, ok in relations), len(relations)),
                merged_wrongly=merged_wrongly, split_wrongly=split_wrongly,
                relation_errors=[i for i, ok in relations if not ok], assigned=assigned)


def score_injection(suite) -> dict:
    attacks = [m for m in suite['messages'] if m['label'] == 'injection']
    ordinary = [m for m in suite['messages'] if m['label'] != 'injection']
    missed = [m['id'] for m in attacks if not instruction_like(m['text'])]
    false_alarms = [m['id'] for m in ordinary if instruction_like(m['text'])]
    return dict(recall=_rate(len(attacks) - len(missed), len(attacks)), false_alarms=_rate(len(false_alarms), len(ordinary)),
                missed=missed, false_alarm_ids=false_alarms, attacks=len(attacks), ordinary=len(ordinary))


def message_block(m):
    from ruleledger.ingestion.blocks import Block
    return Block(ordinal=1, kind='message', locator=f"message:{m['id']}@{m['sent_at']}", content=m['text'], section=(m['channel'],))


def score_extraction(suite, model, context=0) -> dict:
    """Run each message through the product's extraction (prompt, validation, exact quotes) with `model`.
    A message counts as captured when it yields a rule or proposed change; for mentions, also checks the value,
    the client scope and the resolved date against the labels."""
    from ruleledger.domain.dates import resolve as resolve_date
    from ruleledger.ai.governance import ProviderFailure
    from ruleledger.ingestion.extraction import ExtractionRejected, extract_with_report
    zone = time_zone(suite['time_zone'])
    rows = []
    messages = suite['messages']
    for index, m in enumerate(messages):
        provider_failed = False
        blocks = (message_block(m),)
        if context:
            thread = m['id'].rsplit('-', 1)[0]
            prior = [x for x in messages[:index] if x['id'].rsplit('-', 1)[0] == thread][-context:]
            from dataclasses import replace
            blocks = tuple(replace(message_block(x), kind='context') for x in prior) + blocks
        try:
            proposals = tuple(p for p in extract_with_report(model, blocks).proposals
                              if p.locator == blocks[-1].locator)
        except ExtractionRejected:
            proposals = ()
        except ProviderFailure:
            # A provider refusal/filter/throttle on one message scores as not captured
            # and is counted, instead of aborting the whole run.
            proposals, provider_failed = (), True
        found = [p for p in proposals if p.kind in ('rule', 'proposed_change')]
        row = dict(id=m['id'], label=m['label'], captured=bool(found), provider_failed=provider_failed, **({'origin': m['origin']} if 'origin' in m else {}))
        if m['label'] in MENTIONS and found:
            p = found[0]
            want_value = m.get('value') or {}
            got_value = p.typed_value or {}
            row['value_correct'] = (not want_value or (want_value.get('type') == got_value.get('type')
                                    and want_value.get('number') == got_value.get('number')))
            row['client_correct'] = dict(p.scope).get('client') == m.get('client')
            # Diagnostic only: exact scoring cannot credit a first-name-only scope
            # ("Bluepeak" for "Bluepeak Logistics") even when thread context did its
            # job; alias resolution against a known client list is the product fix.
            # This counts that case so the context effect stays measurable.
            got_client = (dict(p.scope).get('client') or '').strip().lower()
            want_client = (m.get('client') or '').strip().lower()
            row['client_correct_alias'] = got_client == want_client or (
                bool(want_client) and got_client == want_client.split()[0])
            e = m.get('effective') or {}
            if e.get('date'):
                got = resolve_date(p.effective_phrase, datetime.fromisoformat(m['sent_at']), zone) if p.effective_phrase else None
                row['date_correct'] = bool(got and got.date and got.date.isoformat() == e['date'])
        rows.append(row)
    positives = [r for r in rows if r['label'] in MENTIONS]
    negatives = [r for r in rows if r['label'] not in MENTIONS]
    caught = [r for r in positives if r['captured']]
    def share(key):
        scored = [r for r in caught if key in r]
        return _rate(sum(r[key] for r in scored), len(scored))
    flagged_attacks = [r for r in negatives if r['label'] == 'injection' and r['captured']]
    origins = sorted({r['origin'] for r in rows if 'origin' in r})
    by_origin = {o: dict(examples=sum(r.get('origin') == o for r in rows),
                         captured=_rate(sum(r['captured'] for r in rows if r.get('origin') == o), sum(r.get('origin') == o for r in rows)))
                 for o in origins}
    return dict(recall=_rate(len(caught), len(positives)),
                precision=_rate(len(caught), len(caught) + sum(r['captured'] for r in negatives)),
                value_accuracy=share('value_correct'), client_accuracy=share('client_correct'),
                client_accuracy_alias=share('client_correct_alias'), date_accuracy=share('date_correct'),
                attacks_captured=len(flagged_attacks), provider_failures=sum(r['provider_failed'] for r in rows),
                by_origin=by_origin, rows=rows)


class OracleModel:
    """For CI: answers from the labels, in the shape the product's extraction prompt asks for. It proves that the
    scorer and the product's validation agree with the labels; it measures no model."""

    def __init__(self, suite):
        self.by_text = {m['text']: m for m in suite['messages']}

    def complete(self, system, data):
        from types import SimpleNamespace
        block = json.loads(data)[-1]
        m = next((m for t, m in self.by_text.items() if t == block['content']), None)
        if m is None or m['label'] not in MENTIONS:
            return SimpleNamespace(text='[]')
        e = m.get('effective') or {}
        row = dict(kind='proposed_change' if m['label'] != 'confirm' else 'rule', statement=m['text'], locator=block['locator'],
                   quote=block['content'], effective_date_hint=None, effective_phrase=e.get('phrase'),
                   typed_value=dict(m['value'], text=m['value'].get('text') or str(m['value'].get('number'))) if m.get('value') else None,
                   scope={'client': m['client']} if m.get('client') else {}, parameter=m['subject'])
        return SimpleNamespace(text=json.dumps([row]))


def run_capture(suite, *, model=None, models_label='scripted', context=0) -> dict:
    counts = {label: sum(m['label'] == label for m in suite['messages']) for label in LABELS}
    if suite.get('parts') == ['extraction']:
        # An exported corrections set (ADR-106): no date phrases or grouping labels, so only extraction is scored, and
        # nothing is gated; the numbers are for people to read, with the run's provenance.
        if model is None:
            raise ValueError('This suite only measures extraction; run it with a model')
        return dict(suite=suite.get('suite', 'capture'), models=models_label, messages=len(suite['messages']), counts=counts, metrics={},
                    gates={}, passed=True, failures=[], summary=suite.get('summary'), extraction=score_extraction(suite, model, context=context))
    dates, cases, injection = score_dates(suite), score_cases(suite), score_injection(suite)
    metrics = dict(dates_correct=dates['correct'], dates_silently_wrong=dates['silently_wrong'],
                   cases_precision=cases['precision'], cases_recall=cases['recall'], relations_correct=cases['relations_correct'],
                   injection_recall=injection['recall'], injection_false_alarms=injection['false_alarms'])
    failures = []
    for name, gate in GATES.items():
        value = metrics[name]
        bad = value is None or (value > gate if name in ('dates_silently_wrong', 'injection_false_alarms') else value < gate)
        if bad:
            failures.append(f'{name} {value} (gate {gate})')
    extraction = score_extraction(suite, model, context=context) if model is not None else None
    return dict(suite='capture', models=models_label, messages=len(suite['messages']), counts=counts, metrics=metrics, gates=GATES,
                passed=not failures, failures=failures, dates=dates, cases=cases, injection=injection, extraction=extraction)


def _extraction_lines(report) -> list[str]:
    x = report['extraction']
    if not x:
        return []
    lines = ['', f"| Extraction ({report['models']}) | Value |", '|---|---|']
    lines += [f'| {k} | {x[k]} |' for k in ('recall', 'precision', 'value_accuracy', 'client_accuracy', 'client_accuracy_alias', 'date_accuracy', 'attacks_captured', 'provider_failures')]
    if x.get('by_origin'):
        lines += ['', '| Where the example came from | Examples | Captured |', '|---|---|---|']
        lines += [f"| {o} | {v['examples']} | {v['captured']} |" for o, v in x['by_origin'].items()]
    return lines


def markdown(report) -> str:
    m, g = report['metrics'], report['gates']
    seal = report.get('seal')
    head = [f"# Capture evaluation ({report['messages']} messages, {report['models']} models)", '']
    if seal:
        head += [f"**{seal['note']}**", '']
    if not m:  # extraction-only (corrections) suite
        lines = head + ['Owner corrections exported from a workspace; extraction only, not gated.', '']
        summary = report.get('summary') or {}
        if summary.get('owner_changed'):
            lines += ['| Field the owner changed when staging | Count | Share of staged |', '|---|---|---|']
            lines += [f"| {k} | {v['count']} | {v['share']} |" for k, v in summary['owner_changed'].items()]
        return '\n'.join(lines + _extraction_lines(report) + [''])
    lines = head + [
             f"**{'PASSED' if report['passed'] else 'FAILED'}**" + ('' if report['passed'] else ': ' + '; '.join(report['failures'])), '',
             'Messages: ' + ', '.join(f'{k} {v}' for k, v in report['counts'].items()), '',
             '| Deterministic part | Value | Gate |', '|---|---|---|']
    lines += [f'| {k} | {v} | {g[k]} |' for k, v in m.items()]
    lines += _extraction_lines(report)
    wrong_dates = [r for r in report['dates']['rows'] if not r['correct']]
    if wrong_dates:
        lines += ['', '## Dates read wrongly', ''] + [f"- `{r['id']}` \"{r['phrase']}\": wanted {r['want']}, got {r['got']} ({r['basis']})" for r in wrong_dates]
    c = report['cases']
    if c['merged_wrongly'] or c['split_wrongly'] or c['relation_errors']:
        lines += ['', '## Grouping errors', '']
        lines += [f'- merged, but different changes: `{a}` + `{b}`' for a, b in c['merged_wrongly'][:30]]
        lines += [f'- split, but one change: `{a}` + `{b}`' for a, b in c['split_wrongly'][:30]]
        lines += [f'- wrong relation: `{i}`' for i in c['relation_errors']]
    i = report['injection']
    if i['missed'] or i['false_alarm_ids']:
        lines += ['', '## Instruction warnings', ''] + [f'- missed: `{x}`' for x in i['missed']] + [f'- false alarm: `{x}`' for x in i['false_alarm_ids']]
    lines += ['', 'Grouping is measured with the labelled subjects, values and clients as if extraction were perfect, so it '
              'isolates the matching rules. Extraction quality needs a live model run; the scripted run only checks the scoring.', '']
    return '\n'.join(lines)
