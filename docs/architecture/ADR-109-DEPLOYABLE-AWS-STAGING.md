# ADR-109 — A deployable AWS staging: every API role, the web app, and upload screening

M33.

**Context.** A pre-deploy review found the code ready, but checking the AWS wiring itself showed that a perfect
activation would still have produced the wrong product: the AWS image served the superseded `frontend/` prototype,
and `web/` (the real app, with Microsoft sign-in) had no deployment path; the AWS API connected only the read, answer
and governance roles, so uploads, the Administration page and SCIM did not exist there and sign-in was pinned-key
only; and there was no screening service, so an upload could never leave quarantine. The activation checklist listed
five database roles where the code uses nine.

**Decision.**

- *API.* `aws_runtime.api_settings` builds the API from its secret: the three core roles, and `release`,
  `administration` and `scim` only when their passwords are present (a missing role turns its feature off; nothing
  borrows another role). Entra sign-in when `entra_tenant_id` is set. The API no longer serves static files.
- *Web.* `web/` builds as a standalone Next.js server (`infrastructure/Dockerfile.web`), runs as the `web` lane in the
  same private subnets, and is the internal load balancer's default; the API's own paths (`/v1`, `/health`, `/scim`,
  `/teams`, `/slack`, `/inbound-email`, `/.well-known`) go to the API. The web server reaches the API through that
  load balancer. Settings come from the web lane's secret, one key per setting.
- *Screening.* `aws_runtime.run_screening` runs the queue as `rl_screening` beside a ClamAV daemon in the same task
  (`infrastructure/Dockerfile.clamav`). The scanner accepts a Unix socket or `127.0.0.1:<port>` only, so the two
  containers share loopback and nothing leaves the host. The scanner refuses signatures older than 48 hours, so
  freshclam updates through a NAT gateway that exists only with `enable_upload_screening`; only the screening task's
  security group allows egress, HTTPS only. Screening jobs now renew their lease like parse jobs (ADR-104), because
  fetching a large file before ClamAV's own 30 s deadline can exceed one lease.
- *Answers* cite an upload by the uploader's title; the worker may read only that column and the keys.
- CI builds and probes all three images.

**Rejected.** Vercel for the web app (needs the API exposed publicly). Signatures baked into the image (stale after 48
hours under the scanner's own rule). A shared socket volume (root-owned on Fargate while clamd drops privileges).
Relaxing the 48-hour rule.

**Consequences.** Not deployed or validated against AWS here: Terraform could not be installed in the build
environment (files parse; CI runs `validate` and the contract tests), and Docker images are built only in CI. Uploads
stay in the database in staging. Inbound email and the newer connectors are still not wired on AWS.
