"""Authority resolution: which statement holds for one claim, and why.

Ported from the legacy MVP (`app/graph/resolve.py`, evaluated on the AP corpus) and
adapted to Ruleledger: timezone-aware half-open validity [valid_from, valid_to),
applicability scope keys instead of a client name, and source authority as an
owner-configured rank where a lower number means greater authority.

It is a pure function over `Assertion`s for one claim group (one topic + label), so
precedence is unit-tested without a database. It produces a *recommendation*: the
publication path still requires an independent owner or reviewer decision.

1. Scope: assertions are bucketed by applicability. A scoped assertion (for example
   one client) overrides the general rule for that scope only.
2. Within a bucket, the lowest authority rank among sources whose status is
   `current` wins (ties: the later start). Authority beats recency: a newer
   statement from a lower-ranked source loses.
3. The same value (or a narrower one) from another source corroborates. Items of a
   list stated separately corroborate the source that states the whole list.
4. A different value is superseded (valid until the winner starts) or, if it did not
   start earlier, overridden and never in force. Two current sources that disagree
   also open a `value` conflict for the owner.
5. Practice never overrides a rule: it stays current as a tip, and a contradiction
   opens a `practice_vs_rule` conflict.
6. With no current source in a bucket, statements are `pending` for the owner,
   unless a general rule settles them. Unranked sources are never current.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from .temporal import utc_instant
from .values import Verdict

GENERAL = "{}"
AUTHORITATIVE = frozenset({"current"})
SOURCE_STATUSES = frozenset({"current", "superseded", "draft", "unknown"})
KINDS = frozenset({"rule", "procedure", "definition", "practice"})
UNRANKED = 1_000_000


@dataclass
class Assertion:
    key: str
    claim_group: str
    scope: str  # canonical applicability key; GENERAL for the general rule
    value: dict[str, Any] | None
    kind: str
    statement: str
    source_id: str
    source_label: str
    source_status: str
    authority_rank: int | None
    asserted_from: datetime | None
    asserted_to: datetime | None  # exclusive end, as stored by Ruleledger
    position: int = 0  # order in its source: ties go to where the rule is first stated
    # set by resolution
    status: str = "pending"
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    supersedes_key: str | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError("Unsupported knowledge kind")
        if self.source_status not in SOURCE_STATUSES:
            raise ValueError("Unsupported source status")
        if self.asserted_from is not None:
            self.asserted_from = utc_instant(self.asserted_from)
        if self.asserted_to is not None:
            self.asserted_to = utc_instant(self.asserted_to)
        if self.authority_rank is None:  # an unranked source can never win on its own
            self.source_status = "unknown" if self.source_status == "current" else self.source_status

    @property
    def rank(self) -> int:
        return UNRANKED if self.authority_rank is None else self.authority_rank


@dataclass(frozen=True)
class ConflictRecord:
    claim_group: str
    scope: str
    authoritative_key: str
    other_key: str
    kind: Literal["value", "practice_vs_rule"]
    reason: str


Comparator = Callable[[Assertion, Assertion], Verdict]


def _winner_key(a: Assertion) -> tuple[int, float]:
    return (a.rank, -(a.asserted_from.timestamp() if a.asserted_from else float("-inf")))


def _items(a: Assertion) -> set[str]:
    v = a.value or {}
    raw = v.get("items") or ([v["text"]] if v.get("text") else [])
    return {" ".join(str(x).lower().split()) for x in raw if str(x).strip()}


def _part_of(small: Assertion, big: Assertion) -> bool:
    """`small`'s items are all in `big`'s list (and `big` lists more than one)."""
    s, b = _items(small), _items(big)
    return bool(s) and len(b) > 1 and s <= b


def _defers_to(a: Assertion, others: list[Assertion]) -> Assertion | None:
    """Another source that `a` names as where the rule is stated ("per memo CM-X-02")."""
    v = a.value or {}
    text = " ".join(str(x) for x in [v.get("text") or "", *(v.get("items") or []), a.statement]).lower()
    for b in others:
        label = (b.source_label or "").lower()
        if b.source_id != a.source_id and len(label) >= 4 and label in text:
            return b
    return None


def _pick(eligible: list[Assertion]) -> Assertion:
    own = [a for a in eligible if _defers_to(a, eligible) is None] or eligible
    best = min(_winner_key(a) for a in own)
    top = [a for a in own if _winner_key(a) == best]
    return max(top, key=lambda a: (len(_items(a)), -a.position))


def _keep(a: Assertion, status: str, reason: str) -> None:
    a.status, a.reason = status, reason
    a.valid_from, a.valid_to = a.asserted_from, a.asserted_to


def _retire(loser: Assertion, winner: Assertion, why: str) -> None:
    loser.reason = why
    loser.valid_from = loser.asserted_from
    if winner.asserted_from and (loser.asserted_from is None or loser.asserted_from < winner.asserted_from):
        loser.status = "superseded"
        end = loser.asserted_to
        loser.valid_to = min(winner.asserted_from, end) if end else winner.asserted_from
    elif winner.asserted_from is None:
        loser.status, loser.valid_to = "superseded", loser.asserted_from
    else:
        loser.status = "overridden"  # never in force: the winner started first
        loser.valid_to = loser.asserted_from
    if winner.supersedes_key is None:
        winner.supersedes_key = loser.key


def _label(a: Assertion) -> str:
    rank = "unranked" if a.authority_rank is None else f"rank {a.authority_rank}"
    return f"{a.source_label} ({rank})"


def _settle(others: list[Assertion], winner: Assertion, compare: Comparator,
            conflicts: list[ConflictRecord]) -> None:
    for o in sorted(others, key=_winner_key):
        if _part_of(o, winner):
            _keep(o, "corroborating", f"part of the list in {winner.source_label}")
            continue
        verdict = compare(o, winner)
        if verdict in ("same", "narrower"):
            _keep(o, "corroborating", f"agrees with {winner.source_label}")
            continue
        current = o.source_status in AUTHORITATIVE
        if verdict == "unknown" and current:
            _keep(o, "corroborating", f"current source; wording differs from {winner.source_label}")
            continue
        _retire(o, winner, f"{_label(winner)} takes precedence over {_label(o)}")
        if current and verdict == "different":
            conflicts.append(ConflictRecord(
                winner.claim_group, winner.scope, winner.key, o.key, "value",
                f"Both sources are current; {_label(winner)} has higher authority."))


def resolve_group(group: list[Assertion], compare: Comparator) -> list[ConflictRecord]:
    conflicts: list[ConflictRecord] = []
    rules = [a for a in group if a.kind != "practice"]
    practices = [a for a in group if a.kind == "practice"]
    buckets: dict[str, list[Assertion]] = defaultdict(list)
    for a in rules:
        buckets[a.scope].append(a)
    winners: dict[str, Assertion] = {}
    for scope in sorted(buckets, key=lambda k: (k != GENERAL, k)):
        bucket = buckets[scope]
        eligible = [a for a in bucket if a.source_status in AUTHORITATIVE]
        if eligible:
            w = _pick(eligible)
            _keep(w, "current", "highest-authority current source" + ("" if scope == GENERAL else " for this scope"))
            winners[scope] = w
            _settle([a for a in bucket if a is not w], w, compare, conflicts)
        elif scope != GENERAL and GENERAL in winners:
            _settle(bucket, winners[GENERAL], compare, conflicts)
        else:
            for a in bucket:
                if a.source_status == "superseded":
                    _keep(a, "superseded", f"{a.source_label} is superseded")
                else:
                    _keep(a, "pending", "no ranked current source states this; needs owner review")
    for p in practices:
        _keep(p, "current", "expert practice (a tip; never overrides a rule)")
        rule = winners.get(p.scope) or winners.get(GENERAL)
        if rule is not None and compare(p, rule) == "different":
            conflicts.append(ConflictRecord(
                p.claim_group, p.scope, rule.key, p.key, "practice_vs_rule",
                f"Practice in {p.source_label} differs from {rule.source_label}."))
    return conflicts


def resolve(assertions: list[Assertion], compare: Comparator) -> list[ConflictRecord]:
    groups: dict[str, list[Assertion]] = defaultdict(list)
    for a in assertions:
        groups[a.claim_group].append(a)
    out: list[ConflictRecord] = []
    for g in groups.values():
        out += resolve_group(g, compare)
    return out


Action = Literal["publish", "replace", "corroborate", "reject", "practice_tip", "owner_decision"]


@dataclass(frozen=True)
class Recommendation:
    action: Action
    reason: str
    replaces_key: str | None = None
    conflicts: tuple[ConflictRecord, ...] = field(default_factory=tuple)


def recommend(candidate: Assertion, published: list[Assertion], compare: Comparator) -> Recommendation:
    """What an owner should do with one candidate given the claim's published statements.

    The candidate and published statements are resolved together; the candidate's
    resulting status maps to a recommended review action. Nothing is published here.
    """
    conflicts = tuple(resolve_group([candidate, *published], compare))
    mine = tuple(c for c in conflicts if candidate.key in (c.authoritative_key, c.other_key))
    status = candidate.status
    if candidate.kind == "practice":
        return Recommendation("practice_tip", candidate.reason, None, mine)
    if status == "current":
        retired = [p for p in published if p.status in ("superseded", "overridden")]
        if not retired:
            return Recommendation("publish", candidate.reason, None, mine)
        target = candidate.supersedes_key or retired[0].key
        return Recommendation("replace", f"{candidate.reason}; supersedes the published statement", target, mine)
    if status == "corroborating":
        return Recommendation("corroborate", candidate.reason, None, mine)
    if status in ("superseded", "overridden"):
        return Recommendation("reject", candidate.reason, None, mine)
    return Recommendation("owner_decision", candidate.reason, None, mine)
