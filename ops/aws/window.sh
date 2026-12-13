#!/usr/bin/env bash
# Open, test and close a staging window (ADR-111). The GitHub workflows call this; you can run it from your Mac with
# your own AWS credentials and the same variables exported (for example `ops/aws/window.sh close` if GitHub is down).
#
#   window.sh foundation                 network, database, repositories only (first run)
#   window.sh images                     build and push the images for this commit (skips ones already pushed)
#   window.sh expiry HOURS               prints the closing time HOURS from now (1-12)
#   window.sh up EXPIRES CIDRS START     runtime on until EXPIRES, reachable from CIDRS (JSON list); START=true starts services
#   window.sh migrate                    migrations, first tenant, roles, role proof; evidence in $WORK
#   window.sh wait                       until every service is stable
#   window.sh smoke                      the post-deploy checks (ops/aws/smoke.py)
#   window.sh close                      runtime off, database stopped; then proves nothing billable is left
#   window.sh guard                      close if the window's time has passed; stop a database running with no window (hourly)
#
# Needs: AWS_REGION, TF_STATE_BUCKET, STAGING_TFVARS_JSON (non-secret, from ops/aws/staging_secrets.py),
# STAGING_WORKSPACE_ID; terraform, aws, jq, docker (images only), python3 (smoke only).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TF_DIR="$ROOT/infrastructure/aws-staging"
WORK="${WORK:-$ROOT/.window}"
DB=ruleledger-staging
mkdir -p "$WORK"

tf() { terraform -chdir="$TF_DIR" "$@"; }
need() { for name in "$@"; do [ -n "${!name:-}" ] || { echo "Set $name" >&2; exit 2; }; done; }
setting() { jq -r "$1" "$TF_DIR/staging.auto.tfvars.json"; }
log() { echo "::notice::$*" 2>/dev/null || echo "$*"; }

init() {
  need AWS_REGION TF_STATE_BUCKET STAGING_TFVARS_JSON
  printf '%s' "$STAGING_TFVARS_JSON" | jq 'if type == "object" then . else error("STAGING_TFVARS_JSON must be a JSON object") end' \
    > "$TF_DIR/staging.auto.tfvars.json"
  tf init -input=false -reconfigure \
    -backend-config="bucket=$TF_STATE_BUCKET" -backend-config="key=staging/terraform.tfstate" \
    -backend-config="region=$AWS_REGION" -backend-config="use_lockfile=true" -backend-config="encrypt=true" >/dev/null
}

# Per-run settings override staging.auto.tfvars.json (files load in name order; "window" sorts after "staging").
window_vars() { jq -n "$@" > "$TF_DIR/window.auto.tfvars.json"; }
apply() { tf apply -input=false -auto-approve -no-color; }

closed_vars() {
  window_vars '{enable_runtime: false, enable_private_ingress: false, enable_upload_screening: false, start_services: false,
                public_ingress_cidrs: [], window_expires_at: ""}'
}

database_status() {
  aws rds describe-db-instances --db-instance-identifier "$DB" --query 'DBInstances[0].DBInstanceStatus' --output text 2>/dev/null || echo missing
}

database_up() {
  for _ in $(seq 1 60); do
    case "$(database_status)" in
      available) return 0 ;;
      stopped) aws rds start-db-instance --db-instance-identifier "$DB" >/dev/null; log "Starting the database" ;;
      missing) echo "No staging database; run foundation first" >&2; return 1 ;;
    esac
    sleep 30
  done
  echo "Database did not become available" >&2; return 1
}

# Stopped is the only state that costs nothing by the hour; RDS can stop only an available instance, so wait for one.
database_stop() {
  for _ in $(seq 1 40); do
    case "$(database_status)" in
      stopped|missing) return 0 ;;
      available) aws rds stop-db-instance --db-instance-identifier "$DB" >/dev/null; log "Stopping the database"; return 0 ;;
      stopping) return 0 ;;
    esac
    sleep 30
  done
  echo "::warning::The database did not become stoppable; stop it in the RDS console" >&2; return 1
}

foundation() {
  init; closed_vars; apply
  log "Foundation ready. Database host: $(tf output -raw database_host)"
  database_stop
}

images() {
  need STAGING_WORKSPACE_ID
  init
  local account registry tag
  account="$(aws sts get-caller-identity --query Account --output text)"
  registry="$account.dkr.ecr.$AWS_REGION.amazonaws.com"
  tag="$(git -C "$ROOT" rev-parse HEAD)"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$registry" >/dev/null
  push() {  # repository dockerfile tag [build args...]; prints the image digest
    local repo="$1" file="$2" image_tag="$3"; shift 3
    if ! aws ecr describe-images --repository-name "$repo" --image-ids "imageTag=$image_tag" >/dev/null 2>&1; then
      docker build --platform linux/amd64 -f "$ROOT/$file" "$@" -t "$registry/$repo:$image_tag" "$ROOT" >&2
      docker push "$registry/$repo:$image_tag" >&2
    fi
    aws ecr describe-images --repository-name "$repo" --image-ids "imageTag=$image_tag" --query 'imageDetails[0].imageDigest' --output text
  }
  local app web clamav=""
  app="$(push ruleledger-staging infrastructure/Dockerfile.aws "$tag")"
  web="$(push ruleledger-staging-web infrastructure/Dockerfile.web "$tag-$STAGING_WORKSPACE_ID" --build-arg "NEXT_PUBLIC_WORKSPACE_ID=$STAGING_WORKSPACE_ID")"
  if [ "$(setting '.enable_upload_screening // false')" = true ]; then
    clamav="$(push ruleledger-staging-clamav infrastructure/Dockerfile.clamav "$tag")"
  fi
  jq -n --arg app "$app" --arg web "$web" --arg clamav "$clamav" \
    '{image_digest: $app, web_image_digest: $web, clamav_image_digest: $clamav}' > "$WORK/digests.json"
  log "Images: $(jq -c . "$WORK/digests.json")"
}

expiry() {
  [[ "${1:-}" =~ ^([1-9]|1[0-2])$ ]] || { echo "Hours must be 1-12" >&2; exit 2; }
  jq -nr --argjson hours "$1" 'now + $hours * 3600 | floor | todateiso8601'
}

up() {
  local expires="$1" cidrs="$2" start="$3"
  jq -en --arg e "$expires" '$e | fromdateiso8601 > now' >/dev/null || { echo "EXPIRES must be a future UTC time" >&2; exit 2; }
  init; database_up
  # shellcheck disable=SC2016  # $d, $cidrs... are jq variables
  window_vars --argjson cidrs "$cidrs" --arg expires "$expires" --argjson start "$start" --slurpfile d "$WORK/digests.json" \
    '$d[0] + {enable_runtime: true, enable_private_ingress: true, public_ingress_cidrs: $cidrs, start_services: $start,
              window_expires_at: $expires} | if .clamav_image_digest == "" then del(.clamav_image_digest) else . end'
  apply
}

migrate() {
  init
  local task subnets group arn id code
  task="$(tf output -json runtime_task_definitions | jq -r .migration)"
  subnets="$(tf output -json private_subnets | jq -c .)"
  group="$(tf output -raw runtime_security_group)"
  arn="$(aws ecs run-task --cluster ruleledger-staging --task-definition "$task" --launch-type FARGATE \
    --network-configuration "$(jq -cn --argjson s "$subnets" --arg g "$group" \
      '{awsvpcConfiguration: {subnets: $s, securityGroups: [$g], assignPublicIp: "DISABLED"}}')" \
    --query 'tasks[0].taskArn' --output text)"
  log "Migration task started"
  aws ecs wait tasks-stopped --cluster ruleledger-staging --tasks "$arn"
  code="$(aws ecs describe-tasks --cluster ruleledger-staging --tasks "$arn" --query 'tasks[0].containers[0].exitCode' --output text)"
  id="${arn##*/}"
  aws logs get-log-events --log-group-name "$(tf output -raw migration_log_group)" --log-stream-name "migration/migration/$id" \
    --query 'events[].message' --output json | jq -r '.[]' > "$WORK/migration.log" || true
  grep -h '"tenant_created"' "$WORK/migration.log" | tail -1 > "$WORK/migration-evidence.json" || true
  if [ "$code" != 0 ]; then
    echo "Migration failed (exit $code). Last lines:" >&2; tail -20 "$WORK/migration.log" >&2
    aws ecs describe-tasks --cluster ruleledger-staging --tasks "$arn" \
      --query 'tasks[0].{stopped:stoppedReason,container:containers[0].reason}' --output json >&2 || true
    exit 1
  fi
  log "Migrated; roles verified: $(jq -c '[.roles[] | .role]' "$WORK/migration-evidence.json")"
}

wait_services() {
  init
  local names
  names="$(tf output -json service_names | jq -r '.[]' | tr '\n' ' ')"
  # shellcheck disable=SC2086
  aws ecs wait services-stable --cluster ruleledger-staging --services $names
  log "Services stable: $names"
}

smoke() {
  need STAGING_WORKSPACE_ID
  init
  python3 "$ROOT/ops/aws/smoke.py" --host "$(setting .public_hostname)" --connect "$(tf output -raw load_balancer_dns_name)" \
    --workspace "$STAGING_WORKSPACE_ID"
}

close() {
  init; closed_vars; apply
  database_stop || true
  # Prove nothing billable by the hour is left (the database, if stopping, bills storage only).
  local left=0 count
  for check in \
    "ec2 describe-nat-gateways --filter Name=state,Values=pending,available --query length(NatGateways)" \
    "ec2 describe-vpc-endpoints --filters Name=vpc-endpoint-type,Values=Interface --query length(VpcEndpoints)" \
    "elbv2 describe-load-balancers --query length(LoadBalancers)" \
    "ecs list-tasks --cluster ruleledger-staging --query length(taskArns)"; do
    # shellcheck disable=SC2086
    count="$(aws $check --output text)"
    [ "$count" = 0 ] || { echo "Still present: $check -> $count" >&2; left=1; }
  done
  [ "$left" = 0 ] && log "Closed: no NAT gateway, endpoint, load balancer or task is running"
  return "$left"
}

guard() {
  local expires
  expires="$(aws ecs describe-clusters --clusters ruleledger-staging --include TAGS \
    --query "clusters[0].tags[?key=='WindowExpiresAt'].value | [0]" --output text 2>/dev/null || echo None)"
  if [ "$expires" = None ] || [ -z "$expires" ]; then
    # AWS restarts a stopped database after 7 days; with no window open it should not be running. (The open workflow
    # shares this workflow's concurrency group, so this never runs while a window is being opened.)
    if [ "$(database_status)" = available ]; then log "No window open, but the database was running"; database_stop; fi
    echo "No window open"; return 0
  fi
  if jq -en --arg e "$expires" '$e | fromdateiso8601 > now' >/dev/null; then echo "Window open until $expires"; return 0; fi
  log "Window expired at $expires; closing"
  close
}

case "${1:-}" in
  foundation) foundation ;;
  images) images ;;
  expiry) shift; expiry "$@" ;;
  up) shift; up "$@" ;;
  migrate) migrate ;;
  wait) wait_services ;;
  smoke) smoke ;;
  close) close ;;
  guard) guard ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
