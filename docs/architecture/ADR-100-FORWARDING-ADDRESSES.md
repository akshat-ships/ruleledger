# ADR-100: Forwarding addresses

Status: accepted (M22, 2026-12-06)

## Context

Most client rule changes arrive by email. The mailbox connector needs Microsoft consent from up to five people and
cannot serve a whole team; many clients and teams are not on Microsoft at all. A forwarding address works with any
mail system: CC or forward the email and it is captured.

## Decision

- Owners create addresses per workspace with a name, the sender domains allowed (subdomains included) and who may
  read what arrives (the source audience, ADR-099). The local part is the name plus 40 random bits.
- The deployment's mail service posts raw MIME to `/inbound-email`, signed with a shared secret over timestamp,
  envelope recipient and body (five-minute window). The recipient decides the tenant through a `SECURITY DEFINER`
  lookup pinned to its schema, the only lookup before the organization fence is set.
- A message is kept only if the address is active, the From domain is allowed and the receiving service's own
  `Authentication-Results` (identified by the configured authserv-id, topmost only) says `dmarc=pass`. Headers the
  sender wrote are ignored. Triage still labels spoofs as a second layer.
- Kept mail becomes `manual:email-<hash of organization + Message-ID>` (inside the existing manual-source RLS
  boundary; no new insert path into source tables), one revision per distinct content, parsed, triaged and extracted
  like any email. The address's audience is recorded for it. Readable attachments (PDF, Office, CSV, images; up to ten,
  signature-checked) become sources of their own with the same audience (updated M54: this line said they were not parsed).
- Every arrival is logged with outcome, sender domain and a Message-ID hash; no content or addresses for refusals.
- A dedicated database role with an exact column contract and a startup check.

## Consequences

- Clients on any mail system can feed rule changes; owners see kept and refused counts per address.
- Mail from senders whose domains do not publish DMARC is refused; the owner sees it counted as refused.
- Needs the deployment to run an inbound mail service and relay; not wired in any runtime yet.
