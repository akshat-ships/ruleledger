# ADR-128: Where AI runs, workspace names, the last proposer outcomes, and new-request pings

Status: accepted

## Where AI runs (Admin → Service health)

Administrators see each AI step's model, provider and processing location for the last 30 days, with call counts.
It is read from metered calls (`inference_usage.stage` and `model_id`), not from configuration, so it shows what
actually ran, and both providers for a while after a switch. The location follows from the model ID because both
policies only accept IDs whose location is fixed: Foundry takes only US Data Zone deployments named after their model
(ADR-127), and Bedrock takes geographic inference profiles or single-region models (ADR-116). An ID that matches
neither shows as unknown. The administration role gains column reads of `stage` and `model_id`; re-apply roles.

## Workspace names

Admin's people, groups and per-source retention lists name workspaces instead of showing their IDs. Responses gain
`workspace_name` and `workspace_names`; existing fields are unchanged.

## Two more proposer outcomes (migration 0088)

- **Nothing found.** When extraction of a revision finishes with no possible rule and nothing the model couldn't
  check, whoever submitted it (a forwarded message, transcript, expert reply or know-how) hears that no rule was
  found, and is told how to raise it as know-how if it does change how work is done. It is nobody's decision, so the
  update has no actor. Documents uploaded directly are not covered. "What you sent" now says whether finding rules
  is still going on, and counts items the model couldn't check as waiting for the owner.
- **Corroborated.** When a reviewer finds that a change states a rule already in force and adds its evidence to that
  rule, the people who sent the material hear so, and "What you sent" shows it as "Backs a rule". Before, the item
  stayed at "final review" for good.

As before, no rule text and no reason leave Ruleledger. Ingestion workers gain a read of `quarantine_releases`.

## New-request pings (site)

With `NEW_REQUEST_WEBHOOK_URL` set, each new access request (not a same-day repeat) posts the company's name, size
and suite and a console link to that webhook. The person's name, email and message are never sent. HTTPS only, no
redirects, three-second timeout; a failure is logged and the request is still saved. The privacy notice says so
(version 2026-12-22).
