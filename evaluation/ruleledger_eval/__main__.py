"""python -m ruleledger_eval run|capture|noise|provenance  (run from the repository with evaluation/ and backend/src on the path)."""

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
    for name in ('answer_accuracy', 'coverage', 'wrong_answers', 'abstain_accuracy', 'answered_uncovered', 'abstention_precision',
                 'false_abstentions', 'leaks', 'outdated_as_current',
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
    if report.get('cost'):
        cost = report['cost']
        lines += ['', f"**Model spend:** ${cost['spent_usd']} of a ${cost['cap_usd']} cap", '', '| Stage | Calls | Input tokens | Output tokens | Uncertain |',
                  '|---|---|---|---|---|'] + [f"| {k} | {v['calls']} | {v['input_tokens']} | {v['output_tokens']} | {v['uncertain']} |"
                                             for k, v in cost['by_stage'].items()]
    lines += ['', ('Live models: these numbers measure the models as deployed.' if report.get('cost') else
                   'Scripted models measure the system around the models (retrieval, access, time, guards), not model quality.')
              + ' Timings are from the machine that ran it.', '']
    return '\n'.join(lines)


def run(args):
    import psycopg
    from ruleledger_eval.corpus import load_suite
    from ruleledger_eval.run import run_suite
    suite = load_suite(args.suite)
    models = ledger = None
    if args.bedrock_policy and args.foundry_policy:
        raise SystemExit('--bedrock-policy and --foundry-policy are exclusive')
    if args.bedrock_policy:
        from ruleledger_eval.live import live
        models, _, ledger, label = live(args.bedrock_policy, max_usd=args.max_usd)
    if args.foundry_policy:
        from ruleledger_eval.live import live_foundry
        models, _, ledger, label = live_foundry(args.foundry_policy, max_usd=args.max_usd)
    with psycopg.connect(args.database_url, autocommit=True) as connection:
        report = run_suite(connection, suite, models=models, adversaries=not args.no_adversaries)
    if ledger is not None:
        report['models'], report['cost'] = label, ledger.summary()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{report['suite']}-{'live' if (args.bedrock_policy or args.foundry_policy) else report['models']}"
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
    ledger = None
    if args.bedrock_policy and args.foundry_policy:
        raise SystemExit('--bedrock-policy and --foundry-policy are exclusive')
    if args.bedrock_policy:
        if model is not None:
            raise SystemExit('--bedrock-policy and --bedrock-model are exclusive')
        from ruleledger_eval.live import live
        _, model, ledger, label = live(args.bedrock_policy, max_usd=args.max_usd)
    if args.foundry_policy:
        if model is not None:
            raise SystemExit('--foundry-policy and --bedrock-model are exclusive')
        from ruleledger_eval.live import live_foundry
        _, model, ledger, label = live_foundry(args.foundry_policy, max_usd=args.max_usd)
    if args.oracle:
        if model is not None:
            raise SystemExit('--oracle and --bedrock-model are exclusive')
        from ruleledger_eval.capture import OracleModel
        model, label = OracleModel(suite), 'oracle (labels; measures no model)'
    try:
        report = run_capture(suite, model=model, models_label=label, context=args.context)
    except ValueError as exc:
        raise SystemExit(f'{exc} (--bedrock-policy, --bedrock-model, or --oracle to check the file)') from None
    if ledger is not None:
        report['cost'] = ledger.summary()
    if args.ledger:
        from ruleledger.ingestion.extraction import PROMPT_VERSION
        from ruleledger_eval.sealing import record_run
        x = report['extraction'] or {}
        report['seal'] = record_run(Path(args.suite), Path(args.ledger).expanduser(), models=label, prompt_version=PROMPT_VERSION,
                                    metrics={k: x.get(k) for k in ('recall', 'precision', 'value_accuracy', 'client_accuracy', 'date_accuracy')})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = capture_markdown(report)
    if report.get('cost'):
        text += f"\n**Model spend:** ${report['cost']['spent_usd']} of a ${report['cost']['cap_usd']} cap\n"
    stem = 'capture-live' if (args.bedrock_policy or args.foundry_policy) else 'capture'
    (out / f'{stem}.json').write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + '\n')
    (out / f'{stem}.md').write_text(text)
    print(text)
    return 0 if report['passed'] else 1


def noise(args):
    """The noise filter as production runs it (triage, then extraction on what passes). Live only with
    --bedrock-policy (real calls, your AWS credentials, capped by --max-usd); --oracle checks the scoring. Never in CI
    with a live model (AGENTS.md)."""
    from ruleledger_eval.capture import load_capture
    from ruleledger_eval.noise import OracleTriage, markdown as noise_markdown, score_noise
    suite = load_capture(args.suite)
    if bool(args.bedrock_policy or args.foundry_policy) == bool(args.oracle):
        raise SystemExit('Choose --bedrock-policy/--foundry-policy (live) or --oracle (checks the scoring only)')
    if args.bedrock_policy and args.foundry_policy:
        raise SystemExit('--bedrock-policy and --foundry-policy are exclusive')
    ledger = None
    if args.bedrock_policy:
        from ruleledger_eval.live import live
        _, model, ledger, label = live(args.bedrock_policy, max_usd=args.max_usd)
    elif args.foundry_policy:
        from ruleledger_eval.live import live_foundry
        _, model, ledger, label = live_foundry(args.foundry_policy, max_usd=args.max_usd)
    else:
        model, label = OracleTriage(suite), 'oracle (labels; measures no model)'
    report = score_noise(suite, model, ledger=ledger, end_to_end=not args.triage_only)
    report['models'] = label
    if ledger is not None:
        report['spend'] = ledger.summary()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    text = noise_markdown(report, label)
    if report.get('spend'):
        text += f"\n**Model spend:** ${report['spend']['spent_usd']} of a ${report['spend']['cap_usd']} cap\n"
    stem = 'noise-live' if (args.bedrock_policy or args.foundry_policy) else 'noise'
    (out / f'{stem}.json').write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + '\n')
    (out / f'{stem}.md').write_text(text)
    print(text)
    return 0


def seal(args):
    """Seal a private held-out set (ADR-106); the file and ledger stay outside this repository."""
    from ruleledger_eval.sealing import SealError, seal as seal_set
    try:
        print(json.dumps(seal_set(Path(args.path), Path(args.ledger).expanduser(), note=args.note), indent=2))
    except SealError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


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
    r.add_argument('--bedrock-policy', help='Run with live Bedrock models from this worker policy file (real calls, your AWS credentials)')
    r.add_argument('--foundry-policy', help='Run with live Microsoft Foundry deployments (US Data Zone) from this policy file (real calls; asks for the API key)')
    r.add_argument('--max-usd', type=float, default=5.0, help='Stop calling models past this spend (default 5)')
    c = commands.add_parser('capture', help='Capture accuracy on labelled conversations (dates, grouping, injection warnings; extraction with a live model)')
    c.add_argument('--suite', default=str(Path(__file__).resolve().parents[1] / 'suites/capture.json'))
    c.add_argument('--out', default='evaluation-report')
    c.add_argument('--bedrock-model', help='Also run extraction on this Bedrock model (real calls, your AWS credentials)')
    c.add_argument('--region', default='ap-south-1')
    c.add_argument('--bedrock-policy', help="Extraction on the policy's extract route, governed and capped (real calls, your AWS credentials)")
    c.add_argument('--foundry-policy', help='Run with live Microsoft Foundry deployments (US Data Zone) from this policy file (real calls; asks for the API key)')
    c.add_argument('--max-usd', type=float, default=5.0)
    c.add_argument('--context', type=int, default=0, help='Prior same-thread messages given as context blocks (extraction only from the target message)')
    c.add_argument('--oracle', action='store_true', help='Run extraction with an oracle built from the labels (checks the file; measures no model)')
    c.add_argument('--ledger', help='Sealing ledger: records this run and labels it first run or repeat (keep it beside the private set)')
    n = commands.add_parser('noise', help='The noise filter as production runs it: drop rate, real changes kept and lost, cost per 1,000 messages')
    n.add_argument('--suite', default=str(Path(__file__).resolve().parents[1] / 'suites/capture.json'))
    n.add_argument('--out', default='evaluation-report')
    n.add_argument('--bedrock-policy', help="Triage and extraction on the policy's extract route, governed and capped (real calls, your AWS credentials)")
    n.add_argument('--foundry-policy', help='Run with live Microsoft Foundry deployments (US Data Zone) from this policy file (real calls; asks for the API key)')
    n.add_argument('--max-usd', type=float, default=5.0)
    n.add_argument('--oracle', action='store_true', help='Answer from the labels (checks the scoring; measures no model)')
    n.add_argument('--triage-only', action='store_true', help='Skip extraction of what passes (cheaper; no end-to-end numbers)')
    s = commands.add_parser('seal', help='Seal a held-out set: record its fingerprint so every later run is labelled first or repeat')
    s.add_argument('path')
    s.add_argument('--ledger', required=True)
    s.add_argument('--note', required=True, help='What the set is (team, period); no customer text')
    p = commands.add_parser('provenance', help='Hash the files of an external benchmark folder (nothing is copied)')
    p.add_argument('path')
    p.add_argument('--out', help='Write the record to this file (outside the repository for private data)')
    args = parser.parse_args(argv)
    return {'run': run, 'capture': capture, 'noise': noise, 'provenance': provenance, 'seal': seal}[args.command](args)


if __name__ == '__main__':
    sys.exit(main())
