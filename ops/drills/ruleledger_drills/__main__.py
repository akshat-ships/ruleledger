"""python -m ruleledger_drills load|crash|backup --admin-url postgresql://…/postgres

Run from the repository root with ops/drills, evaluation and backend/src on PYTHONPATH. The admin URL must be a
scratch PostgreSQL 16 cluster with pgvector: the drill creates and drops databases named ruleledger_drill*, and
creates the rl_staging_* roles.
"""

import argparse
import json
from pathlib import Path
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(prog='ruleledger_drills')
    parser.add_argument('drill', choices=('load', 'crash', 'backup'))
    parser.add_argument('--admin-url', required=True)
    parser.add_argument('--out', default='drill-reports')
    parser.add_argument('--model-delay', type=float, default=None, help='Seconds per model call (provider latency stand-in)')
    parser.add_argument('--users', type=int, default=20)
    parser.add_argument('--seconds', type=int, default=60)
    parser.add_argument('--documents', type=int, default=40)
    parser.add_argument('--answer-workers', type=int, default=2)
    args = parser.parse_args(argv)
    from ruleledger_drills import drills
    from ruleledger_drills.stack import Stack
    delay = args.model_delay if args.model_delay is not None else {'load': 0.2, 'crash': 1.0, 'backup': 0.1}[args.drill]
    stack = Stack(args.admin_url, model_delay=delay, employees=max(args.users, 8)).bootstrap()
    try:
        if args.drill == 'load':
            report = drills.load(stack, users=args.users, seconds=args.seconds, documents=args.documents, answer_workers=args.answer_workers)
        elif args.drill == 'crash':
            report = drills.crash(stack)
        else:
            report = drills.backup(stack)
    finally:
        stack.shutdown()
    drills.write_report(report, Path(args.out))
    print(json.dumps(report, indent=2, default=str))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
