# Shared mailboxes and SharePoint libraries for a whole team

Ruleledger reads a shared mailbox folder or a team's SharePoint document library with its own application
identity. Who may read what it brings in is the current membership of one Entra group, named by an organization
administrator when the connection is activated (ADR-102). No one has to sign in individually.

## In Microsoft Entra and Exchange (customer IT)

1. Register (or reuse) the Ruleledger application in the tenant and create a client secret kept in your secret store.
2. Application permissions, admin-consented:
   - `GroupMember.Read.All`: read the members of the readers group.
   - Mailbox: `Mail.Read`, then limit it to the one shared mailbox with Exchange **RBAC for Applications**
     (a management scope containing only that mailbox). Do not leave it tenant-wide.
   - Library: `Sites.Selected`, then grant the application **read** on the one team site.
3. Choose the readers group:
   - Mailbox: the group that has Full Access to the shared mailbox (for example "AP Team").
   - Library: the Microsoft 365 group that owns the team site. Ruleledger refuses any other group for a library.

## In Ruleledger

1. A process owner asks for the connection (Sources → Connections) with the mailbox and folder IDs, or the drive ID.
2. A different reviewer or owner approves it.
3. An organization administrator activates it:

```
RULELEDGER_MICROSOFT_TENANT_ID=<tenant GUID> RULELEDGER_MICROSOFT_APP_ID=<app GUID> RULELEDGER_MICROSOFT_APP_SECRET=<secret> \
python -m ruleledger.admin activate-group-connection --workspace ap --request <request ID> \
  --readers-group <group object ID> --by <administrator principal> \
  --statement "AP Team has Full Access to ap-changes@contoso.com" [--download-host contoso.sharepoint.com]
```

Activation checks with the app's own token that the group exists and has members, that a library is owned by that
group, and that the collection can be read. The statement and group are recorded in the audit log. Owners then see
"Readable by: Members of AP Team" on the connection.

## What Ruleledger cannot check

- Whether the group still has Full Access to the mailbox (Exchange permissions are not in Microsoft Graph).
- Whether a site owner removed the group from the whole library. Files with their own permissions are withheld.
- People in the group who are not linked to a Ruleledger person get nothing.

Not yet verified against a real tenant: the `owner.group` value Graph returns for team-site libraries and the
`inheritedFrom` field on file permissions. Both fail closed (the library is refused, or the file is withheld).
