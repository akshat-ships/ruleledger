"""Fail on any Bandit finding that has not been reviewed and accepted.

Bandit's own baseline matches by file and message only, so a new SQL string built in a file that already has an
accepted one would pass unnoticed. Here every accepted finding is pinned to its file, rule and the exact source
line Bandit flagged, with a written reason. A new finding, or an accepted line that changed, fails; an accepted
entry that no longer occurs is reported so the list stays honest.

Usage: bandit -c backend/pyproject.toml -r backend/src -f json -o bandit.json; python bandit_gate.py bandit.json
"""

from collections import Counter
import json
from pathlib import Path
import sys

ACCEPTED = Path(__file__).with_name('bandit-accepted.json')


def key(file, test_id, line):
    return (file, test_id, ' '.join(line.split()))


def findings(report):
    keys = []
    for result in report['results']:
        lines = Path(result['filename']).read_text(encoding='utf-8').split('\n')
        keys.append(key(result['filename'], result['test_id'], lines[result['line_number'] - 1]))
    return Counter(keys)


def main(argv):
    report = json.loads(Path(argv[1]).read_text(encoding='utf-8'))
    if report.get('errors'):
        print('Bandit could not scan:', report['errors'])
        return 2
    accepted = json.loads(ACCEPTED.read_text(encoding='utf-8'))['accepted']
    if any(not entry.get('reason', '').strip() for entry in accepted):
        print('Every accepted finding needs a reason.')
        return 2
    allowed = Counter(key(e['file'], e['test_id'], e['line']) for e in accepted)
    found = findings(report)
    new = found - allowed
    stale = allowed - found
    for file, test_id, line in sorted(new.elements()):
        print(f'NEW {test_id} {file}: {line}')
    for file, test_id, line in sorted(stale.elements()):
        print(f'no longer found (remove from {ACCEPTED.name}): {test_id} {file}: {line}')
    print(f'{sum(found.values())} findings, {sum((found & allowed).values())} reviewed and accepted, {sum(new.values())} new')
    return 1 if new else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
