# ADR-114 — Approval chains that follow the organisation; people by name

M38.

**Context.** Approval chain steps named fixed people, and every picker was a dropdown of principal IDs. With people,
departments and managers now coming from Microsoft Entra (ADR-113), an organisation of hundreds needs approvals that
route themselves ("the proposer's manager signs off") and pickers that search, not list.

**Decision.**

- A chain step chooses its approvers one of four ways (`approval_chain_steps.members_from`): these people
  (`fixed`, as before), the proposer's manager, the proposer's manager's manager, or the reviewers in the proposer's
  department. Client steps always name people.
- For organisation-following steps, the named people are the fallback. When a change's chain starts, the step is
  resolved once and the result kept with the change (`candidate_step_members`, marked `structure` or `fallback`), so
  a later directory sync never moves an approval in progress. Only active owners and reviewers of the workspace are
  ever chosen, and the proposer never is. A step never needs more approvals than it found.
- The final reviewer's decision digest binds who the approvers are (IDs), not their current names, so a rename at
  the next sync does not force a re-read.
- The governance role may read the directory records (`scim_users`) to name people and answer these questions.
  `/governance/people` searches workspace members by name, email or job title (at most 20, the caller's department
  first, optional department filter); `/governance/reviewers` and chain progress carry names.
- The web app's pickers search instead of listing (`PersonPicker`); chain progress says how each step chose its
  people and whether the fallback was used.

**Consequences.** Setting up "manager, then department head" once covers every team. Gaps in Entra (no manager, a
manager who is not a reviewer) fall back visibly rather than silently skipping a step.

**Rejected.** Re-resolving at each vote (an approval would move under the approver). A "department head" field kept
in Ruleledger (structure stays in Entra; the manager's manager stands in). Listing everyone in dropdowns.
