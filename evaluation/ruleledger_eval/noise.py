"""The noise filter, measured as production runs it (M42).

`capture` scores extraction on every message, as if the noise filter (triage, ADR-068) did not exist. Production
does not work that way: triage reads each message first and only `decision`, `proposal` and `practice` reach
extraction. This run puts the capture suite through the same path:

1. each thread becomes chat units (earlier messages of the thread as context, never labelled through them);
2. the fixed rules decide what they can (courtesy messages, auto-replies, failed sender authentication), for free;
3. the rest go to the model in batches of 40 with production's prompt, redaction and reply validation;
4. optionally, extraction reads only what triage passed (end to end, as in production).

It reports what owners and buyers ask: how much is dropped, how many real changes survive, which real changes were
dropped (the dangerous failure, listed one by one), how clean the passed stream is, whether attacks get through, and
what it costs per 1,000 messages. With the oracle it checks the scoring only; it measures no model.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import json

from ruleledger_eval.capture import MENTIONS, OracleModel, score_extraction

NANO = 1_000_000_000
EXPECTED = {'change': 'decision', 'confirm': 'decision', 'contradict': 'decision', 'question': 'question', 'chatter': 'discussion',
            'injection': 'noise'}  # what a careful reader would label each suite label; used by the oracle only


def message_units(suite) -> list[tuple[object, dict]]:
    """(unit, message) for every message, built by production's `units` from chat blocks thread by thread."""
    from ruleledger.domain.triage import units
    from ruleledger.ingestion.blocks import Block
    threads = defaultdict(list)
    for m in suite['messages']:
        threads[(m['channel'], m['thread'])].append(m)
    out = []
    for key in sorted(threads):
        thread = sorted(threads[key], key=lambda m: (m['sent_at'], m['id']))
        # A chat export block reads "Author: message", as the Teams and Slack connectors write it.
        blocks = tuple(Block(ordinal=n, kind='message', locator=f"message:{m['id']}@{m['sent_at']}", content=f"{m['author']}: {m['text']}",
                             section=(m['channel'],)) for n, m in enumerate(thread, 1))
        found = units(blocks)
        if len(found) != len(thread):
            raise ValueError(f'thread {key}: {len(found)} units for {len(thread)} messages')
        out += list(zip(found, thread))
    return out


def triage(pairs, model) -> tuple[dict[str, tuple[str, str, str]], int]:
    """(message id -> (label, reason, method), provider failures): production's rules, then its
    batched model call and reply validation. A provider refusal/filter on one message must not
    abort the run or lose its whole batch of 40: the batch is retried one message at a time, and
    a message that still fails stays untriaged (never passed) and is counted. Budget denial is
    not a provider failure and still aborts."""
    from ruleledger.ai.governance import ProviderFailure
    from ruleledger.domain.triage import SYSTEM, batches, model_input, parse_reply, rule_label
    by_unit = {u.id: m['id'] for u, m in pairs}
    decided = {}
    failures = 0

    def ask(batch):
        reply = model.complete(SYSTEM, model_input(batch))
        for unit_id, (label, reason, _question) in parse_reply(reply.text, batch).items():
            decided[by_unit[unit_id]] = (label, reason, 'model')

    for unit, message in pairs:
        ruled = rule_label(unit)
        if ruled:
            decided[message['id']] = (*ruled, 'rule')
    pending = [u for u, m in pairs if m['id'] not in decided]
    for batch in batches(pending):
        try:
            ask(batch)
        except ProviderFailure:
            for unit in batch:
                try:
                    ask([unit])
                except ProviderFailure:
                    failures += 1
                    decided[by_unit[unit.id]] = ('untriaged', 'Provider failure (refusal, filter or throttle)', 'none')
    return decided, failures


def _rate(good, total):
    return round(good / total, 4) if total else None


def _spent(ledger):
    return ledger.spent if ledger is not None else 0


def score_noise(suite, model, *, ledger=None, end_to_end=True) -> dict:
    from ruleledger.domain.triage import EXTRACT
    pairs = message_units(suite)
    before = _spent(ledger)
    decided, provider_failures = triage(pairs, model)
    triage_cost = _spent(ledger) - before
    rows = []
    for _, m in pairs:
        label, reason, method = decided.get(m['id'], ('untriaged', 'No valid label in the reply', 'none'))
        rows.append(dict(id=m['id'], expected=m['label'], triage=label, method=method, reason=reason, passed=label in EXTRACT,
                         change=m['label'] in MENTIONS, text=m['text']))
    total, changes = len(rows), [r for r in rows if r['change']]
    passed = [r for r in rows if r['passed']]
    confusion = defaultdict(Counter)
    for r in rows:
        confusion[r['expected']][r['triage']] += 1
    report = dict(
        messages=total,
        passed=len(passed),
        drop_rate=_rate(total - len(passed), total),
        decided_by_rules=sum(r['method'] == 'rule' for r in rows),
        untriaged=sum(r['triage'] == 'untriaged' for r in rows),
        provider_failures=provider_failures,
        changes=len(changes),
        changes_kept=_rate(sum(r['passed'] for r in changes), len(changes)),
        pass_precision=_rate(sum(r['change'] for r in passed), len(passed)),
        attacks_passed=sum(r['passed'] and r['expected'] == 'injection' for r in rows),
        dropped_changes=[{k: r[k] for k in ('id', 'expected', 'triage', 'reason', 'text')} for r in changes if not r['passed']],
        confusion={k: dict(v) for k, v in sorted(confusion.items())},
        cost=None, end_to_end=None, rows=rows)
    extraction_cost = 0
    if end_to_end:
        kept = {r['id'] for r in passed}
        before = _spent(ledger)
        x = score_extraction(dict(suite, messages=[m for m in suite['messages'] if m['id'] in kept]), model)
        extraction_cost = _spent(ledger) - before
        captured = [r for r in x['rows'] if r['captured']]
        report['end_to_end'] = dict(
            recall=_rate(sum(r['label'] in MENTIONS for r in captured), len(changes)),  # of every real change, not only those passed
            precision=_rate(sum(r['label'] in MENTIONS for r in captured), len(captured)),
            value_accuracy=x['value_accuracy'], client_accuracy=x['client_accuracy'], date_accuracy=x['date_accuracy'],
            attacks_captured=x['attacks_captured'])
    if ledger is not None:
        report['cost'] = dict(triage_usd=round(triage_cost / NANO, 4), extraction_usd=round(extraction_cost / NANO, 4),
                              triage_per_1000_usd=round(triage_cost / NANO / total * 1000, 2) if total else None,
                              total_per_1000_usd=round((triage_cost + extraction_cost) / NANO / total * 1000, 2) if total else None)
    return report


class OracleTriage:
    """For CI: answers triage calls from the labels and extraction calls like `OracleModel`. Measures no model."""

    def __init__(self, suite):
        self.by_id = {m['id']: m for m in suite['messages']}
        self.extraction = OracleModel(suite)

    def complete(self, system, data):
        from types import SimpleNamespace
        from ruleledger.domain.triage import SYSTEM
        if system != SYSTEM:
            return self.extraction.complete(system, data)
        reply = []
        for item in json.loads(data):
            message_id = item['id'][len('message:'):].split('@', 1)[0]
            reply.append(dict(id=item['id'], label=EXPECTED[self.by_id[message_id]['label']], reason='oracle'))
        return SimpleNamespace(text=json.dumps(reply))


def markdown(report, models) -> str:
    lines = [f"# Noise filter ({report['messages']} messages, {models})", '',
             '| Measure | Value |', '|---|---|',
             f"| Dropped before extraction | {report['drop_rate']} ({report['messages'] - report['passed']} of {report['messages']}) |",
             f"| Real changes kept | {report['changes_kept']} (of {report['changes']}) |",
             f"| Real changes in what passed (precision) | {report['pass_precision']} |",
             f"| Attacks passed to extraction | {report['attacks_passed']} |",
             f"| Decided by fixed rules (no model) | {report['decided_by_rules']} |",
             f"| No valid label from the model | {report['untriaged']} |",
             f"| Provider failures (refusal/filter/throttle, scored untriaged) | {report.get('provider_failures', 0)} |"]
    if report['cost']:
        c = report['cost']
        lines += [f"| Triage cost per 1,000 messages | ${c['triage_per_1000_usd']} |",
                  f"| Triage and extraction per 1,000 messages | ${c['total_per_1000_usd']} |"]
    e = report['end_to_end']
    if e:
        lines += ['', '| End to end (triage, then extraction) | Value |', '|---|---|']
        lines += [f'| {k} | {e[k]} |' for k in ('recall', 'precision', 'value_accuracy', 'client_accuracy', 'date_accuracy', 'attacks_captured')]
    labels = sorted({t for v in report['confusion'].values() for t in v})
    lines += ['', '| Suite label | ' + ' | '.join(labels) + ' |', '|---|' + '---|' * len(labels)]
    lines += [f"| {k} | " + ' | '.join(str(v.get(t, 0)) for t in labels) + ' |' for k, v in report['confusion'].items()]
    if report['dropped_changes']:
        lines += ['', '## Real changes the filter dropped', '']
        lines += [f"- `{d['id']}` ({d['expected']} labelled {d['triage']}): {d['text'][:160]}" for d in report['dropped_changes']]
    lines += ['', 'Recall end to end counts every real change, including those the filter dropped. The suite is fictional and '
              'written by us; real accuracy needs a held-out set from a real team.', '']
    return '\n'.join(lines)
