# ADR-124: Attachments from connected mailboxes

Status: accepted (M54, 2026-12-18)

## Context

A rule change usually arrives as a document attached to an email: a revised SOP, a rate card, a circular. Forwarding
addresses (ADR-100) already took attachments in as their own sources. Connected mailboxes did not: the connector
downloads the whole message, but only its text was read and the attachments were dropped, so the actual rule never
reached the knowledge base.

## Decision

- When a connected mailbox yields an email, each readable attachment becomes a source of its own (migration 0086,
  `connector_attachments`). Readable means the formats forwarding addresses accept: PDF, Word, Excel, PowerPoint, CSV
  and images, at most ten per email, each checked against its format's signature. Anything else is skipped.
- Its readers are exactly the email's readers. It gets the same short-lived grants, renewed when the email is
  observed and revoked when the email's are.
- It lives as long as the email: it is marked deleted when the email is deleted, moved out of the folder or edited to
  drop it, and loses access when the email does on a refresh, on disconnecting, or on consent withdrawal (all through
  `_revoke`).
- It parses, triages and extracts like any source. Its file name (folders and control characters removed) names it in
  the source list and, when the document has no title of its own, in answer citations.
- With an evidence bucket configured, attachment bytes are stored there before the transaction, as the email's are.

## Not included

- Attachments of Teams messages sent with "Send to Ruleledger" or read from channels. They are links to SharePoint or
  OneDrive files, which need file access the Teams connection doesn't have; a connected document library covers them.
- Inline images inside an email body, and attachments nested inside an attached email.
