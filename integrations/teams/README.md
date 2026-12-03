# Ruleledger for Microsoft Teams

A private chat bot (ask about rules, get cited answer cards, mark answers helpful or not, send uncovered
questions to an expert) and activity-feed notifications when a rule someone follows changes.

**Status:** built and tested against synthetic Bot Framework tokens and a fake Bot Connector. It has
**not** yet been run against a real Microsoft 365 tenant; that is the next gate (product plan, M7).

## 1. Register the app (tenant admin)

1. In Microsoft Entra ID, create a **single-tenant** app registration. Its *Application (client) ID* is the
   bot ID, the Teams app ID and the ID used for notifications. Create a client secret and keep it in the
   deployment's secret store; Ruleledger reads it only when it needs a token.
2. Create an **Azure Bot** resource using that app (type *Single tenant*), set the messaging endpoint to
   `https://<your Ruleledger API>/teams/messages`, and enable the **Microsoft Teams** channel.
3. For change notifications, grant the app the Microsoft Graph application permission
   **TeamsActivity.Send** and give admin consent.

## 2. Configure Ruleledger

API settings (environment):

| Setting | Value |
| --- | --- |
| `RULELEDGER_TEAMS_BOT_APP_ID` | the app (client) ID |
| `RULELEDGER_TEAMS_TENANT_ID` | your Entra tenant ID; messages from any other tenant are refused |
| `RULELEDGER_TEAMS_WORKSPACE_ID` | the Ruleledger workspace the bot answers from |
| `RULELEDGER_TEAMS_SERVICE_HOSTS` | JSON list of Bot Connector hosts replies may go to, normally `["smba.trafficmanager.net"]` |

The API also needs the answer and governance databases. Deployment code builds the bot's verifier and
client with `ruleledger.api.teams.build_teams_binding(settings, secret_provider=...)` and passes it to
`create_app(..., teams_binding=...)`.

Worker (answer lane): set `WorkerConfig.teams_client` (from `ruleledger.ingestion.teams_bot.bot_client`),
`teams_answer_detail` and `app_url`. `teams_answer_detail` is a deliberate choice:

- `full`: the answer text, its sources and older versions appear in the chat;
- `link`: the card only says the answer is ready and links to Ruleledger. Use this if rule text must not
  stay in Teams chat history, which keeps it after someone's access changes.

For notifications, add `TeamsActivitySender` to `WorkerConfig.notification_senders['teams']`, and set each
person's Teams contact (their Entra object ID) under Setup → People.

## 3. Link people's Teams accounts (administrator)

The bot acts as the person whose Teams account sent the message, so linking is an administrator step, recorded in
the audit trail:

```
RULELEDGER_ADMIN_DATABASE_URL=... RULELEDGER_ORGANIZATION_ID=... \
python -m ruleledger.admin link-teams --workspace ap --by <your principal ID> \
    --principal <person's principal ID> --tenant <tenant ID> --object-id <person's Entra object ID>
```

`unlink-teams` turns a link off (links are never deleted). An unlinked account only ever hears that it is not
linked. SCIM provisioning (M8) is expected to replace manual linking.

## 4. Build and upload the app package

```
python integrations/teams/build_package.py --app-id <app ID> --web-url https://ruleledger.contoso.com \
    --privacy-url https://contoso.com/privacy --terms-url https://contoso.com/terms --version 1.0.0 --out dist/
```

Upload `dist/ruleledger-teams-1.0.0.zip` in the Teams admin center (Manage apps → Upload), then make it available
to the AP team or pre-install it with an app setup policy. Activity-feed notifications reach only people who have
the app installed.

## What the bot will not do

It works only in one-to-one chats, answers only from approved rules the person can see (re-checked when the
answer is sent), never answers from general knowledge, and shares a question with an expert only when the
person switches on the consent toggle on the card.
