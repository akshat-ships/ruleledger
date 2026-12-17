# Ruleledger for Microsoft Teams

A private chat bot (ask about rules, get cited answer cards, mark answers helpful or not, send uncovered
questions to an expert, approve rule changes), activity-feed notifications when a rule someone follows changes,
and, added to a team, prompt pickup of changes agreed in connected channels.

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

### On the AWS deployment (ADR-119)

1. In your private staging config, set `entra.teams_bot_app_id` to the bot's app (client) ID and turn on
   `features.teams`. Optional: `features.teams_meetings` (read transcripts of meetings the app is added to,
   ADR-118) and `features.teams_answer_detail` (`"link"` by default, or `"full"`; see below).
2. Re-run `ops/aws/staging_secrets.py`. It asks for the bot's client secret without showing it, puts it only in
   the API's and the answer worker's secrets, and writes `enable_teams: true` into the Terraform variables.
   Update the GitHub variable `STAGING_TFVARS_JSON` with the new file.
3. Open a public window. With Teams on, `/teams/messages` (POST only) is reachable from anywhere, because
   Microsoft calls it from Azure addresses that can't be listed. Every request must carry a valid Bot Framework
   token for your app and your tenant, or it is refused. Every other path stays limited to the window's IP
   ranges. The answer worker may then reach Microsoft over HTTPS, to send replies and read transcripts; the
   ingestion worker still can't.
4. Set the Azure Bot's messaging endpoint to `https://<your staging hostname>/teams/messages`.

Closing the window closes all of this. Approval cards and change notifications in Teams need the governance
lane, which the AWS deployment does not run yet.

### Elsewhere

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

## 5. Add it to a team (channels picked up within seconds)

A team owner adds the app to a team and consents to **ChannelMessage.Read.Group** and **ChannelMember.Read.Group**
(resource-specific consent; no tenant-wide permission). From then on, a message in that team's channels makes Ruleledger fetch the thread
now, instead of at the connector's next pass:

- only for channels an owner has connected as a Teams channel source (Sources → Microsoft); others are ignored;
- the bot keeps nothing from the message: the thread is fetched through Graph with the connector's own access
  check, exactly as before, just sooner;
- the bot never answers or repeats a rule in a channel (channel members may not all be allowed to see it); a
  mention gets a pointer to the private chat.

Private and shared channels are not covered: Microsoft does not reliably deliver their messages to bots.

## 5a. Connect a channel by membership (who can see what it brings in)

When the app is added to a team, the team owner also consents to **ChannelMember.Read.Group**. A Teams channel
source can then be activated *by membership*: the app reads the channel's messages and members with its own
token, and every member of the channel in your tenant who is a Ruleledger person can see the threads it brings in
(and the rules quoting them). Nobody has to sign in separately, and there is no five-person limit.

1. An owner requests the channel (Sources → Connections, paste "Get link to channel"); a different administrator
   approves it there.
2. An administrator activates it:

   ```
   RULELEDGER_ADMIN_DATABASE_URL=... RULELEDGER_ORGANIZATION_ID=... \
   RULELEDGER_TEAMS_TENANT_ID=<tenant> RULELEDGER_TEAMS_BOT_APP_ID=<app id> RULELEDGER_TEAMS_APP_SECRET=<secret> \
   python -m ruleledger.admin activate-teams-channel --workspace ap --request <request id>
   ```

   It checks, with the app's own token, that the channel is visible, is standard or private (shared channels are
   refused: their members span organizations), has members in your tenant, and that its messages can be read.
   It prints how many members will be able to see it.
3. Members are re-read every few minutes; someone who leaves the channel loses access to its threads at the next
   access refresh, and someone who joins gains it.

Guests from other tenants are never granted. People are matched by their Entra object ID, the same identity they
sign in to Ruleledger with. Mailboxes, SharePoint libraries and transcripts still use the delegated pilot model
(at most five consenting people).

## 6. Approval cards

Approvers whose notification channel is Teams, and who have chatted with the bot at least once, get approval
requests, reminders and escalations as a card in that chat. Set `WorkerConfig.teams_tenant_id` with
`teams_client`. With `teams_answer_detail='full'` the card shows the change and has Approve and Reject buttons
(a reason is required); the decision counts only if the change is still the version the card showed. With
`'link'` the card shows no rule text and no buttons, only a link, because nobody should approve what they were
not shown. Everyone else gets the activity-feed notification.

## 7. Send to Ruleledger (any message)

Once the app is installed for a person, every message in Teams (one-to-one chats, group chats, channels) has
**⋯ → More actions → Send to Ruleledger**. They can add a note on what it changes. It arrives under
Review → Answers and know-how as **From Teams**, with the author, the time and the note; the process owner takes it
in (screening, triage, extraction, review) or marks it not needed. Nothing sent this way changes a rule by itself,
and nothing is posted in the chat. Only people linked to a workspace member (step 3) can send; text only, up to
4,000 characters (attachments and images are not sent yet).

## 8. Add it to a meeting (transcripts for review)

Anyone linked to a workspace member (step 3) can add Ruleledger to a scheduled Teams meeting (**Apps → Add an app**
in the meeting, or from the meeting chat). Teams then grants the app resource-specific consent for **that meeting
only**: `OnlineMeeting.ReadBasic.Chat` and `OnlineMeetingTranscript.Read.Chat`. Nothing tenant-wide is granted.

- When it's added, it posts one notice in the meeting chat saying that the transcript will go to the process owner
  for review. If the person who added it isn't linked, it says it won't read the meeting, and doesn't.
- When the meeting ends, the worker asks Teams which online meeting it was, then reads the newest transcript from
  Graph. It tries every 10 minutes and stops after 6 hours if there is still no transcript (for example,
  transcription was never turned on).
- The transcript arrives under Review → Answers and know-how as **Meeting transcript**, with the first turns shown.
  The process owner takes it in (it is parsed as a transcript, with speakers and times) or marks it not needed.
- Removing the app from the meeting before it ends stops the reading. It never answers or posts anything else in a
  meeting chat.

Deployment: pass `meeting_reader=ruleledger.ingestion.teams_meetings.meeting_reader(...)` to the worker's
`WorkerConfig`, together with the bot client. Transcription must be on for the meeting. Not yet run against a real
tenant.

## What the bot will not do

It answers only in one-to-one chats, only from approved rules the person can see (re-checked when the answer is
sent), never from general knowledge, and shares a question with an expert only when the person switches on the
consent toggle on the card. In channels it only notices that a connected thread changed. In meetings it posts one notice when added and
otherwise stays silent.
