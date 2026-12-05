"""Approval chains: who must agree to a change before the final reviewer may publish it.

A chain is an ordered list of steps. Steps with the same position run in parallel (for example the process
manager and the client together); a position starts only when every step before it is complete. Each step
names its members and how many of them must approve (k of n). The final reviewer's existing decision, bound
to the exact evidence and text, stays the last step and publishes.

Rules that no configuration can turn off:
  - the person who submitted the change never votes on it;
  - nobody votes twice on the same change, so nobody approves two steps;
  - one rejection, by any member of an active step, rejects the change;
  - a missed deadline never approves anything: it reminds, then escalates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re

MAX_STEPS = 8
MAX_MEMBERS = 20
NAME = re.compile(r"^[A-Za-z][A-Za-z0-9 &'()/.,-]{0,59}$")


class ChainInvalid(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Step:
    position: int
    name: str
    members: frozenset[str]
    required: int = 1
    deadline_days: int = 1
    escalate_to: str | None = None
    external: bool = False  # a client-side step: may include client approvers, who act only through a link
    share_evidence: bool = False  # client approvers may read the evidence passages, not just the statement


@dataclass(frozen=True, slots=True)
class Vote:
    step: str
    principal_id: str
    approve: bool
    at: datetime
    on_behalf_of: str | None = None


@dataclass(frozen=True, slots=True)
class StepState:
    step: Step
    status: str  # waiting | active | approved | rejected
    approvals: int
    voters: frozenset[str]
    active_since: datetime | None
    delegates: dict = field(default_factory=dict)  # member -> delegate for this step


@dataclass(frozen=True, slots=True)
class ChainState:
    status: str  # in_progress | approved | rejected
    steps: tuple[StepState, ...]

    @property
    def active(self) -> tuple[StepState, ...]:
        return tuple(s for s in self.steps if s.status == 'active')


def validate(steps: list[Step] | tuple[Step, ...]) -> tuple[Step, ...]:
    """Positions 1..n without gaps, unique names, sensible quorums and deadlines."""
    steps = tuple(sorted(steps, key=lambda s: (s.position, s.name)))
    if not 1 <= len(steps) <= MAX_STEPS:
        raise ChainInvalid(f'A chain has 1 to {MAX_STEPS} steps')
    if len({s.name.lower() for s in steps}) != len(steps):
        raise ChainInvalid('Step names must be unique')
    positions = sorted({s.position for s in steps})
    if positions != list(range(1, len(positions) + 1)):
        raise ChainInvalid('Step positions must run 1, 2, 3... without gaps')
    for s in steps:
        if not isinstance(s.name, str) or not NAME.match(s.name):
            raise ChainInvalid('Invalid step name')
        if not 1 <= len(s.members) <= MAX_MEMBERS:
            raise ChainInvalid(f'"{s.name}" needs 1 to {MAX_MEMBERS} members')
        if type(s.required) is not int or not 1 <= s.required <= len(s.members):
            raise ChainInvalid(f'"{s.name}" cannot require more approvals than it has members')
        if type(s.deadline_days) is not int or not 1 <= s.deadline_days <= 30:
            raise ChainInvalid('Deadlines are 1 to 30 working days')
    return steps


def check_people(steps: tuple[Step, ...], clients: frozenset[str]) -> None:
    """Client approvers (no sign-in) only in client steps, and never the person a late step escalates to."""
    for s in steps:
        if not s.external and s.members & clients:
            raise ChainInvalid(f'"{s.name}" is not a client step, so it cannot include client approvers')
        if s.escalate_to in clients:
            raise ChainInvalid('A late step escalates to someone in this workspace, not to a client approver')
        if s.share_evidence and not s.external:
            raise ChainInvalid('Only a client step can choose to share evidence')


def evaluate(steps: tuple[Step, ...], votes: tuple[Vote, ...], started_at: datetime,
             delegations: dict[tuple[str, str], str] | None = None) -> ChainState:
    """The chain's state from its votes. `delegations` maps (step, member) to the person voting instead."""
    delegations = delegations or {}
    by_step: dict[str, list[Vote]] = {}
    for vote in votes:
        by_step.setdefault(vote.step, []).append(vote)
    states, rejected, previous_done_at, blocked = [], False, started_at, False
    for position in sorted({s.position for s in steps}):
        group = [s for s in steps if s.position == position]
        group_done_at = previous_done_at
        group_complete = True
        for step in group:
            step_votes = by_step.get(step.name, [])
            approvals = len({v.on_behalf_of or v.principal_id for v in step_votes if v.approve})
            voters = frozenset(v.principal_id for v in step_votes)
            delegates = {m: d for (name, m), d in delegations.items() if name == step.name}
            if any(not v.approve for v in step_votes):
                status, rejected = 'rejected', True
            elif blocked:
                status = 'waiting'
            elif approvals >= step.required:
                status = 'approved'
                done = sorted(v.at for v in step_votes if v.approve)[step.required - 1]
                group_done_at = max(group_done_at, done)
            else:
                status = 'active'
            if status != 'approved':
                group_complete = False
            states.append(StepState(step, status, approvals, voters, None if blocked else previous_done_at, delegates))
        if not group_complete:
            blocked = True
        previous_done_at = group_done_at
    status = 'rejected' if rejected else ('approved' if all(s.status == 'approved' for s in states) else 'in_progress')
    return ChainState(status, tuple(states))


def can_vote(state: ChainState, step_name: str, principal_id: str, submitter: str, voted: frozenset[str]) -> str | None:
    """None when the person may vote on this step now; otherwise the reason they may not."""
    if state.status != 'in_progress':
        return 'The approval chain is closed'
    if principal_id == submitter:
        return 'The person who submitted a change cannot approve it'
    if principal_id in voted:
        return 'You have already voted on this change'
    target = next((s for s in state.steps if s.step.name == step_name), None)
    if target is None or target.status != 'active':
        return 'This step is not waiting for a decision'
    delegated_away = principal_id in target.delegates
    acting_for = [m for m, d in target.delegates.items() if d == principal_id]
    if principal_id in target.step.members and not delegated_away:
        return None
    if acting_for:
        return None
    return 'You are not an approver for this step'


def acting_for(state: ChainState, step_name: str, principal_id: str) -> str | None:
    """The member a delegate votes for, or None when voting as themselves."""
    target = next(s for s in state.steps if s.step.name == step_name)
    if principal_id in target.step.members and principal_id not in target.delegates:
        return None
    return next((m for m, d in target.delegates.items() if d == principal_id), None)
