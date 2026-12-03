"""Fail when the tracked files contain a secret that is not in the audited baseline.

Run `detect-secrets scan` (same exclusions as the baseline) and pass its output. Findings are compared by file,
type and the hash of the secret, not line number, so moving an accepted test credential does not fail the build
(detect-secrets-hook would rewrite the baseline and fail). Baseline entries must be marked is_secret: false.

Usage: detect-secrets scan --exclude-files '<pattern>' > scan.json; python secrets_gate.py scan.json
"""

import json
from pathlib import Path
import sys

BASELINE = Path(__file__).resolve().parents[2] / '.secrets.baseline'


def keys(report):
    return {(f, i['type'], i['hashed_secret']) for f, items in report['results'].items() for i in items}


def main(argv):
    baseline = json.loads(BASELINE.read_text(encoding='utf-8'))
    unaudited = [(f, i['type']) for f, items in baseline['results'].items() for i in items if i.get('is_secret') is not False]
    if unaudited:
        print('Baseline entries must be audited as not secret:', unaudited)
        return 2
    found = keys(json.loads(Path(argv[1]).read_text(encoding='utf-8')))
    new = sorted(found - keys(baseline))
    for file, kind, _ in new:
        print(f'NEW possible secret: {kind} in {file}')
    print(f'{len(found)} findings, {len(found) - len(new)} audited test values, {len(new)} new')
    return 1 if new else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
