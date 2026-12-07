# Slack channels

Rule changes agreed in a Slack channel reach review the same way as from Teams: each thread becomes a source, the
channel's members are the people who may read it, and a message in the channel makes Ruleledger fetch its thread
within seconds. The app reads only; it never posts, and it sees only channels it has been added to.

## 1. Create the Slack app (customer's Slack administrator)

Create an app from `manifest.template.json` (api.slack.com → Your apps → Create from manifest), replacing
`{{API_URL}}` with the Ruleledger API address. Scopes: read channel and private-channel history and membership,
and people's names, and shared files. Install it to the workspace; keep the **Bot User OAuth Token** (`xoxb-…`) and the
**Signing Secret** in the deployment's secret store, never in files or chat.

Add the app to each channel to be connected (`/invite @Ruleledger`). Direct messages and group DMs are never read.

## 2. Deployment

- API: pass `slack_binding=SlackBinding(signing_secret=<callable returning the secret>, team='T…')` to `create_app`.
  Every event is checked against the signing secret and must be under five minutes old; nothing from it is stored.
- Worker: for Slack connections, use `slack_adapter_factory(lookup, SlackClient(token_provider=<callable>, enabled=True))`
  next to the Microsoft factory.

## 3. Map people (administrator)

Only Slack users mapped to a Ruleledger person get access to what they can see in Slack; others never do.

```
python -m ruleledger.admin link-slack --workspace ap --by <your principal ID> --team T… --user U… --principal <person>
python -m ruleledger.admin unlink-slack --workspace ap --by <your principal ID> --team T… --user U…
```

## 4. Connect a channel

1. An owner requests it: `POST /v1/workspaces/<ws>/governance/microsoft-onboarding` with
   `{"provider": "slack-channel", "collection_id": "T…!!C…", "authorized": true}`.
2. A different administrator approves it (the same admin review as Microsoft collections).
3. The administrator activates it, which checks the token belongs to that Slack workspace and can read the channel:
   `RULELEDGER_SLACK_BOT_TOKEN=xoxb-… python -m ruleledger.admin activate-slack --workspace ap --request <request ID>`

## Limits

- Threads are fetched whole (up to 1,000 messages); channels with more than 1,000 members are refused.
- Membership is re-read on every refresh, so someone who leaves the channel loses access to its threads.
- Files shared in the channel (PDF, Word, Excel, PowerPoint, CSV, PNG, JPEG, TIFF) are read as sources of their own, with
  the channel's members as readers, while they stay shared there. Other file types are skipped. A file added later in a
  reply after Ruleledger first read that thread is not picked up yet (the thread still names it); share it to the
  channel to have it read.
- Files and images in Slack are not read yet.
- Not yet tested against a real Slack workspace.
