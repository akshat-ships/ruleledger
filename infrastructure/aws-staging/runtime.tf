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

locals {
  runtime_lanes = var.enable_runtime ? toset(["api", "ingestion", "answer", "migration"]) : toset([])
  service_lanes = setsubtract(local.runtime_lanes, toset(["migration"]))
  worker_lanes  = setintersection(local.runtime_lanes, toset(["ingestion", "answer"]))
  endpoints     = var.enable_runtime ? toset(["ecr.api", "ecr.dkr", "logs", "secretsmanager", "sts", "bedrock-runtime"]) : toset([])
  commands = {
    api       = ["python", "-m", "uvicorn", "ruleledger.aws_runtime:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
    ingestion = ["python", "-m", "ruleledger.worker", "--factory", "ruleledger.aws_runtime:build_worker", "--lane", "ingestion"]
    answer    = ["python", "-m", "ruleledger.worker", "--factory", "ruleledger.aws_runtime:build_worker", "--lane", "answer"]
    migration = ["python", "-c", "from ruleledger.aws_runtime import migrate; migrate()"]
  }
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
      condition = !var.enable_runtime || (toset(keys(var.runtime_secret_arns)) == local.runtime_lanes && length(distinct(values(var.runtime_secret_arns))) == 4 && alltrue([for arn in values(var.runtime_secret_arns) : can(regex("^arn:aws:secretsmanager:${var.region}:${var.account_id}:secret:[A-Za-z0-9/_+=.@-]+-[A-Za-z0-9]{6}$", arn))]) && toset(keys(var.worker_model_ids)) == local.worker_lanes && alltrue([for ids in values(var.worker_model_ids) : length(ids) > 0 && alltrue([for id in ids : can(regex("^[a-z0-9][a-z0-9.-]*:[0-9]+$", id))])]))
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

locals {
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
    { Effect = "Allow", Action = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"], Resource = aws_ecr_repository.application.arn },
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

resource "aws_ecs_task_definition" "runtime" {
  for_each                 = local.runtime_lanes
  family                   = "${local.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.key == "ingestion" ? "512" : "256"
  memory                   = each.key == "ingestion" ? "1024" : "512"
  execution_role_arn       = aws_iam_role.execution[each.key].arn
  task_role_arn            = aws_iam_role.task[each.key].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name = each.key, image = "${aws_ecr_repository.application.repository_url}@${var.image_digest}", essential = true,
    command = local.commands[each.key], user = "10001:10001", stopTimeout = 120,
    environment = [for name, value in {
      RULELEDGER_AWS_RUNTIME = "1", RULELEDGER_LANE = each.key, RULELEDGER_ORGANIZATION_ID = var.organization_id,
      RULELEDGER_ACCOUNT_ID = var.account_id, AWS_REGION = var.region, AWS_DEFAULT_REGION = var.region,
      RULELEDGER_DATABASE_HOST = try(aws_db_instance.staging[0].address, ""), RULELEDGER_EVIDENCE_BUCKET = aws_s3_bucket.evidence.id,
      RULELEDGER_LIVE_BEDROCK = contains(local.worker_lanes, each.key) ? "1" : "0"
    } : { name = name, value = value }],
    secrets = [{ name = "RULELEDGER_RUNTIME_SECRET", valueFrom = lookup(var.runtime_secret_arns, each.key, "invalid") }],
    portMappings = each.key == "api" ? [{ containerPort = 8000, protocol = "tcp" }] : [],
    logConfiguration = { logDriver = "awslogs", options = { "awslogs-group" = aws_cloudwatch_log_group.service[each.key].name, "awslogs-region" = var.region, "awslogs-stream-prefix" = each.key } }
  }])
  depends_on = [terraform_data.runtime_gate, aws_iam_role_policy.execution, aws_iam_role_policy.bedrock, aws_iam_role_policy.evidence]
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
    security_groups  = [aws_security_group.app.id]
    assign_public_ip = false
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  dynamic "load_balancer" {
    for_each = each.key == "api" && var.enable_private_ingress ? [1] : []
    content {
      target_group_arn = aws_lb_target_group.api[0].arn
      container_name   = "api"
      container_port   = 8000
    }
  }
  depends_on = [aws_vpc_endpoint.runtime, aws_vpc_endpoint.s3, aws_route_table_association.runtime, aws_lb_listener.api]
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
resource "aws_lb" "api" {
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
    target_group_arn = aws_lb_target_group.api[0].arn
  }
}
