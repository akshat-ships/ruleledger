# Data retention, erasure and audit export

How to remove a source or a person, set retention windows, and hand an auditor a verifiable log. Commands run
through `python -m ruleledger.admin` with `RULELEDGER_ADMIN_DATABASE_URL` (the migration owner) and
`RULELEDGER_ORGANIZATION_ID` set. Design: ADR-080.

This is an engineering description of what the product does. It is **not legal advice**; the customer's counsel
decides what the law requires for their data.

## What is never deleted, and the one exception

Ruleledger retires knowledge instead of deleting it: a superseded rule keeps its row, its interval is closed, and
answers can be replayed as of any date. Erasure is the single governed exception, used when the content itself must
go (a data principal's request, a client contract ending, material uploaded by mistake). It:

- removes the **content** (original files, text blocks, rule wording, quotes, embeddings, stored answers, drafts,
  submissions) everywhere it flowed;
- keeps the **structure** (ids, timestamps, who approved what) and a **tombstone** recording what was erased, when,
  by whom, why, and the SHA-256 of each original, so the record of the erasure survives without the content;
- marks erased rule versions retracted, so history reads show the rule was withdrawn rather than silently missing;
- needs **two different active workspace owners** (one requests, the other approves), because it cannot be undone.

Audit logs (`governance_audit`, `identity_audit`) and tombstones are never removed by erasure or retention.

## Remove a source

```
python -m ruleledger.admin purge-source --source memo-2026-03 --by anita.rao --approved-by vikram.shah \
    --reason "Client asked for the memo to be erased" --reference REQ-42 --yes
python -m ruleledger.admin delete-objects        # then, with AWS credentials (below)
```

`--revision r3` (repeatable) erases only those revisions; without it every revision of the source goes. Rules
cited only by other sources are untouched. Answers that cited an erased rule return `purged` to the person who
asked. The command prints the purge id and counts per kind of data.

Approval happens outside the tool (the reference field is for the ticket). The tool checks both people are
active owners of a workspace that has the source, and that they differ.

## Erase a person

```
python -m ruleledger.admin erase-person --principal kiran.desai --by anita.rao --approved-by vikram.shah \
    --reason "Data principal request" --reference DPR-7 --yes
```

Removes their questions and answers, feedback, Teams replies, know-how and expert submissions they wrote,
calculation inputs, contact details and subscriptions; anonymises their SCIM profile (user name, e-mail, display
name, Entra object id) and identity audit details; turns off their sign-in links, memberships and principal. If they
had submitted a document that is now a source, the command lists it: decide separately whether to `purge-source` it,
because other people's rules may depend on it.

Do this **after** the person is removed from Entra provisioning, or SCIM will recreate them (as a new, empty
person, never with the erased data).

**Known limitation.** Principal ids are derived from the user name (SCIM turns `kiran.desai@contoso.example`
into `kiran.desai`; administrators usually choose similar ids by hand). After erasure the id stays in foreign keys,
the request's own tombstone and audit rows, because rewriting it across every table would break the audit trail.
So an erased person's name-like id remains visible to owners and in audit exports; their e-mail, display name,
Entra object id and everything they wrote do not. Opaque principal ids with the name held only in the profile are
planned; until then, tell the customer this in the DPA schedule.

## Retention windows

```
python -m ruleledger.admin set-retention --answer-days 365 --notification-days 365 --rejected-upload-days 30 --by anita.rao
python -m ruleledger.admin apply-retention        # schedule daily
```

| Data | Setting | Floor | Notes |
|---|---|---|---|
| Questions and answers | `answer-days` | 30 | Older answers become `purged`; the question text goes too |
| Notifications (sent or failed) | `notification-days` | 30 | Pending ones are never removed |
| Uploads blocked by the scanner or rejected by a reviewer | `rejected-upload-days` | 7 | Released uploads are sources, governed by purge-source |
| Settled Teams reply queue rows | fixed 30 days | — | |

### Per source: content that never became part of a rule (M55)

Administrators set this in the app (Administration → Retention), per connection and per forwarding address: keep
everything (the default), or remove after 30, 90, 180, 365 or 730 days what came in through it and never became part
of a rule. The same daily `apply-retention` run applies it, at most 500 revisions a run.

- **Always kept**: a revision cited by any rule version (current or past), used by any proposed change, or with a
  possible rule still waiting for the owner. Attachments are judged on their own: an unused email can go while the SOP
  attached to it, which became a rule, stays.
- **Removed**: the same as purge-source for that revision (original, object, parsed text, metadata, triage notes,
  read grants), with a `source_purges` tombstone: requested by the administrator who set the rule, approved by
  `retention:<kind>:<id>`, reason "Retention: not part of any rule after N days".
- The source keeps its identity, so its connector still recognises the item; seeing the same revision again doesn't
  bring it back. A changed item is new content and is kept until it too is old and unused.
| Audit logs, tombstones | never | — | Export them (below) |

Nothing is removed by time until a policy is set. Rules and their evidence are not on a timer: knowledge is kept
until someone decides to erase it.

## Object store

Originals larger than the inline limit live in the versioned evidence bucket. Purges record each object version in
`purged_objects`; `delete-objects` deletes those versions with `s3:DeleteObjectVersion` and is safe to re-run
(failures are counted and retried). Give that permission to a **separate purge role** used only for this command,
not to the API or worker roles. The bucket must not use Object Lock in compliance mode, or erasure is impossible
until the lock expires (the staging bucket has versioning, no lock).

## What is still there afterwards, and for how long

- **PostgreSQL**: overwritten rows remain in dead tuples until autovacuum, and in WAL. Run `VACUUM` on the large
  tables after a big purge if timing matters.
- **Backups**: automated RDS snapshots keep the old content until they expire (7 days in the staging plan). Manual
  snapshots must be deleted by hand. State the backup horizon in the customer's contract.
- **Model provider**: text sent for extraction or answering was redacted before sending; provider-side retention
  follows the provider agreement, not this tool.
- **Exports already handed out** (CSV, audit exports, e-mails) are outside the system.

## Audit export

```
python -m ruleledger.admin export-audit --since 2026-01-01 --until 2027-01-01 --out audit-2026.jsonl
python -m ruleledger.admin verify-audit --file audit-2026.jsonl
```

Produces JSON Lines of governance actions, identity changes, source purges and person erasures in time order. Each
line carries the hash of the previous line and its own hash, and `audit-2026.jsonl.manifest.json` records the count,
final hash and file SHA-256. `verify-audit` fails if any line was removed, reordered, edited or appended. Keep the
manifest somewhere the file's holder cannot change (e.g. send the final hash to the customer separately).

## India: DPDP Act 2023 and Rules 2025 (verify with counsel)

As we understand it, the Digital Personal Data Protection Rules were notified in November 2025, with most
obligations, including erasure and retention, taking effect 18 months later (around May 2027). Points that shaped
this design:

- The customer is the data fiduciary; Ruleledger acts as a processor and erases on the customer's instruction
  (`erase-person`, `purge-source`).
- The Rules require logs and traffic data of processing to be kept for at least one year; audit logs are therefore
  never erased by these tools, and a retention floor is not offered for them.
- Erasure once a purpose is served maps to retention windows on answers and notifications.

Check the current text and dates with counsel before relying on any of this; this section may be out of date.
