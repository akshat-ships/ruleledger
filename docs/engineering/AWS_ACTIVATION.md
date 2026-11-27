# AWS staging activation (not yet authorized)

The release image, private task definitions and lane-specific workload identity are prepared. No AWS resources are created by repository checks. This is a staging design, not an enterprise production SLA or a customer-data authorization.

## Execution order

1. Confirm the dedicated account, credits, expiry, eligible services, region, supported direct Bedrock model IDs, actual model prices, service quotas and gross/net budget alerts. Quote RDS, Fargate, six interface endpoints across two AZs, storage, logs and any ingress separately; credits are not a spending cap. Review secure Terraform state storage and restricted operator access before the first apply.
2. Review and apply foundation only with explicit `deployment_approved=true`, leaving database and runtime disabled until their individual cost reviews. Build the reviewed commit using `infrastructure/Dockerfile.aws` for linux/amd64, inspect dependency/image scan results, push to the immutable ECR repository, record the digest and release manifest. No AWS credentials in GitHub; configure an approved short-lived identity before enabling any publishing workflow.
3. Enable RDS only after approval. Confirm the chosen RDS PostgreSQL 16 minor version supports `vector` and `btree_gist`. Prepare four distinct Secrets Manager secrets outside Terraform using service-managed encryption, with actual endpoint and public RDS trust bundle. Never put their values in tfvars, Terraform state, CI logs or Git.
4. Enable runtime with image digest, organization, exact secret ARNs and approved per-worker model IDs. Leave `start_services=false`. Review every endpoint and task role policy. Run the migration task manually in the returned private subnets/security group. Check exit status and CloudWatch logs. The migration runner serializes releases and refuses changed history or an untracked existing database. Take a recoverable snapshot before subsequent releases.
5. **Blocking before service activation:** provision and verify separate restricted PostgreSQL login roles (`rl_api_read`, `rl_api_answer`, `rl_governance`, `rl_ingestion`, `rl_answer`), grants and tenant-scoped RLS; initialize the approved organization, workspaces, identity bindings, authority policies and inference budgets. The synthetic staging role bootstrap is not a production provisioner. No demo role, token or seed is allowed. Verify cross-tenant and ACL denials from each actual role. Establish approved private HTTPS ingress and identity-provider signing-key ownership/rotation; the current infrastructure intentionally does not expose the API or implement enterprise SSO enrollment. Validate model pricing and allowed routes against the task IAM model sets. Record migration, backup/restore and readiness evidence before changing `runtime_readiness_approved` or `start_services`.
6. Start services only with explicit readiness approval, inspect task health and alarms, validate authenticated synthetic requests from the authorized network path, exercise refusal/approval/versioned evidence workflows, run model quality and cost evaluation, and record latency and error rates. No confidential customer data until contractual and security approval. The Microsoft connector is intentionally absent from live services until a consented token broker, outbound network path and tenant ACL validation are implemented and tested.

## Runtime secret schema

Each lane receives only its secret JSON as `RULELEDGER_RUNTIME_SECRET` through ECS. Common keys: `organization_id`, `database_host`, `rds_ca_pem` (trusted regional RDS CA), `passwords` (mapping below). Host, organization, and worker policy identity must match deployment settings. Database and login names are fixed; connections require TLS hostname verification and do not accept arbitrary DSNs. API also needs `issuer`, `audience`, `public_key` (verified RS256 public key). Workers require `bedrock_policy` using the structure in `infrastructure/aws-staging/bedrock-policy.example.json`, with current prices and exact role name `ruleledger-staging-ingestion-task` or `ruleledger-staging-answer-task`. The example values are not approved live prices. Use Secrets Manager's payload size limit when selecting the regional certificate chain.

| Lane | Password keys | Purpose |
|---|---|---|
| API | `read`, `answer`, `governance` | Separate database identities for the three API boundaries |
| Ingestion | `ingestion` | Parsing, extraction, versioned evidence |
| Answer | `answer` | Answer worker, independently restricted from API requester |
| Migration | `migration` | `staging_admin` only, manual task; never a service |

Secrets are injected at launch; rotate credentials and replace affected tasks together after validation. Do not expose environment or enable ECS Exec. Private endpoints and task roles are separate from the permissions held by the ECS execution agent. The migration task does not automatically run on service deployment.

## Stop and rollback

Set `start_services=false` and apply an approved reviewed plan to stop processing. For an application rollback select the previous verified image digest and compatible secret schema; ECS deployment circuit breaker handles failed task starts. Database changes are not automatically reversed: investigate and use an approved forward fix or tested snapshot recovery. Disabling services does not remove the recurring RDS or interface endpoint costs. Review those independently; never destroy evidence or delete the database merely to reduce cost.
