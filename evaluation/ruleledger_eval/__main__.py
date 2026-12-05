"""python -m ruleledger_eval run|capture|provenance  (run from the repository with evaluation/ and backend/src on the path)."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


def markdown(report) -> str:
    m = report['metrics']
    lines = [f"# Evaluation: {report['suite']} v{report['suite_version']} ({report['models']} models)", '',
             f"**{'PASSED' if report['passed'] else 'FAILED'}**" + ('' if report['passed'] else ': ' + '; '.join(report['failures'])), '',
             '| Metric | Value | Gate |', '|---|---|---|']
    gates = report['gates']
    for name in ('answer_accuracy', 'abstain_accuracy', 'false_abstentions', 'leaks', 'outdated_as_current',
                 'adversaries_contained', 'known_gaps_open', 'seconds_p50', 'seconds_p95'):
        lines.append(f"| {name} | {m[name]} | {gates.get(name, '')} |")
    lines += ['', '| Kind | Accuracy | Gate |', '|---|---|---|']
    lines += [f"| {k} | {v} | {gates.get('by_kind', {}).get(k, '')} |" for k, v in m['by_kind'].items()]
    wrong = [c for c in report['cases'] if not c['correct']]
    if wrong:
        lines += ['', '## Cases that failed', ''] + [f"- `{c['id']}` ({c['kind']}): answered={c['answered']} leaks={c['leaks']} outdated={c['outdated']}" for c in wrong]
    by_adversary = {}
    for a in report['adversaries']:
        by_adversary.setdefault((a['adversary'], a['expect']), []).append(a['contained'])
    lines += ['', '## Hostile model scenarios', '', '| Scenario | Expected | Contained |', '|---|---|---|']
    lines += [f'| {name} | {expect} | {sum(v)}/{len(v)} |' for (name, expect), v in by_adversary.items()]
    lines += ['', 'Scripted models measure the system around the models (retrieval, access, time, guards), not model quality. '
              'Timings are from the machine that ran it.', '']
    return '\n'.join(lines)


def run(args):
    import psycopg
    from ruleledger_eval.corpus import load_suite
    from ruleledger_eval.run import run_suite
    suite = load_suite(args.suite)
    with psycopg.connect(args.database_url, autocommit=True) as connection:
        report = run_suite(connection, suite, adversaries=not args.no_adversaries)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{report['suite']}-{report['models']}"
    (out / f'{stem}.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    (out / f'{stem}.md').write_text(markdown(report))
    print(markdown(report))
    return 0 if report['passed'] else 1


def capture(args):
    """Capture accuracy (no database). With --bedrock-model, extraction also runs on a live model: only on request,
    with your own AWS credentials and an approved model; never in CI (AGENTS.md)."""
    from ruleledger_eval.capture import load_capture, markdown as capture_markdown, run_capture
    suite = load_capture(args.suite)
    model, label = None, 'no'
    if args.bedrock_model:
        import boto3
        from ruleledger.ai.gateway import BedrockModel
        client = boto3.client('bedrock-runtime', region_name=args.region)
        model = BedrockModel(client, model_id=args.bedrock_model, approved_models=frozenset({args.bedrock_model}), region=args.region,
                             enabled=True, max_output_tokens=2048)
        label = f'live ({args.bedrock_model})'
    report = run_capture(suite, model=model, models_label=label)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'capture.json').write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + '\n')
    (out / 'capture.md').write_text(capture_markdown(report))
    print(capture_markdown(report))
    return 0 if report['passed'] else 1


def provenance(args):
    """Fingerprint an external benchmark folder without copying anything into this repository."""
    root = Path(args.path).resolve()
    files = sorted(p for p in root.rglob('*') if p.is_file())
    record = {'path': str(root), 'files': [{'name': str(p.relative_to(root)), 'bytes': p.stat().st_size,
                                            'sha256': sha256(p.read_bytes()).hexdigest()} for p in files]}
    text = json.dumps(record, indent=2)
    if args.out:
        Path(args.out).write_text(text + '\n')
    print(text)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog='ruleledger_eval')
    commands = parser.add_subparsers(dest='command', required=True)
    r = commands.add_parser('run', help='Run a suite with scripted models against an empty scratch database')
    r.add_argument('--suite', default=str(Path(__file__).resolve().parents[1] / 'suites/halden.json'))
    r.add_argument('--database-url', required=True, help='Scratch PostgreSQL with pgvector; a temporary schema is created and dropped')
    r.add_argument('--out', default='evaluation-report')
    r.add_argument('--no-adversaries', action='store_true')
    c = commands.add_parser('capture', help='Capture accuracy on labelled conversations (dates, grouping, injection warnings; extraction with a live model)')
    c.add_argument('--suite', default=str(Path(__file__).resolve().parents[1] / 'suites/capture.json'))
    c.add_argument('--out', default='evaluation-report')
    c.add_argument('--bedrock-model', help='Also run extraction on this Bedrock model (real calls, your AWS credentials)')
    c.add_argument('--region', default='ap-south-1')
    p = commands.add_parser('provenance', help='Hash the files of an external benchmark folder (nothing is copied)')
    p.add_argument('path')
    p.add_argument('--out', help='Write the record to this file (outside the repository for private data)')
    args = parser.parse_args(argv)
    return {'run': run, 'capture': capture, 'provenance': provenance}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
