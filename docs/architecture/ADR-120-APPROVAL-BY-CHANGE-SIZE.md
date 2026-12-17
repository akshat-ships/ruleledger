# ADR-120: Approval by the size of a change

Status: accepted (M48, 2026-12-17)

## Context

Approval chains were chosen only by a topic's risk (ADR-088). A typo fix in the price-tolerance rule went through the
same manager-and-client chain as moving the tolerance from 1% to 3%. Owners will either stop using chains or stop
fixing wording. Payments and bank details already route to the high-risk chain by topic.

## Decision

- Every change assigned for review gets a size, recorded once in `candidate_routing`:
  - `new`: the rule has no version in force.
  - `change`: it replaces a version in force.
  - `retirement`: it ends a rule.
  - `wording`: an owner declared that only the wording changes.
- **Wording-only is declared, never inferred, and never taken on trust.** A typed value has no comparator, so "over ₹5
  lakh" and "under ₹5 lakh" have the same value. The owner declares it when assigning, and Ruleledger checks it
  (`domain/wording.py`, M48b). The declaration is refused if the rule's kind, typed value or end date differs from the
  version in force, or if it is a new rule or a retirement. It is also refused if any word that carries meaning
  differs between the two statements: numbers and number words, amounts and units, comparisons ("over", "under", "at
  least", "within"), negations and exceptions ("not", "never", "only", "unless"), obligations ("must", "may"), "and" /
  "or", acronyms (CFO, GRN, PO) and names. A refusal names the difference, for example `"over" becomes "under"`. Only
  spelling (up to two letters on a word of four or more, never between two meaning words), punctuation, word order and
  plainer phrasing pass. It is strict on purpose: "PO" to "purchase order" is refused, and the change goes through the
  chain.
- **High-risk topics get no shortcut.** A high-risk chain always applies to wording-only fixes; saving one that doesn't
  is refused.
- A chain names the sizes it applies to (`approval_chains.applies_to`, default all four). A change whose size isn't
  listed gets no chain. The routing is still recorded (`not_applicable`), and the final reviewer approves alone.
- The final reviewer sees the size, what it meant for the chain, and who declared a wording-only change, next to the
  current rule. The routing is part of the decision digest; the declarer's name is display only.
- The final reviewer is always someone other than the proposer, so even a skipped chain leaves two people on every
  change.

Found while building this: a proposal mapped onto a rule already in force never recorded which version it replaced,
so publishing it could only fail (two versions of a rule can't overlap). Staging now records the version in force on
the change's start date, which is what the reviewer's recommendation already assumed.

## Consequences

- An owner can set "normal changes: manager; wording fixes: final review only" and "high-risk: always the full
  chain".
- A declaration that slips past the word check (a meaning change in ordinary words, such as "goods" to "services") is
  caught only by the final reviewer. The page tells them to compare and reject if the meaning differs.
- The proposer's seniority doesn't change the route yet. That needs Entra roles mapped to approval authority, and
  pilot data first.
