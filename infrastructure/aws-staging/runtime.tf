variable "enable_runtime" {
  type    = bool
  default = false
}
variable "start_services" {
  type    = bool
  default = false
}
variable "runtime_readiness_approved" {
  type        = bool
  default     = false
  description = "Confirm migration, restricted database roles, authorized identity, inference budgets and private ingress have been independently verified."
}
variable "organization_id" {
  type    = string
  default = ""
}
variable "image_digest" {
  type    = string
  default = ""
}
variable "runtime_secret_arns" {
  type    = map(string)
  default = {}
}
variable "worker_model_ids" {
  type        = map(set(string))
  default     = {}
  description = "Bedrock model IDs per worker lane (the task roles' IAM grants). Empty when model_provider is foundry."
}
variable "model_provider" {
  type        = string
  default     = "bedrock"
  description = "The workers' one model provider (ADR-127): bedrock, or foundry (Claude and embeddings on Microsoft Foundry, US Data Zone Standard only; the workers reach it over HTTPS through the NAT gateway). No fallback between them."
  validation {
    condition     = contains(["bedrock", "foundry"], var.model_provider)
    error_message = "model_provider is bedrock or foundry."
  }
}
variable "enable_private_ingress" {
  type    = bool
  default = false
}
variable "api_certificate_arn" {
  type    = string
  default = ""
}
variable "web_image_digest" {
  type        = string
  default     = ""
  description = "Digest of the web app image (infrastructure/Dockerfile.web) in the web repository."
}
variable "enable_upload_screening" {
  type        = bool
  default     = false
  description = "Screen uploads with ClamAV. Adds a NAT gateway (signature updates) used only by the screening task; separate cost review."
}
variable "public_ingress_cidrs" {
  type        = list(string)
  default     = []
  description = "IPv4 ranges allowed to reach the load balancer from the internet during a test window (at most 10, each /24 or narrower). Empty keeps it internal (ADR-111)."
  validation {
    condition     = length(var.public_ingress_cidrs) <= 10 && alltrue([for c in var.public_ingress_cidrs : can(regex("^([0-9]{1,3}\\.){3}[0-9]{1,3}/(2[4-9]|3[0-2])$", c)) && can(cidrhost(c, 0))])
    error_message = "List at most 10 IPv4 ranges, each /24 or narrower; never 0.0.0.0/0."
  }
}
variable "enable_teams" {
  type        = bool
  default     = false
  description = "Teams bot (ADR-119). In a public window, /teams/messages becomes reachable from anywhere (Microsoft calls it from Azure; every request must carry a valid Bot Framework token) while every other path stays limited to public_ingress_cidrs, and the answer worker may reach Microsoft over HTTPS to send replies and read meeting transcripts. Off keeps workers endpoint-only."
}
variable "public_hostname" {
  type        = string
  default     = ""
  description = "Staging name in the Route 53 zone from infrastructure/aws-bootstrap; pointed at a public window's load balancer."
}
variable "dns_zone_id" {
  type    = string
  default = ""
}
variable "clamav_image_digest" {
  type        = string
  default     = ""
  description = "Digest of the ClamAV image (infrastructure/Dockerfile.clamav) in the clamav repository."
}

locals {
  screening     = var.enable_runtime && var.enable_upload_screening
  runtime_lanes = var.enable_runtime ? toset(concat(["api", "ingestion", "answer", "migration", "web"], local.screening ? ["screening"] : [])) : toset([])
  service_lanes = setsubtract(local.runtime_lanes, toset(["migration"]))
  worker_lanes  = setintersection(local.runtime_lanes, toset(["ingestion", "answer"]))
  # Internet-facing only for the listed ranges of a test window; public subnets also carry screening's NAT (ADR-111).
  public_ingress = var.enable_private_ingress && length(var.public_ingress_cidrs) > 0
  # Teams in a public window (ADR-119): the load balancer accepts HTTPS from anywhere, and its rules, not its security
  # group, keep everything but /teams/messages to the listed ranges.
  teams_public = local.public_ingress && var.enable_teams
  teams_egress = var.enable_runtime && var.enable_teams
  # Microsoft sign-in needs the web and API tasks to reach login.microsoftonline.com (token exchange, signing keys),
  # so any running window has one NAT gateway; only the egress security groups may use it (ADR-111).
  egress         = var.enable_runtime
  public_subnets = local.egress || local.public_ingress
  # The web server calls the API inside the VPC (ADR-111), so a public load balancer needs no route back in.
  api_internal_url = "http://api.ruleledger.internal:8000"
  # Foundry (ADR-127): the workers call Microsoft over HTTPS instead of Bedrock, so they need the NAT gateway and no
  # Bedrock endpoint or IAM grants.
  foundry        = var.model_provider == "foundry"
  model_egress   = var.enable_runtime && local.foundry
  endpoints     = var.enable_runtime ? toset(concat(["ecr.api", "ecr.dkr", "logs", "secretsmanager", "sts"], local.foundry ? [] : ["bedrock-runtime"])) : toset([])
  commands = {
    api       = ["python", "-m", "uvicorn", "ruleledger.aws_runtime:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
    ingestion = ["python", "-m", "ruleledger.worker", "--factory", "ruleledger.aws_runtime:build_worker", "--lane", "ingestion"]
    answer    = ["python", "-m", "ruleledger.worker", "--factory", "ruleledger.aws_runtime:build_worker", "--lane", "answer"]
    migration = ["python", "-c", "from ruleledger.aws_runtime import migrate; migrate()"]
    screening = ["python", "-c", "from ruleledger.aws_runtime import run_screening; raise SystemExit(run_screening())"]
  }
  # Task size per lane; ClamAV holds its signatures in memory and briefly twice during an update.
  sizes = { ingestion = ["512", "1024"], screening = ["1024", "4096"] }
  # Web settings come from its own secret, one JSON key each; none are baked into the image (ADR-109).
  web_secret_keys = ["NEXTAUTH_SECRET", "NEXTAUTH_URL", "AZURE_AD_TENANT_ID", "AZURE_AD_CLIENT_ID", "AZURE_AD_CLIENT_SECRET", "RULELEDGER_API_SCOPE", "RULELEDGER_WORKSPACE_ID"]
}

resource "terraform_data" "runtime_gate" {
  lifecycle {
    precondition {
      condition     = !var.start_services || (var.enable_runtime && var.runtime_readiness_approved)
      error_message = "Services require runtime infrastructure."
    }
    precondition {
      condition     = !var.enable_private_ingress || (var.enable_runtime && can(regex("^arn:aws:acm:${var.region}:${var.account_id}:certificate/[0-9a-f-]+$", var.api_certificate_arn)))
      error_message = "Private HTTPS ingress requires runtime and a same-account regional ACM certificate."
    }
    precondition {
      condition = !var.enable_runtime || (var.enable_database && can(regex("^[A-Za-z0-9_-]{1,128}$", var.organization_id)) && can(regex("^sha256:[a-f0-9]{64}$", var.image_digest)))
      error_message = "Runtime requires RDS, explicit organization and immutable image digest."
    }
    precondition {
      condition     = !var.enable_runtime || can(regex("^sha256:[a-f0-9]{64}$", var.web_image_digest))
      error_message = "Runtime requires the web app's immutable image digest."
    }
    precondition {
      condition     = !var.enable_upload_screening || (var.enable_runtime && can(regex("^sha256:[a-f0-9]{64}$", var.clamav_image_digest)))
      error_message = "Upload screening requires runtime and the ClamAV image digest."
    }
    precondition {
      condition = !var.enable_runtime || (toset(keys(var.runtime_secret_arns)) == local.runtime_lanes && length(distinct(values(var.runtime_secret_arns))) == length(local.runtime_lanes) && alltrue([for arn in values(var.runtime_secret_arns) : can(regex("^arn:aws:secretsmanager:${var.region}:${var.account_id}:secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{6}$", arn))]) && (local.foundry ? length(var.worker_model_ids) == 0 : (toset(keys(var.worker_model_ids)) == local.worker_lanes && alltrue([for ids in values(var.worker_model_ids) : length(ids) > 0 && alltrue([for id in ids : can(regex("^((amazon|anthropic|cohere|meta|mistral|ai21|deepseek|openai|qwen)\\.[a-z0-9][a-z0-9.-]*:[0-9]+|(us|eu|apac|jp|in)\\.anthropic\\.[a-z0-9][a-z0-9.-]*(:[0-9]+)?)$", id))])]))))
      error_message = "Supply distinct same-account Secrets Manager ARNs and explicit worker model IDs (none for Foundry)."
    }
  }
  depends_on = [terraform_data.approval]
}

resource "aws_route_table" "runtime" {
  count  = var.enable_runtime ? 1 : 0
  vpc_id = aws_vpc.staging.id
}
resource "aws_route_table_association" "runtime" {
  count          = var.enable_runtime ? 2 : 0
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.runtime[0].id
}
resource "aws_security_group" "endpoints" {
  count  = var.enable_runtime ? 1 : 0
  name   = "${local.name}-endpoints"
  vpc_id = aws_vpc.staging.id
}
resource "aws_vpc_security_group_ingress_rule" "endpoint" {
  count                        = var.enable_runtime ? 1 : 0
  security_group_id            = aws_security_group.endpoints[0].id
  referenced_security_group_id = aws_security_group.app.id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}
resource "aws_vpc_security_group_egress_rule" "endpoint" {
  count                        = var.enable_runtime ? 1 : 0
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.endpoints[0].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}
resource "aws_vpc_endpoint" "runtime" {
  for_each            = local.endpoints
  vpc_id              = aws_vpc.staging.id
  service_name        = "com.amazonaws.${var.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = aws_subnet.private[*].id
  security_group_ids  = [aws_security_group.endpoints[0].id]
  private_dns_enabled = true
  depends_on          = [terraform_data.runtime_gate]
}
resource "aws_vpc_endpoint" "s3" {
  count             = var.enable_runtime ? 1 : 0
  vpc_id            = aws_vpc.staging.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.runtime[0].id]
}
resource "aws_vpc_security_group_egress_rule" "s3" {
  count             = var.enable_runtime ? 1 : 0
  security_group_id = aws_security_group.app.id
  prefix_list_id    = aws_vpc_endpoint.s3[0].prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# Public subnets carry the NAT gateway of a running window and a public window's load balancer (ADR-109, ADR-111); tasks
# never run in them. The NAT route exists for the runtime route table, but only two security groups allow traffic out:
# `identity_egress` (web and API: Microsoft sign-in) and `screening` (ClamAV refuses signatures older than 48 hours, so
# freshclam updates). Both are HTTPS only. The workers, which handle document text and model calls, keep endpoint-only
# egress, except the answer worker when Teams is on (`teams_egress`, ADR-119): it sends Teams replies and reads meeting
# transcripts.
resource "aws_internet_gateway" "public" {
  count  = local.public_subnets ? 1 : 0
  vpc_id = aws_vpc.staging.id
}
resource "aws_subnet" "public" {
  count                   = local.public_subnets ? 2 : 0
  vpc_id                  = aws_vpc.staging.id
  availability_zone       = var.availability_zones[count.index]
  cidr_block              = cidrsubnet(aws_vpc.staging.cidr_block, 8, 200 + count.index)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-public-${count.index + 1}" }
}
resource "aws_route_table" "public" {
  count  = local.public_subnets ? 1 : 0
  vpc_id = aws_vpc.staging.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.public[0].id
  }
}
resource "aws_route_table_association" "public" {
  count          = local.public_subnets ? 2 : 0
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public[0].id
}
resource "aws_eip" "nat" {
  count  = local.egress ? 1 : 0
  domain = "vpc"
}
resource "aws_nat_gateway" "egress" {
  count         = local.egress ? 1 : 0
  allocation_id = aws_eip.nat[0].id
  subnet_id     = aws_subnet.public[0].id
  depends_on    = [aws_internet_gateway.public]
}
resource "aws_route" "egress" {
  count                  = local.egress ? 1 : 0
  route_table_id         = aws_route_table.runtime[0].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.egress[0].id
}
resource "aws_security_group" "identity_egress" {
  count       = local.egress ? 1 : 0
  name        = "${local.name}-identity-egress"
  description = "Microsoft sign-in over HTTPS; web and API tasks only"
  vpc_id      = aws_vpc.staging.id
}
resource "aws_vpc_security_group_egress_rule" "identity_https" {
  count             = local.egress ? 1 : 0
  security_group_id = aws_security_group.identity_egress[0].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_security_group" "teams_egress" {
  count       = local.teams_egress ? 1 : 0
  name        = "${local.name}-teams-egress"
  description = "Microsoft Teams and Graph over HTTPS; answer worker only, when Teams is on (ADR-119)"
  vpc_id      = aws_vpc.staging.id
}
resource "aws_vpc_security_group_egress_rule" "teams_https" {
  count             = local.teams_egress ? 1 : 0
  security_group_id = aws_security_group.teams_egress[0].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_security_group" "model_egress" {
  count       = local.model_egress ? 1 : 0
  name        = "${local.name}-model-egress"
  description = "Microsoft Foundry over HTTPS; ingestion and answer workers only, when model_provider is foundry (ADR-127)"
  vpc_id      = aws_vpc.staging.id
}
resource "aws_vpc_security_group_egress_rule" "model_https" {
  count             = local.model_egress ? 1 : 0
  security_group_id = aws_security_group.model_egress[0].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_security_group" "screening" {
  count       = local.screening ? 1 : 0
  name        = "${local.name}-screening-egress"
  description = "ClamAV signature updates over HTTPS; screening task only"
  vpc_id      = aws_vpc.staging.id
}
resource "aws_vpc_security_group_egress_rule" "screening_https" {
  count             = local.screening ? 1 : 0
  security_group_id = aws_security_group.screening[0].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

locals {
  # Each lane pulls only its own images.
  lane_repositories = { for lane in local.runtime_lanes : lane => (
    lane == "web" ? [aws_ecr_repository.component["web"].arn] :
    lane == "screening" ? [aws_ecr_repository.application.arn, aws_ecr_repository.component["clamav"].arn] :
    [aws_ecr_repository.application.arn]
  ) }
  ecs_trust = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Service = "ecs-tasks.amazonaws.com" }, Action = "sts:AssumeRole", Condition = { StringEquals = { "aws:SourceAccount" = var.account_id }, ArnLike = { "aws:SourceArn" = "arn:aws:ecs:${var.region}:${var.account_id}:*" } } }] })
}
resource "aws_iam_role" "execution" {
  for_each           = local.runtime_lanes
  name               = "${local.name}-${each.key}-execution"
  assume_role_policy = local.ecs_trust
}
resource "aws_iam_role_policy" "execution" {
  for_each = local.runtime_lanes
  role     = aws_iam_role.execution[each.key].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
    { Effect = "Allow", Action = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"], Resource = local.lane_repositories[each.key] },
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.service[each.key].arn}:*" },
    { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = concat([lookup(var.runtime_secret_arns, each.key, "invalid")], each.key == "migration" ? [local.admin_secret_arn] : []) }
  ] })
}
resource "aws_iam_role" "task" {
  for_each           = local.runtime_lanes
  name               = "${local.name}-${each.key}-task"
  assume_role_policy = local.ecs_trust
}
# Direct foundation models in this region; a geographic inference profile (newer Claude models are served only
# through one) may invoke its models in the profile's regions, and only through that profile (ADR-111).
locals {
  profile_pattern = "^(us|eu|apac|jp|in)\\."
  bedrock_statements = { for lane in local.worker_lanes : lane => concat(
    [for id in lookup(var.worker_model_ids, lane, toset([])) : {
      Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:CountTokens"], Resource = "arn:aws:bedrock:${var.region}::foundation-model/${id}"
    } if !can(regex(local.profile_pattern, id))],
    flatten([for id in lookup(var.worker_model_ids, lane, toset([])) : [
      { Effect = "Allow", Action = ["bedrock:InvokeModel"], Resource = "arn:aws:bedrock:${var.region}:${var.account_id}:inference-profile/${id}" },
      { Effect = "Allow", Action = ["bedrock:InvokeModel"], Resource = "arn:aws:bedrock:*::foundation-model/${regex("^[a-z]+\\.(.+)$", id)[0]}",
        Condition = { StringEquals = { "bedrock:InferenceProfileArn" = "arn:aws:bedrock:${var.region}:${var.account_id}:inference-profile/${id}" } } }
    ] if can(regex(local.profile_pattern, id))])
  ) }
}
resource "aws_iam_role_policy" "bedrock" {
  for_each = local.foundry ? toset([]) : local.worker_lanes
  role     = aws_iam_role.task[each.key].name
  policy   = jsonencode({ Version = "2012-10-17", Statement = local.bedrock_statements[each.key] })
}
resource "aws_iam_role_policy" "evidence" {
  count = var.enable_runtime ? 1 : 0
  role  = aws_iam_role.task["ingestion"].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"], Resource = "${aws_s3_bucket.evidence.arn}/evidence/${sha256(jsonencode(var.organization_id))}/*" }] })
}

locals {
  # Which security groups each service lane joins, by name; the names are known at plan time, so the contract tests
  # can check them. Only the screening lane joins the internet-egress group.
  # The API also joins api_direct (reachable on 8000 from web_client only); the web app joins web_client (ADR-111).
  lane_security_groups = { for lane in local.service_lanes : lane => concat(["app"], lookup({ screening = ["screening_egress"], api = ["api_direct", "identity_egress"], web = ["web_client", "identity_egress"],
  answer = concat(var.enable_teams ? ["teams_egress"] : [], local.foundry ? ["model_egress"] : []),
  ingestion = local.foundry ? ["model_egress"] : [] }, lane, [])) }
  security_group_ids = { app = aws_security_group.app.id, screening_egress = try(aws_security_group.screening[0].id, null),
  api_direct = try(aws_security_group.api_direct[0].id, null), web_client = try(aws_security_group.web_client[0].id, null),
  identity_egress = try(aws_security_group.identity_egress[0].id, null), teams_egress = try(aws_security_group.teams_egress[0].id, null),
  model_egress = try(aws_security_group.model_egress[0].id, null) }
  admin_secret_arn = try(aws_db_instance.staging[0].master_user_secret[0].secret_arn, "")
  application_image = "${aws_ecr_repository.application.repository_url}@${var.image_digest}"
  # The migration exits within seconds on failure; "blocking" delivers its last lines before the container stops (the
  # default non-blocking mode can drop them). Long-running services keep the default so a slow log API cannot stall them.
  logs = { for lane in local.runtime_lanes : lane => { logDriver = "awslogs", options = merge({ "awslogs-group" = aws_cloudwatch_log_group.service[lane].name, "awslogs-region" = var.region, "awslogs-stream-prefix" = lane }, lane == "migration" ? { "mode" = "blocking" } : {}) } }
  # Python lanes (api, workers, migration, screening): one container from the application image, configured by one secret.
  python_container = { for lane in setsubtract(local.runtime_lanes, toset(["web"])) : lane => {
    name = lane, image = local.application_image, essential = true,
    command = local.commands[lane], user = "10001:10001", stopTimeout = 120,
    environment = [for name, value in merge({
      RULELEDGER_AWS_RUNTIME = "1", RULELEDGER_LANE = lane, RULELEDGER_ORGANIZATION_ID = var.organization_id,
      RULELEDGER_ACCOUNT_ID = var.account_id, AWS_REGION = var.region, AWS_DEFAULT_REGION = var.region,
      RULELEDGER_DATABASE_HOST = try(aws_db_instance.staging[0].address, ""), RULELEDGER_EVIDENCE_BUCKET = aws_s3_bucket.evidence.id,
      RULELEDGER_LIVE_BEDROCK = contains(local.worker_lanes, lane) ? "1" : "0"
    }, contains(local.worker_lanes, lane) ? { RULELEDGER_MODEL_PROVIDER = var.model_provider } : {}, lane == "screening" ? { RULELEDGER_CLAMD_SOCKET = "127.0.0.1:3310" } : {}) : { name = name, value = value }],
    secrets = concat([{ name = "RULELEDGER_RUNTIME_SECRET", valueFrom = lookup(var.runtime_secret_arns, lane, "invalid") }],
      lane == "migration" ? [{ name = "RULELEDGER_DATABASE_ADMIN_PASSWORD", valueFrom = "${local.admin_secret_arn}:password::" }] : []),
    portMappings = lane == "api" ? [{ containerPort = 8000, protocol = "tcp" }] : [],
    logConfiguration = local.logs[lane]
  } }
  containers = { for lane in local.runtime_lanes : lane => (
    lane == "web" ? jsonencode([{
      name = "web", image = "${aws_ecr_repository.component["web"].repository_url}@${var.web_image_digest}", essential = true,
      user = "10001:10001", stopTimeout = 30,
      environment = [{ name = "RULELEDGER_API_URL", value = local.api_internal_url }],
      secrets = [for key in local.web_secret_keys : { name = key, valueFrom = "${lookup(var.runtime_secret_arns, "web", "invalid")}:${key}::" }],
      portMappings = [{ containerPort = 3000, protocol = "tcp" }],
      logConfiguration = try(local.logs["web"], null)
    }]) :
    lane == "screening" ? jsonencode([
      merge(try(local.python_container["screening"], {}), { dependsOn = [{ containerName = "clamav", condition = "HEALTHY" }] }),
      {
        name = "clamav", image = "${aws_ecr_repository.component["clamav"].repository_url}@${var.clamav_image_digest}", essential = true,
        healthCheck = { command = ["CMD", "clamdscan", "--ping", "1"], interval = 30, timeout = 10, retries = 3, startPeriod = 300 },
        logConfiguration = try(merge(local.logs["screening"], { options = merge(local.logs["screening"].options, { "awslogs-stream-prefix" = "clamav" }) }), null)
      }
    ]) :
    jsonencode([try(local.python_container[lane], null)])
  ) }
}

resource "aws_ecs_task_definition" "runtime" {
  for_each                 = local.runtime_lanes
  family                   = "${local.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = lookup(local.sizes, each.key, ["256", "512"])[0]
  memory                   = lookup(local.sizes, each.key, ["256", "512"])[1]
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = aws_iam_role.task[each.key].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = local.containers[each.key]
  depends_on            = [terraform_data.runtime_gate, aws_iam_role_policy.execution, aws_iam_role_policy.bedrock, aws_iam_role_policy.evidence]
}
resource "aws_ecs_service" "runtime" {
  for_each        = local.service_lanes
  name            = "${local.name}-${each.key}"
  cluster         = aws_ecs_cluster.staging.id
  task_definition = aws_ecs_task_definition.runtime[each.key].arn
  desired_count   = var.start_services ? 1 : 0
  launch_type     = "FARGATE"
  enable_execute_command = false
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [for group in local.lane_security_groups[each.key] : local.security_group_ids[group]]
    assign_public_ip = false
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  dynamic "service_registries" {
    for_each = each.key == "api" ? [1] : []
    content {
      registry_arn = aws_service_discovery_service.api[0].arn
    }
  }
  dynamic "load_balancer" {
    for_each = contains(["api", "web"], each.key) && var.enable_private_ingress ? [1] : []
    content {
      target_group_arn = each.key == "api" ? aws_lb_target_group.api[0].arn : aws_lb_target_group.web[0].arn
      container_name   = each.key
      container_port   = each.key == "api" ? 8000 : 3000
    }
  }
  depends_on = [aws_vpc_endpoint.runtime, aws_vpc_endpoint.s3, aws_route_table_association.runtime, aws_lb_listener.api, aws_route.egress]
}

resource "aws_security_group" "api_ingress" {
  count  = var.enable_private_ingress ? 1 : 0
  name   = "${local.name}-private-https"
  vpc_id = aws_vpc.staging.id
}
resource "aws_vpc_security_group_ingress_rule" "private_https" {
  count             = var.enable_private_ingress && !local.public_ingress ? 1 : 0
  security_group_id = aws_security_group.api_ingress[0].id
  cidr_ipv4         = aws_vpc.staging.cidr_block
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_vpc_security_group_ingress_rule" "public_https" {
  for_each          = local.public_ingress && !local.teams_public ? toset(var.public_ingress_cidrs) : toset([])
  security_group_id = aws_security_group.api_ingress[0].id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_vpc_security_group_ingress_rule" "teams_https" {
  count             = local.teams_public ? 1 : 0
  security_group_id = aws_security_group.api_ingress[0].id
  cidr_ipv4         = "0.0.0.0/0"  # the listener rules below admit only /teams/messages from outside the listed ranges
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}
resource "aws_vpc_security_group_egress_rule" "api_target" {
  count                        = var.enable_private_ingress ? 1 : 0
  security_group_id            = aws_security_group.api_ingress[0].id
  referenced_security_group_id = aws_security_group.app.id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}
resource "aws_vpc_security_group_ingress_rule" "api_target" {
  count                        = var.enable_private_ingress ? 1 : 0
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.api_ingress[0].id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}
resource "aws_lb" "api" {  # serves the web app and the API
  count              = var.enable_private_ingress ? 1 : 0
  name               = "${local.name}-api"
  internal           = !local.public_ingress
  load_balancer_type = "application"
  subnets            = local.public_ingress ? aws_subnet.public[*].id : aws_subnet.private[*].id
  security_groups    = [aws_security_group.api_ingress[0].id]
  drop_invalid_header_fields = true
  depends_on = [terraform_data.runtime_gate, aws_route_table_association.public]
}
resource "aws_lb_target_group" "api" {
  count       = var.enable_private_ingress ? 1 : 0
  name        = "${local.name}-api"
  port        = 8000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.staging.id
  health_check {
    path    = "/health/live"
    matcher = "200"
  }
}
resource "aws_lb_listener" "api" {
  count             = var.enable_private_ingress ? 1 : 0
  load_balancer_arn = aws_lb.api[0].arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.api_certificate_arn
  default_action {
    type             = local.teams_public ? "fixed-response" : "forward"
    target_group_arn = local.teams_public ? null : aws_lb_target_group.web[0].arn
    dynamic "fixed_response" {
      for_each = local.teams_public ? [1] : []
      content {
        content_type = "text/plain"
        message_body = "Not available"
        status_code  = "403"
      }
    }
  }
}

# One private origin (ADR-109): the web app at /, the API's own paths to the API. The web app's server-side proxy also
# reaches the API through this load balancer (RULELEDGER_API_URL), never directly.
locals {
  api_paths = [["/v1/*", "/health/*", "/scim/*", "/teams/*", "/slack/*"], ["/inbound-email", "/.well-known/*"]]
}
resource "aws_lb_listener_rule" "api" {
  count        = var.enable_private_ingress && !local.teams_public ? length(local.api_paths) : 0
  listener_arn = aws_lb_listener.api[0].arn
  priority     = 10 + count.index
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api[0].arn
  }
  condition {
    path_pattern {
      values = local.api_paths[count.index]
    }
  }
}
# Teams in a public window (ADR-119). A rule allows at most five condition values, so each listed range gets its own
# rules: one per API path group (the range plus at most four paths) and one for the web app.
locals {
  gated_paths = [["/v1/*", "/health/*", "/scim/*", "/slack/*"], ["/teams/*", "/inbound-email", "/.well-known/*"]]
  gated_rules = local.teams_public ? flatten([for i, cidr in var.public_ingress_cidrs : concat(
    [for j, paths in local.gated_paths : { key = "${i}-api-${j}", cidr = cidr, paths = paths, target = "api", priority = 100 + i * 10 + j }],
    [{ key = "${i}-web", cidr = cidr, paths = [], target = "web", priority = 100 + i * 10 + 9 }])]) : []
}
resource "aws_lb_listener_rule" "teams_messages" {
  count        = local.teams_public ? 1 : 0
  listener_arn = aws_lb_listener.api[0].arn
  priority     = 1
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api[0].arn
  }
  condition {
    path_pattern {
      values = ["/teams/messages"]
    }
  }
  condition {
    http_request_method {
      values = ["POST"]
    }
  }
}
resource "aws_lb_listener_rule" "gated" {
  for_each     = { for rule in local.gated_rules : rule.key => rule }
  listener_arn = aws_lb_listener.api[0].arn
  priority     = each.value.priority
  action {
    type             = "forward"
    target_group_arn = each.value.target == "api" ? aws_lb_target_group.api[0].arn : aws_lb_target_group.web[0].arn
  }
  condition {
    source_ip {
      values = [each.value.cidr]
    }
  }
  dynamic "condition" {
    for_each = length(each.value.paths) > 0 ? [each.value.paths] : []
    content {
      path_pattern {
        values = condition.value
      }
    }
  }
}
resource "aws_lb_target_group" "web" {
  count       = var.enable_private_ingress ? 1 : 0
  name        = "${local.name}-web"
  port        = 3000
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.staging.id
  health_check {
    path    = "/signin"
    matcher = "200"
  }
}
resource "aws_vpc_security_group_egress_rule" "web_target" {
  count                        = var.enable_private_ingress ? 1 : 0
  security_group_id            = aws_security_group.api_ingress[0].id
  referenced_security_group_id = aws_security_group.app.id
  ip_protocol                  = "tcp"
  from_port                    = 3000
  to_port                      = 3000
}
resource "aws_vpc_security_group_ingress_rule" "web_target" {
  count                        = var.enable_private_ingress ? 1 : 0
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.api_ingress[0].id
  ip_protocol                  = "tcp"
  from_port                    = 3000
  to_port                      = 3000
}
# The web server calls the API directly inside the VPC by its private DNS name (ADR-111): only the web task may reach
# the API's port. Load balancer to task traffic is already plain HTTP inside the VPC, so this adds no new exposure.
resource "aws_service_discovery_private_dns_namespace" "internal" {
  count = var.enable_runtime ? 1 : 0
  name  = "ruleledger.internal"
  vpc   = aws_vpc.staging.id
}
resource "aws_service_discovery_service" "api" {
  count = var.enable_runtime ? 1 : 0
  name  = "api"
  dns_config {
    namespace_id   = aws_service_discovery_private_dns_namespace.internal[0].id
    routing_policy = "MULTIVALUE"
    dns_records {
      ttl  = 10
      type = "A"
    }
  }
}
resource "aws_security_group" "api_direct" {
  count       = var.enable_runtime ? 1 : 0
  name        = "${local.name}-api-direct"
  description = "API port, reachable from the web task only"
  vpc_id      = aws_vpc.staging.id
}
resource "aws_security_group" "web_client" {
  count       = var.enable_runtime ? 1 : 0
  name        = "${local.name}-web-client"
  description = "Calls from the web task to the API"
  vpc_id      = aws_vpc.staging.id
}
resource "aws_vpc_security_group_ingress_rule" "api_direct" {
  count                        = var.enable_runtime ? 1 : 0
  security_group_id            = aws_security_group.api_direct[0].id
  referenced_security_group_id = aws_security_group.web_client[0].id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}
resource "aws_vpc_security_group_egress_rule" "web_to_api" {
  count                        = var.enable_runtime ? 1 : 0
  security_group_id            = aws_security_group.web_client[0].id
  referenced_security_group_id = aws_security_group.api_direct[0].id
  ip_protocol                  = "tcp"
  from_port                    = 8000
  to_port                      = 8000
}

# A public window's name follows the load balancer, which is recreated each window (ADR-111).
resource "aws_route53_record" "public" {
  count   = local.public_ingress && var.dns_zone_id != "" && var.public_hostname != "" ? 1 : 0
  zone_id = var.dns_zone_id
  name    = var.public_hostname
  type    = "A"
  alias {
    name                   = aws_lb.api[0].dns_name
    zone_id                = aws_lb.api[0].zone_id
    evaluate_target_health = false
  }
}
