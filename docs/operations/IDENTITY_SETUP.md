# Identity setup: Entra ID sign-in and SCIM provisioning

**Status:** built and tested against synthetic Entra tokens and Entra's SCIM request sequence. Not yet run
against a real tenant.

## 1. Sign-in (OIDC)

1. **API app registration** (single tenant): *Expose an API* → add the delegated scope `access_as_user`.
   In the app manifest set `accessTokenAcceptedVersion` (`requestedAccessTokenVersion` in the new manifest) to `2`;
   Ruleledger accepts only v2.0 tokens.
2. **Web app registration** (single tenant): redirect URI `https://<web>/api/auth/callback/azure-ad`; API permission
   for the scope above; admin consent.
3. API settings:

| Setting | Value |
| --- | --- |
| `RULELEDGER_ENTRA_TENANT_ID` | tenant ID |
| `RULELEDGER_ISSUER` | `https://login.microsoftonline.com/<tenant ID>/v2.0` |
| `RULELEDGER_AUDIENCE` | the API app's client ID |
| `RULELEDGER_ENTRA_SCOPE` | `access_as_user` |

   No public-key file is needed: keys come from the tenant's published key set and are refreshed automatically.
4. Web settings: `AZURE_AD_CLIENT_ID`, `AZURE_AD_CLIENT_SECRET`, `AZURE_AD_TENANT_ID`,
   `RULELEDGER_API_SCOPE=api://<API client ID>/access_as_user`.

People are identified by their Entra object ID (`oid`), which is the same for the web app, the Teams bot and SCIM.
Tokens from other tenants, v1.0 tokens, app-only tokens and tokens without the scope are refused.

**Sessions.** The web session lasts at most 8 hours; the API access token is refreshed on the server and never
reaches the browser. When it cannot be refreshed, the next request sends the person to sign in and back.
Everyone has *Sign out* in the account menu. Disabling a person in Entra stops their access at the next request
once SCIM has synced it (Entra's provisioning cycle, typically up to 40 minutes); to cut access at once, also revoke
their sessions in Entra.

## 2. Provisioning (SCIM 2.0)

1. Generate a long random secret (for example `openssl rand -base64 48`). Give Ruleledger only its SHA-256:
   `RULELEDGER_SCIM_TOKEN_SHA256=$(printf %s "$SECRET" | sha256sum | cut -d' ' -f1)`, plus
   `RULELEDGER_SCIM_DATABASE_URL` for the dedicated SCIM database role. Give that role the grants listed in
   `ruleledger.api.scim_database` and membership of the group role the migrations create:
   `GRANT ruleledger_provisioning TO <scim role>;` (the API refuses a SCIM role without it, or with more access).
   Upgrading an existing deployment to migration 0057 also needs `GRANT SELECT ON principal_suspensions TO <scim role>;`
   (the API refuses a SCIM role that cannot read every table it needs).
2. In Entra, create an enterprise app (non-gallery) → *Provisioning* → *Automatic*. Tenant URL `https://<api>/scim/v2`,
   secret token = the secret. *Test connection*.
3. **Mappings, users:** edit the `externalId` row and set its source attribute to **`objectId`** (the default,
   `mailNickname`, is refused). Keep `userName` ← `userPrincipalName`, `active`, `displayName`, `name.*` and the work email.
   Other attributes are accepted and ignored.
4. **Mappings, groups:** keep the defaults (`displayName`, `members`, `objectId` → `externalId`).
5. Assign the users and groups that should use Ruleledger to the enterprise app, then start provisioning.

## 3. Roles from groups (administrator)

Workspace roles come from Entra groups. After the groups are provisioned:

```
python -m ruleledger.admin map-group --workspace ap --by <your principal> --group "AP Owners" --role owner
python -m ruleledger.admin map-group --workspace ap --by <your principal> --group "AP Reviewers" --role reviewer
python -m ruleledger.admin map-group --workspace ap --by <your principal> --group "AP Team" --role employee
```

The highest mapped role wins. People in no mapped group lose access to that workspace; `unmap-group` removes a
mapping. Workspaces without any mapping keep hand-managed memberships. Every change is in the identity audit log.

Each provisioned person automatically gets their email and Teams contacts and their Teams bot link, so
`link-teams` is only needed in tenants without SCIM. Deleting a user in Entra retires them (their history stays);
provisioning them again restores the same person.
