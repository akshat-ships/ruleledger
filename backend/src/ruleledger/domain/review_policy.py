"""Who may approve a candidate: the risk-based review policy.

Ported from the legacy MVP's governance policy (`app/govern/policy.py`), adapted to
Ruleledger, where nothing is published without an independent reviewer. The policy decides
whether that reviewer must also be a registered owner of the candidate's topic and scope:

- no registered owner for the topic and scope (or not in the catalog): any assigned reviewer
  approves a normal-risk change, as before the policy existed; a high-risk change needs a
  workspace owner;
- a high-risk topic: a registered owner of the topic for that scope approves;
- a submitter who is not a registered owner of the topic and scope: an owner approves;
- otherwise any assigned independent reviewer approves.

Rejection is never restricted: any assigned reviewer may reject. Pure function, no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PolicyVerdict:
    requires: str  # 'any_reviewer' | 'topic_owner' | 'workspace_owner'
    allowed: bool  # may this reviewer approve?
    risk: str
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return dict(requires=self.requires, allowed=self.allowed, risk=self.risk, reasons=list(self.reasons))


def decide(*, catalogued: bool, risk: str, owners_registered: bool, submitter_is_owner: bool,
           reviewer_is_topic_owner: bool, reviewer_is_workspace_owner: bool, topic: str | None = None) -> PolicyVerdict:
    if risk not in ('normal', 'high'):
        raise ValueError('Unknown risk')
    reasons = []
    if not catalogued or not owners_registered:
        why = 'the rule is not in the owner-managed catalog' if not catalogued else f'no registered owner for {topic or "this topic"}'
        if risk == 'high':
            return PolicyVerdict('workspace_owner', reviewer_is_workspace_owner, risk, (f'{topic or "this topic"} is high risk', why))
        return PolicyVerdict('any_reviewer', True, risk, (why,))
    if risk == 'high':
        reasons.append(f'{topic or "this topic"} is high risk')
    if not submitter_is_owner:
        reasons.append('submitted by someone who is not a registered owner of this topic and scope')
    if reasons:
        return PolicyVerdict('topic_owner', reviewer_is_topic_owner, risk, tuple(reasons))
    return PolicyVerdict('any_reviewer', True, risk, ('registered owner submitted a normal-risk change',))
