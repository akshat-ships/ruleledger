# Google Workspace: shared drives and Gmail labels

Ruleledger reads a Google shared drive, or one label of a shared Gmail account, with a service account. Who may
read what it brings in is the current membership of one Google group, named by an organization administrator
(ADR-103).

## In Google Cloud and the Admin console (customer IT)

1. Create a Google Cloud project and a service account for Ruleledger; create a JSON key and keep it in your secret
   store. Never paste the key into a chat or a ticket.
2. Shared drive: add the service account's email to the shared drive as a **Viewer**. No domain-wide delegation is
   needed for Drive.
3. Admin console → Security → API controls → Domain-wide delegation: add the service account's client ID with only
   - `https://www.googleapis.com/auth/admin.directory.group.member.readonly` (read the readers group), and
   - `https://www.googleapis.com/auth/gmail.readonly` only if you connect a Gmail label.
4. Choose a Workspace administrator account that Ruleledger impersonates to read group membership.
5. Choose the readers group:
   - Shared drive: a group that is a member of the shared drive. Ruleledger checks this.
   - Gmail label: the group whose members work that mailbox (Google does not expose mailbox delegation, so this is
     your statement, recorded).

## In Ruleledger

1. A process owner asks for the connection (Sources → Connections): paste the shared drive's address
   (drive.google.com/drive/folders/…), or enter the Gmail label identifier as `mailbox!domain!!Label_123`
   (for `ap-changes@contoso.com`, label `Label_123`: `ap-changes!contoso.com!!Label_123`; the inbox is `INBOX`).
2. A different reviewer or owner approves it.
3. An organization administrator links people's Google account IDs (Administration → People → Linked accounts, or
   `python -m ruleledger.admin link-google`) and activates the connection:

```
RULELEDGER_GOOGLE_SERVICE_ACCOUNT_FILE=/secure/ruleledger-sa.json RULELEDGER_GOOGLE_DOMAIN=contoso.com \
RULELEDGER_GOOGLE_ADMIN_SUBJECT=it-admin@contoso.com \
python -m ruleledger.admin activate-google-connection --workspace ap --request <request ID> \
  --readers-group ap-team@contoso.com --by <administrator principal> \
  --statement "AP Team is the member group of the AP Policies shared drive"
```

## What you get, and what is withheld

- Google Docs, Sheets and Slides are read as Word, Excel and PowerPoint exports; PDFs and Office files as they are.
  Folders, forms and shortcuts are skipped.
- A drive file is granted only if its own permissions include the readers group. Files in limited-access folders,
  or with more permissions than fit one page, are withheld.
- Gmail: only messages carrying the label; messages moved out of it, trashed or marked spam are withdrawn.
- Group members whose Google account is not linked to a Ruleledger person get nothing.

Not verified against a real Workspace domain; unexpected shapes fail closed.
