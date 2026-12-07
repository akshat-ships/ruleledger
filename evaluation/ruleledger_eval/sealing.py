"""Sealed held-out sets (ADR-106).

A held-out number means something only if nobody tuned against it. The ledger records the set's fingerprint when it
is sealed and every run after that, so a report always says whether it is the first run on that set (quotable) or a
repeat (not a held-out number any more). The ledger and the set live together, outside this repository.

    python -m ruleledger_eval seal ~/private/pilot-heldout.json --ledger ~/private/ledger.json --note "AP team, Dec 2026"
    python -m ruleledger_eval capture --suite ~/private/pilot-heldout.json --ledger ~/private/ledger.json --bedrock-model …
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path


class SealError(ValueError):
    pass


def fingerprint(path: Path) -> str:
    return sha256(Path(path).read_bytes()).hexdigest()


def _load(ledger: Path) -> dict:
    return json.loads(ledger.read_text()) if ledger.exists() else {'sets': {}}


def _save(ledger: Path, data: dict) -> None:
    ledger.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def seal(path: Path, ledger: Path, *, note: str) -> dict:
    """Record the set's fingerprint. Sealing the same content twice is refused, so a set cannot be quietly reset."""
    digest = fingerprint(path)
    data = _load(ledger)
    if digest in data['sets']:
        raise SealError('This set is already sealed; its runs so far stay on record')
    entry = {'file': Path(path).name, 'sealed_at': datetime.now(timezone.utc).isoformat(), 'note': note, 'runs': []}
    data['sets'][digest] = entry
    _save(ledger, data)
    return {'sha256': digest, **entry}


def record_run(path: Path, ledger: Path, *, models: str, prompt_version: str, metrics: dict) -> dict:
    """Append this run and say what it is. A changed file is a different set: it is not sealed."""
    digest = fingerprint(path)
    data = _load(ledger)
    entry = data['sets'].get(digest)
    if entry is None:
        return {'sealed': False, 'note': 'Not a sealed set (or the file changed since sealing): not a held-out number.'}
    previous = len(entry['runs'])
    entry['runs'].append({'at': datetime.now(timezone.utc).isoformat(), 'models': models, 'prompt_version': prompt_version,
                          'metrics': metrics})
    _save(ledger, data)
    note = (f"First run on sealed set {digest[:12]} ({entry['note']}): a held-out number." if previous == 0 else
            f"Repeat run {previous + 1} on sealed set {digest[:12]}: not a held-out number; quote run 1 "
            f"({entry['runs'][0]['models']}, {entry['runs'][0]['at'][:10]}).")
    return {'sealed': True, 'first_run': previous == 0, 'run': previous + 1, 'note': note}
