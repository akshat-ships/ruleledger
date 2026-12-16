# AWS staging pipeline: test windows

Everything runs in Asia Pacific (Mumbai), `ap-south-1` (decided 16 Dec 2026). To move an existing us-east-1 setup, follow
`docs/operations/MOVE_TO_MUMBAI.md`.

A staging window is the whole product running on AWS for a few hours, reachable only from the IP addresses you
list, then torn down. Two GitHub workflows run it (ADR-111):

- **Open staging window** (you approve each run): builds this commit's images, turns the runtime on, runs the
  migration task (migrations, first tenant, database roles provisioned *and proved*), starts the services and
  smoke-tests them.
- **Close staging window**: turns the runtime off and stops the database. Run it by hand when you finish; it also
  runs hourly and closes any window whose time has passed, so a forgotten window costs at most its chosen hours
  plus one.

`ops/aws/window.sh` does the work for both; from your Mac, with your own AWS credentials and the same variables
exported, `ops/aws/window.sh close` closes a window if GitHub is unavailable.

## What it costs

Approximate us-east-1 rates; Mumbai prices differ slightly, so verify in the AWS pricing calculator, and check that your credits cover each service,
Bedrock models included (credits sometimes exclude Marketplace products).

| While a window is open (per hour) | |
|---|---|
| 6 interface endpoints × 2 zones | ≈ $0.12 |
| Containers (API, web, two workers, screening) | ≈ $0.12 |
| NAT gateway (Microsoft sign-in, virus-signature updates) | ≈ $0.045 + data |
| Load balancer + public IPv4 addresses | ≈ $0.03 + usage |
| Database (db.t4g.micro) | ≈ $0.02 (my estimate; not verified) |
| **Total** | **≈ $0.35 an hour → about $8.50 for 24 hours** |

Between windows: database storage, the DNS zone, secrets, logs and image storage, a few dollars a month (estimates,
not verified). Model calls are extra and capped by the tenant's monthly budget (`monthly_budget_usd`). Set the
account budget alarms (`gross_monthly_budget_usd`) low, e.g. 60.

The hourly close check uses about a minute of GitHub Actions time per hour; on a private repository that is
roughly a third of the free monthly minutes.

## One-time setup

Do these once, in order. Steps marked *(you)* need your accounts; nothing secret ever goes into GitHub or a chat.

### 1. Microsoft Entra *(you)*

Follow `docs/operations/IDENTITY_SETUP.md` section 1: an API app registration exposing `access_as_user` (v2
tokens) and a web app registration with redirect URI `https://<your staging name>/api/auth/callback/azure-ad`,
API permission for that scope and admin consent, plus a client secret. Note the tenant ID, both client IDs, and
**your own Object ID** (Entra → Users → you): you become the first owner.

### 2. Bedrock model access *(you)*

In the AWS console, Asia Pacific (Mumbai) → Bedrock → Model access: enable Amazon Titan Text Embeddings V2 and the
Claude models in your worker policies (the example uses Claude Haiku 4.5 and Sonnet 5 through the `in.` inference
profiles, which keep processing in Mumbai and Hyderabad; in India the workers refuse `apac.` and `global.` profiles,
ADR-116). Check the exact profile IDs in the console (Bedrock → Cross-region inference) before you copy them.
Copy `infrastructure/aws-staging/bedrock-policy.ap-south-1.example.json` twice (ingestion and answer),
outside the repository, and fill in **current** prices in nanodollars per token ($3 per million tokens = 3000)
and a `price_valid_until` date; the workers refuse to run once that date passes. The helper fills in the account,
region, organization and role name.

### 3. Bootstrap *(you, from your Mac)*

```
cd infrastructure/aws-bootstrap
terraform init
terraform apply -var account_id=<12 digits> -var region=ap-south-1 -var staging_hostname=staging.<your domain>
```

While it waits on the certificate, add the four `name_servers` it prints as **NS records for
`staging.<your domain>`** at your DNS provider. The apply finishes when the certificate is issued. Keep this
folder's `terraform.tfstate` safe (it is small; everything in it can be re-imported).

### 4. GitHub *(you)*

Settings → Environments:
- `staging`: required reviewer **you**; deployment branches: `main` only.
- `staging-close`: no reviewer; deployment branches: `main` only.

Settings → Secrets and variables → Actions → **Variables** (none of these is secret):

| Variable | Value |
|---|---|
| `AWS_REGION` | `ap-south-1` |
| `TF_STATE_BUCKET` | bootstrap output `state_bucket` |
| `AWS_DEPLOY_ROLE_ARN` | bootstrap output `deployer_role_arn` |
| `AWS_CLOSE_ROLE_ARN` | bootstrap output `closer_role_arn` |
| `STAGING_WORKSPACE_ID` | your workspace ID, e.g. `ap` |
| `STAGING_TFVARS_JSON` | for now: `{"account_id":"…","region":"ap-south-1","availability_zones":["ap-south-1a","ap-south-1b"],"billing_alert_email":"…","gross_monthly_budget_usd":60,"net_monthly_budget_usd":20,"deployment_approved":true,"enable_database":true}` |

### 5. Foundation

Actions → **Open staging window** → Run workflow with **foundation_only** ticked (the IP field can be anything).
Approve it. It creates the network, database and image repositories; nothing billed by the hour.

### 6. Secrets *(you, from your Mac)*

Copy `ops/aws/staging-config.example.json` outside the repository and fill it in (bootstrap outputs, Entra IDs,
your Object ID, the two worker policy paths). Then:

```
PYTHONPATH=backend/src python ops/aws/staging_secrets.py --config ~/private/staging-config.json --out ~/private/staging.tfvars.json
```

It asks for the web app's client secret (not shown), generates every password, writes one secret per lane and
prints nothing secret. Paste the contents of `staging.tfvars.json` into the `STAGING_TFVARS_JSON` variable.
Re-run it whenever you change the config; every password is replaced, which is safe because each window
re-provisions the database roles before any service starts.

## Each window

1. Actions → **Open staging window**: hours (default 4), your public IP address(es). Approve.
2. About 20–30 minutes later the run summary shows the address. Open it from a listed address and sign in.
3. Work through the live-test checklist below.
4. Actions → **Close staging window** when you are done (or let it close itself).

A green run means: migrations applied, the first tenant exists, every database role exists with exactly its grants
and was proved by logging in as it (evidence artifact `staging-window-evidence`), every service is stable, and
the smoke test passed (API alive and reaching the database as its restricted role, unauthenticated and forged
requests refused, sign-in page over HTTPS with HSTS, nothing but HTTPS listening).

## Live-test checklist

Record what you see; a screenshot per item is enough evidence.

**Access and identity**
- [ ] From a listed address the sign-in page loads; from a phone on mobile data (not listed) the site does not
  load at all.
- [ ] You sign in with your Microsoft account and land in the workspace as owner; Administration is visible.
- [ ] A Microsoft account from another tenant is refused.
- [ ] Sign out works; the back button does not show workspace pages afterwards.

**Sources and governance**
- [ ] Upload one SOP (.docx) on Sources: it is quarantined, then released by screening within a few minutes.
- [ ] Extraction produces proposals in Review; approve one, correct one, reject one.
- [ ] Publish: the change appears on Changes with its source passage.

**Answers**
- [ ] Ask a question the SOP answers: the answer cites the exact passage.
- [ ] Ask one "as of" an earlier date and one the SOP does not cover: the second shows the not-covered card and
  routes to a named role.
- [ ] Mark one answer "not right"; Insights → Answers counts it.

**After the window**
- [ ] Close it; the close run ends with "no NAT gateway, endpoint, load balancer or task is running".
- [ ] Billing → Bills the next day: the charges match the hours you were open.

## When something fails

- **Migration step failed:** the run prints the task's last log lines; the full log is in CloudWatch
  `/ruleledger/staging/migration`. Fix forward and open a new window; migrations are recorded, so a re-run applies
  only what is missing.
- **Smoke test failed:** the run says which check; service logs are in `/ruleledger/staging/<lane>`.
- **The name does not resolve right after opening:** a resolver may remember the name as missing for up to 15
  minutes from the last closed window; wait, or open it from another network.
- **Bedrock `AccessDeniedException`:** model access not enabled in step 2, or a model ID not in the worker policy.
- A failed open leaves whatever started running until the window's time; run **Close staging window** at once.

## Not covered by a window

Teams and Slack messages, inbound email and SCIM provisioning need Microsoft's, Slack's or a mail service's servers
to reach the API, which an IP-locked window refuses; they need their own reviewed ingress. The admin commands
(`python -m ruleledger.admin …`) need a path into the private database and are not wired to the pipeline yet.
