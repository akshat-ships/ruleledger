# Moving staging from us-east-1 to Mumbai (ap-south-1)

Decided 16 Dec 2026 (ADR-116). Not yet run: check every plan before you apply it. Staging holds synthetic data and
your test tenant's directory only; nothing in us-east-1 needs keeping.

Why this order: the bootstrap's GitHub sign-in provider, its two roles and the DNS zone are account-wide with fixed
names, so a second bootstrap cannot run beside the first. The roles and zone are kept and moved over; the old
region's staging is removed first.

Every command runs on your Mac with your own credentials: `export AWS_PROFILE=ruleledger-tf` and
`aws login --profile ruleledger` if your session expired.

## A. Prepare (nothing is deleted)

1. **Bedrock in Mumbai.** AWS console → Asia Pacific (Mumbai) → Bedrock → Model access: request Titan Text
   Embeddings V2 and the Claude models of the India profile. Bedrock → Cross-region inference: note the exact `in.`
   profile IDs. Add a reply to the open support case: you now need Bedrock in `ap-south-1`.
2. **Worker policies.** In `~/private/bedrock-ingestion.json` and `~/private/bedrock-answer.json`, change the model
   IDs to the `in.` IDs (see `infrastructure/aws-staging/bedrock-policy.ap-south-1.example.json`), set Mumbai prices
   from the Bedrock pricing page, and a new `price_valid_until`.
3. **Entra secrets.** You will type both client secrets again (Ruleledger Web, Ruleledger API). If you no longer have
   them, create new ones now and keep them in your password manager.
4. **Staging config.** In `~/private/staging-config.json`: `"region": "ap-south-1"`,
   `"availability_zones": ["ap-south-1a", "ap-south-1b"]`. The certificate ARN changes in step C.

## B. Remove us-east-1 staging (irreversible)

5. GitHub → Actions → **Close staging window** → Run. Wait for it to finish.
6. Let the database be deleted (it keeps a final snapshot, deleted in step F):
   ```
   export AWS_REGION=us-east-1
   aws rds modify-db-instance --db-instance-identifier ruleledger-staging --no-deletion-protection --apply-immediately
   ```
7. Empty what Terraform refuses to delete while it holds anything:
   ```
   for r in ruleledger-staging ruleledger-staging-web ruleledger-staging-clamav; do
     aws ecr delete-repository --repository-name $r --force; done
   BUCKET=$(aws s3api list-buckets --query "Buckets[?starts_with(Name,'ruleledger-staging-')].Name" --output text)
   echo "$BUCKET"   # must be exactly one name, ruleledger-staging-<account>-…; stop if not
   python3 -c "import boto3,sys; boto3.resource('s3').Bucket(sys.argv[1]).object_versions.delete()" "$BUCKET"
   ```
8. Destroy staging with its own state (bucket name from the GitHub variable `TF_STATE_BUCKET`):
   ```
   cd infrastructure/aws-staging
   jq -c . ~/private/staging.tfvars.json > staging.auto.tfvars.json   # the us-east-1 values, before you regenerate them
   terraform init -reconfigure -backend-config="bucket=<TF_STATE_BUCKET>" -backend-config="key=staging/terraform.tfstate" \
     -backend-config="region=us-east-1" -backend-config="use_lockfile=true" -backend-config="encrypt=true"
   terraform plan -destroy        # read it: only ruleledger-staging resources in us-east-1
   terraform destroy
   rm staging.auto.tfvars.json
   ```
9. Delete the lane secrets the helper wrote:
   ```
   for s in $(aws secretsmanager list-secrets --query "SecretList[?starts_with(Name,'ruleledger-staging/')].Name" --output text); do
     aws secretsmanager delete-secret --secret-id "$s" --force-delete-without-recovery; done
   ```

## C. Bootstrap in Mumbai

10. ```
    cd infrastructure/aws-bootstrap
    terraform plan -var account_id=<12 digits> -var region=ap-south-1 -var staging_hostname=staging.nekora.app
    ```
    **Check the plan before applying.** Expected: a new state bucket `ruleledger-tfstate-<account>-ap-south-1`, a
    new certificate and its validation record, and updated policies on the two GitHub roles (the region condition).
    The DNS zone, the GitHub sign-in provider and the two roles must show **no change**: then your DNS provider's NS
    records stay as they are. The old state bucket will show as replaced; Terraform cannot delete it while it holds
    files, so first tell Terraform to forget it (it stays in us-east-1 until step F):
    ```
    terraform state rm aws_s3_bucket.state aws_s3_bucket_versioning.state \
      aws_s3_bucket_server_side_encryption_configuration.state aws_s3_bucket_public_access_block.state aws_s3_bucket_policy.state_tls
    terraform plan -var account_id=<12 digits> -var region=ap-south-1 -var staging_hostname=staging.nekora.app
    ```
    If the plan wants to replace or destroy the zone, the provider or a role, stop and send the plan output (no
    secrets in it). Otherwise `terraform apply` with the same variables. Note the outputs.

## D. Point GitHub and the secrets at Mumbai

11. GitHub → Settings → Secrets and variables → Actions → Variables: `AWS_REGION` = `ap-south-1`, `TF_STATE_BUCKET`
    = the new `state_bucket` output; `AWS_DEPLOY_ROLE_ARN` and `AWS_CLOSE_ROLE_ARN` from the outputs (unchanged names).
12. In `~/private/staging-config.json` set `certificate_arn` to the new output (`arn:aws:acm:ap-south-1:…`) and
    `dns_zone_id` to the output (unchanged if the zone was kept).
13. Actions → **Open staging window** with **foundation_only** ticked. It creates the Mumbai network, database and
    image repositories.
14. Run the secrets helper (both Entra secrets, Web first), then update `STAGING_TFVARS_JSON`:
    ```
    PYTHONPATH=backend/src python ops/aws/staging_secrets.py --config ~/private/staging-config.json --out ~/private/staging.tfvars.json
    jq -c . ~/private/staging.tfvars.json | pbcopy
    ```
15. Actions → **Open staging window** as usual. Sign in, Administration → Directory → **Sync now**.

## E. Check

16. `https://staging.nekora.app` signs in and Directory syncs. In the AWS console, check the services run in Asia
    Pacific (Mumbai). Once Bedrock access is granted, ask one question and check the AI call succeeds (CloudWatch
    logs, Mumbai: `/ruleledger/staging/answer`).

## F. Clean up us-east-1 leftovers (after E works)

17. ```
    export AWS_REGION=us-east-1
    aws rds delete-db-snapshot --db-snapshot-identifier ruleledger-staging-final
    OLD=ruleledger-tfstate-<account>-us-east-1
    python3 -c "import boto3,sys; boto3.resource('s3').Bucket(sys.argv[1]).object_versions.delete()" "$OLD"
    aws s3api delete-bucket --bucket "$OLD"
    ```
    ACM → us-east-1: delete the old `staging.nekora.app` certificate (free, but keep the account tidy).
