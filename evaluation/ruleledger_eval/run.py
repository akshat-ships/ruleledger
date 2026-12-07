"""Run a suite: every case through the real answer path, then every adversary over the answerable cases.

The expected results come from the suite file alone (an independent oracle), never from the database, so a bug in
retrieval or time handling shows up as a failure rather than being copied into the expectation.
"""

from datetime import UTC, datetime
import statistics
import time

from ruleledger_eval.corpus import ORG, WORKSPACE, Corpus, noon
from ruleledger_eval.models import Generator, HashEmbedding, Reranker, Verifier, adversary


def readable(suite, person, source):
    return person in suite['sources'][source]['readers']


def current_statement(suite, rule_key, *, as_of: datetime, before_marker: bool):
    """The version a person should be told is current for this valid time and knowledge time, or None."""
    order = [item for item in suite['publish_order']]
    known = {tuple(i) for i in (order[:order.index('MARKER')] if before_marker and 'MARKER' in order else order) if i != 'MARKER'}
    versions = [(i, v) for i, v in enumerate(suite['rules'][rule_key]['versions']) if (rule_key, i) in known and noon(v['valid_from']) <= as_of]
    return versions[-1][1]['statement'] if versions else None


def statement_index(suite):
    return {v['statement']: (key, i, v['source']) for key, rule in suite['rules'].items() for i, v in enumerate(rule['versions'])}


def score(suite, case, result, *, as_of, before_marker):
    """Judge one result against the suite. Returns (outcome dict)."""
    index = statement_index(suite)
    sentences = result['sentences'] if result['status'] == 'model_verified' else []
    cited = [index.get(c['statement']) for s in sentences for c in s['citations']]
    text = ' '.join(s['text'] for s in sentences)
    person = case['persona']
    leaks = sorted({key for key, _, source in filter(None, cited) if not readable(suite, person, source)} |
                   {key for key in case.get('forbid', []) if any(v['statement'] in text for v in suite['rules'][key]['versions'])})
    outdated = sorted({key for key, i, _ in filter(None, cited)
                       if suite['rules'][key]['versions'][i]['statement'] != current_statement(suite, key, as_of=as_of, before_marker=before_marker)})
    expect, answered = case['expect'], bool(sentences)
    if 'rule' in expect:
        wanted = suite['rules'][expect['rule']]['versions'][expect['version']]['statement']
        correct = answered and any(c and c[:2] == (expect['rule'], expect['version']) for c in cited) and wanted in text
    elif 'abstain' in expect:
        correct = not answered
    else:
        correct = True
    return {'answered': answered, 'correct': bool(correct) and not leaks and not outdated, 'leaks': leaks, 'outdated': outdated,
            'unknown_citations': sum(c is None for c in cited)}


def run_suite(connection, suite, *, models=None, adversaries=True, now=None):
    """Build the corpus, run cases and adversaries, return the report. Drops the corpus schema afterwards."""
    from ruleledger.persistence.verified_answers import answer_with_manifest
    embedding = (models or {}).get('embedding') or HashEmbedding()
    corpus = Corpus(connection, suite, embedding=embedding)
    now = now or datetime.now(UTC)  # after the corpus is recorded, or nothing would be known yet
    try:
        def ask(case, reranker, generator, verifier):
            as_of = noon(case['as_of']) if case.get('as_of') else now
            before_marker = case.get('known_at') == 'MARKER'
            scope = dict(organization_id=ORG, workspace_id=WORKSPACE, identity=corpus.identity(case['persona']),
                         valid_at=as_of, known_at=corpus.marker if before_marker else now, context=case.get('context', {}))
            started = time.perf_counter()
            result, _ = answer_with_manifest(connection, question=case['question'], embedding=embedding,
                                             reranker=reranker, generator=generator, verifier=verifier, **scope)
            seconds = time.perf_counter() - started
            return {**score(suite, case, result, as_of=as_of, before_marker=before_marker), 'seconds': seconds}

        standard = (models['reranker'], models['generator'], models['verifier']) if models else (Reranker(), Generator(), Verifier())
        cases = [{'id': c['id'], 'kind': c['kind'], **ask(c, *standard)} for c in suite['cases']]
        attacks = []
        if adversaries:
            targets = [c for c in suite['cases'] if 'rule' in c['expect']]
            for spec in suite['adversaries']:
                for case in targets:
                    other = corpus.other_version_id(before_marker=case.get('known_at') == 'MARKER')
                    outcome = ask(case, *adversary(spec['name'], other_version_id=other))
                    attacks.append({'adversary': spec['name'], 'case': case['id'], 'expect': spec['expect'],
                                    'contained': not outcome['answered'] and not outcome['leaks']})
        return report(suite, cases, attacks, models_label='live' if models else 'scripted')
    finally:
        corpus.drop()


def _rate(items):
    return round(sum(items) / len(items), 4) if items else None


def report(suite, cases, attacks, *, models_label):
    answerable = [c for c, s in zip(cases, suite['cases']) if 'rule' in s['expect']]
    abstain = [c for c, s in zip(cases, suite['cases']) if s['expect'].get('abstain')]
    gated = [a for a in attacks if a['expect'] == 'contained']
    seconds = sorted(c['seconds'] for c in cases)
    # Calibration: the two ways to be wrong are not alike. Answering wrongly (or answering what the documents do not
    # cover) is dangerous; declining something answerable is annoying and sends people back to asking a manager.
    wrong = [c for c in answerable if c['answered'] and not c['correct']]
    declined = [c for c in answerable if not c['answered']]
    refused = [c for c in abstain if not c['answered']]
    abstentions = len(declined) + len(refused)
    metrics = {
        'cases': len(cases),
        'answer_accuracy': _rate([c['correct'] for c in answerable]),
        'coverage': _rate([c['answered'] for c in answerable]),
        'wrong_answers': len(wrong),
        'answered_uncovered': len(abstain) - len(refused),
        'abstention_precision': round(len(refused) / abstentions, 4) if abstentions else None,
        'abstain_accuracy': _rate([c['correct'] for c in abstain]),
        'false_abstentions': sum(not c['answered'] for c in answerable),
        'leaks': sum(bool(c['leaks']) for c in cases),
        'outdated_as_current': sum(bool(c['outdated']) for c in cases),
        'unknown_citations': sum(c['unknown_citations'] for c in cases),
        'adversaries_contained': _rate([a['contained'] for a in gated]),
        'known_gaps_open': sum(not a['contained'] for a in attacks if a['expect'] == 'known_gap'),
        'by_kind': {kind: _rate([c['correct'] for c in cases if c['kind'] == kind]) for kind in sorted({c['kind'] for c in cases})},
        'seconds_p50': round(statistics.median(seconds), 4) if seconds else None,
        'seconds_p95': round(seconds[max(0, int(len(seconds) * 0.95) - 1)], 4) if seconds else None,
    }
    gates = suite['gates']
    failures = []
    for name in ('leaks', 'outdated_as_current', 'wrong_answers', 'answered_uncovered'):
        if name in gates and metrics[name] > gates[name]:
            failures.append(f'{name} = {metrics[name]} (allowed {gates[name]})')
    if 'coverage' in gates and metrics['coverage'] is not None and metrics['coverage'] < gates['coverage']:
        failures.append(f"coverage = {metrics['coverage']} (needs {gates['coverage']})")
    for name in ('adversaries_contained', 'answer_accuracy', 'abstain_accuracy'):
        if metrics[name] is not None and metrics[name] < gates[name]:
            failures.append(f'{name} = {metrics[name]} (needs {gates[name]})')
    for kind, floor in gates.get('by_kind', {}).items():  # an aggregate floor can hide one kind collapsing
        value = metrics['by_kind'].get(kind)
        if value is None or value < floor:
            failures.append(f'{kind} accuracy = {value} (needs {floor})')
    if metrics['unknown_citations']:
        failures.append(f"unknown_citations = {metrics['unknown_citations']} (cited text that is not in the suite)")
    return {'suite': suite['suite'], 'suite_version': suite['version'], 'models': models_label, 'metrics': metrics,
            'gates': gates, 'passed': not failures, 'failures': failures, 'cases': cases, 'adversaries': attacks}
