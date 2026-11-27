# Ruleledger AWS cost control and startup credit plan

Status: pre-provisioning, November 2026. No AWS account access, resources or spending authorized by this plan. Existing financial-model values are illustrative assumptions rather than actual regional quotes.

## Account and credits

1. Finalize the startup account and confirm available credit amount, expiry and eligible service categories in Billing. Do not assume pending credits or all charges are covered.
2. Use a dedicated staging account (not the legacy environment or shared payer account); select region based on customer data residency, Bedrock model availability, quotas and price.
3. Set two monthly alert thresholds: gross pre-credit and net post-credit, plus a separate requested founder cash ceiling. Example for discussion only: USD 150 gross, USD 25 net; replace after a regional estimate. Both are notifications, not a hard spend cap. AWS billing/alerts can lag.
4. Enable Cost Explorer, cost allocation tags where supported, billing anomaly monitoring and weekly spend review before deploying compute. Review bulk-ingestion cost separately from steady-state. Keep credit expiry and eligible consumption in the founder's monthly runway review. Do not count credits as recurring gross margin.

## Deployment cost gates

| Stage | Resources | Approval gate |
|---|---|---|
| Local/CI | Synthetic containers and fixtures | No AWS usage |
| AWS foundation | Budgets, isolated VPC, ECR, ECS cluster, S3 and log groups | Account and budget approved; no running tasks or RDS |
| Synthetic AWS staging | Temporary bounded Fargate tasks, private RDS, image pull/read paths, TLS access, metadata-only logs | Itemized regional quote, time window, state and recovery reviewed |
| Pilot | Bedrock, approved connector egress, real identity, controlled evidence storage | Contract/data rights, actual workload and safety acceptance |

## Itemized estimate worksheet

Obtain prices from the AWS Pricing Calculator for the selected region and quote date. Compute monthly total with the following quantities, not a generic headline price:

| Cost driver | Calculation / control |
|---|---|
| Fargate | vCPU-hours × rate + GiB-hours × rate; use scheduled staging and bounded task counts |
| RDS | instance-hours × rate + allocated storage + backups/snapshots; single-AZ only for non-customer staging |
| Network | NAT hours + GB processed, or endpoint hours per AZ + data, plus load balancing/TLS and transfer; compare before enabling |
| S3 | retained GB-month + requests + transfer; retention and versions included |
| Bedrock | per-stage input/output tokens × approved model rates, embedding usage, retries; application reserves budget before each call |
| ECR, CloudWatch, secrets, KMS | stored image GB, log ingest and retention, metrics, secret/key charges and requests |
| Contingency | add 20% planning reserve plus separate taxation/support uncertainty |

Do not leave paid infrastructure running merely to use credits. Staging starts with no NAT or interface endpoints, no active ECS service, and RDS disabled. Network connectivity for private workloads must be added and priced explicitly; private ECS tasks need ECR/S3 image pull, logs, Secrets Manager and Bedrock connectivity. Connector egress to approved Microsoft endpoints is a separate controlled cost. Never replace isolation with unrestricted public ingress to save money.

## Monitoring and response

- 50% actual: inspect top services and planned remaining test runs.
- 80% actual or unexpected forecast: suspend new bulk imports, review task counts and AI reservations, postpone nonessential experiments.
- 100% actual/forecast: stop new discretionary compute and inference via an approved operational action, preserve evidence/backups, investigate billing lag. No automatic deletion or production downtime.
- Alert settings and credit applicability must be verified in the actual account. Application inference limits complement, not replace, account-level budget alerts. A provider quota or budget is not necessarily a total monetary cap.

Official references: https://aws.amazon.com/aws-startups/learn/applying-for-aws-activate-credits-a-step-by-step-guide/ ; https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html ; https://docs.aws.amazon.com/vpc/latest/userguide/nat-gateway-pricing.html ; https://calculator.aws/ .
