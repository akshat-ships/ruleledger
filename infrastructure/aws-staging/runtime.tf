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
  type    = map(set(string))
  default = {}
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
  endpoints     = var.enable_runtime ? toset(["ecr.api", "ecr.dkr", "logs", "secretsmanager", "sts", "bedrock-runtime"]) : toset([])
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
  web_secret_keys = ["NEXTAUTH_SECRET", "NEXTAUTH_URL", "AZURE_AD_TENANT_ID", "AZURE_AD_CLIENT_ID", "AZURE_AD_CLIENT_SECRET", "RULELEDGER_API_SCOPE", "RULELEDGER_API_URL", "RULELEDGER_WORKSPACE_ID"]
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
      condition = !var.enable_runtime || (toset(keys(var.runtime_secret_arns)) == local.runtime_lanes && length(distinct(values(var.runtime_secret_arns))) == length(local.runtime_lanes) && alltrue([for arn in values(var.runtime_secret_arns) : can(regex("^arn:aws:secretsmanager:${var.region}:${var.account_id}:secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{6}$", arn))]) && toset(keys(var.worker_model_ids)) == local.worker_lanes && alltrue([for ids in values(var.worker_model_ids) : length(ids) > 0 && alltrue([for id in ids : can(regex("^[a-z0-9][a-z0-9.-]*:[0-9]+$", id))])]))
      error_message = "Supply distinct same-account Secrets Manager ARNs and explicit worker model IDs."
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

# Upload screening only (ADR-109): ClamAV refuses signatures older than 48 hours and the private subnets have no
# internet, so freshclam updates through one NAT gateway. The route exists for the runtime route table, but only the
# screening security group allows traffic out; every other task keeps its endpoint-only egress.
resource "aws_internet_gateway" "screening" {
  count  = local.screening ? 1 : 0
  vpc_id = aws_vpc.staging.id
}
resource "aws_subnet" "nat" {
  count                   = local.screening ? 1 : 0
  vpc_id                  = aws_vpc.staging.id
  availability_zone       = var.availability_zones[0]
  cidr_block              = cidrsubnet(aws_vpc.staging.cidr_block, 8, 200)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-nat" }
}
resource "aws_route_table" "nat" {
  count  = local.screening ? 1 : 0
  vpc_id = aws_vpc.staging.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.screening[0].id
  }
}
resource "aws_route_table_association" "nat" {
  count          = local.screening ? 1 : 0
  subnet_id      = aws_subnet.nat[0].id
  route_table_id = aws_route_table.nat[0].id
}
resource "aws_eip" "nat" {
  count  = local.screening ? 1 : 0
  domain = "vpc"
}
resource "aws_nat_gateway" "screening" {
  count         = local.screening ? 1 : 0
  allocation_id = aws_eip.nat[0].id
  subnet_id     = aws_subnet.nat[0].id
  depends_on    = [aws_internet_gateway.screening]
}
resource "aws_route" "screening_egress" {
  count                  = local.screening ? 1 : 0
  route_table_id         = aws_route_table.runtime[0].id
  destination_cidr_block = "0.0.0.0/0"
  nat_gateway_id         = aws_nat_gateway.screening[0].id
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
    { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = lookup(var.runtime_secret_arns, each.key, "invalid") }
  ] })
}
resource "aws_iam_role" "task" {
  for_each           = local.runtime_lanes
  name               = "${local.name}-${each.key}-task"
  assume_role_policy = local.ecs_trust
}
resource "aws_iam_role_policy" "bedrock" {
  for_each = local.worker_lanes
  role     = aws_iam_role.task[each.key].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = ["bedrock:InvokeModel", "bedrock:CountTokens"], Resource = [for id in lookup(var.worker_model_ids, each.key, toset([])) : "arn:aws:bedrock:${var.region}::foundation-model/${id}"] }] })
}
resource "aws_iam_role_policy" "evidence" {
  count = var.enable_runtime ? 1 : 0
  role  = aws_iam_role.task["ingestion"].name
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Action = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"], Resource = "${aws_s3_bucket.evidence.arn}/evidence/${sha256(jsonencode(var.organization_id))}/*" }] })
}

locals {
  # Which security groups each service lane joins, by name; the names are known at plan time, so the contract tests
  # can check them. Only the screening lane joins the internet-egress group.
  lane_security_groups = { for lane in local.service_lanes : lane => concat(["app"], lane == "screening" ? ["screening_egress"] : []) }
  security_group_ids   = { app = aws_security_group.app.id, screening_egress = try(aws_security_group.screening[0].id, null) }
  application_image = "${aws_ecr_repository.application.repository_url}@${var.image_digest}"
  logs = { for lane in local.runtime_lanes : lane => { logDriver = "awslogs", options = { "awslogs-group" = aws_cloudwatch_log_group.service[lane].name, "awslogs-region" = var.region, "awslogs-stream-prefix" = lane } } }
  # Python lanes (api, workers, migration, screening): one container from the application image, configured by one secret.
  python_container = { for lane in setsubtract(local.runtime_lanes, toset(["web"])) : lane => {
    name = lane, image = local.application_image, essential = true,
    command = local.commands[lane], user = "10001:10001", stopTimeout = 120,
    environment = [for name, value in merge({
      RULELEDGER_AWS_RUNTIME = "1", RULELEDGER_LANE = lane, RULELEDGER_ORGANIZATION_ID = var.organization_id,
      RULELEDGER_ACCOUNT_ID = var.account_id, AWS_REGION = var.region, AWS_DEFAULT_REGION = var.region,
      RULELEDGER_DATABASE_HOST = try(aws_db_instance.staging[0].address, ""), RULELEDGER_EVIDENCE_BUCKET = aws_s3_bucket.evidence.id,
      RULELEDGER_LIVE_BEDROCK = contains(local.worker_lanes, lane) ? "1" : "0"
    }, lane == "screening" ? { RULELEDGER_CLAMD_SOCKET = "127.0.0.1:3310" } : {}) : { name = name, value = value }],
    secrets = [{ name = "RULELEDGER_RUNTIME_SECRET", valueFrom = lookup(var.runtime_secret_arns, lane, "invalid") }],
    portMappings = lane == "api" ? [{ containerPort = 8000, protocol = "tcp" }] : [],
    logConfiguration = local.logs[lane]
  } }
  containers = { for lane in local.runtime_lanes : lane => (
    lane == "web" ? jsonencode([{
      name = "web", image = "${aws_ecr_repository.component["web"].repository_url}@${var.web_image_digest}", essential = true,
      user = "10001:10001", stopTimeout = 30,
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
  dynamic "load_balancer" {
    for_each = contains(["api", "web"], each.key) && var.enable_private_ingress ? [1] : []
    content {
      target_group_arn = each.key == "api" ? aws_lb_target_group.api[0].arn : aws_lb_target_group.web[0].arn
      container_name   = each.key
      container_port   = each.key == "api" ? 8000 : 3000
    }
  }
  depends_on = [aws_vpc_endpoint.runtime, aws_vpc_endpoint.s3, aws_route_table_association.runtime, aws_lb_listener.api, aws_route.screening_egress]
}

resource "aws_security_group" "api_ingress" {
  count  = var.enable_private_ingress ? 1 : 0
  name   = "${local.name}-private-https"
  vpc_id = aws_vpc.staging.id
}
resource "aws_vpc_security_group_ingress_rule" "private_https" {
  count             = var.enable_private_ingress ? 1 : 0
  security_group_id = aws_security_group.api_ingress[0].id
  cidr_ipv4         = aws_vpc.staging.cidr_block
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
  internal           = true
  load_balancer_type = "application"
  subnets            = aws_subnet.private[*].id
  security_groups    = [aws_security_group.api_ingress[0].id]
  drop_invalid_header_fields = true
  depends_on = [terraform_data.runtime_gate]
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
    type             = "forward"
    target_group_arn = aws_lb_target_group.web[0].arn
  }
}

# One private origin (ADR-109): the web app at /, the API's own paths to the API. The web app's server-side proxy also
# reaches the API through this load balancer (RULELEDGER_API_URL), never directly.
locals {
  api_paths = [["/v1/*", "/health/*", "/scim/*", "/teams/*", "/slack/*"], ["/inbound-email", "/.well-known/*"]]
}
resource "aws_lb_listener_rule" "api" {
  count        = var.enable_private_ingress ? length(local.api_paths) : 0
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
# The web task calls the API through the load balancer over HTTPS.
resource "aws_vpc_security_group_egress_rule" "web_to_api" {
  count                        = var.enable_private_ingress ? 1 : 0
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.api_ingress[0].id
  ip_protocol                  = "tcp"
  from_port                    = 443
  to_port                      = 443
}
