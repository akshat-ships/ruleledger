resource "terraform_data" "approval" {
  input = var.account_id
  lifecycle {
    precondition {
      condition     = var.deployment_approved
      error_message = "Deployment is not approved. Review the AWS account, credits, regional quote and plan before enabling."
    }
    precondition {
      condition     = alltrue([for az in var.availability_zones : startswith(az, var.region)])
      error_message = "Availability zones must be in the selected region."
    }
    precondition {
      condition     = var.net_monthly_budget_usd <= var.gross_monthly_budget_usd
      error_message = "Post-credit alert threshold must not exceed pre-credit threshold."
    }
  }
}

locals {
  name = "ruleledger-staging"
  budgets = {
    gross = { amount = var.gross_monthly_budget_usd, include_credit = false, include_refund = false }
    net   = { amount = var.net_monthly_budget_usd, include_credit = true, include_refund = true }
  }
}

# Account-wide budgets: use a dedicated staging account, not a shared payer account.
resource "aws_budgets_budget" "monthly" {
  for_each    = local.budgets
  name        = "${local.name}-${each.key}"
  budget_type = "COST"
  limit_amount = tostring(each.value.amount)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"
  account_id   = var.account_id

  cost_types {
    include_credit = each.value.include_credit
    include_refund = each.value.include_refund
    include_tax    = true
  }

  dynamic "notification" {
    for_each = { for n in [50, 80, 100] : tostring(n) => n }
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.billing_alert_email]
    }
  }
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.billing_alert_email]
  }
  depends_on = [terraform_data.approval]
}

resource "aws_vpc" "staging" {
  cidr_block           = "10.86.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
  depends_on           = [terraform_data.approval]
}

resource "aws_subnet" "private" {
  count                   = 2
  vpc_id                  = aws_vpc.staging.id
  availability_zone       = var.availability_zones[count.index]
  cidr_block              = cidrsubnet(aws_vpc.staging.cidr_block, 8, count.index)
  map_public_ip_on_launch = false
  tags                    = { Name = "${local.name}-private-${count.index + 1}" }
}

# No internet gateway, NAT or public subnet unless a window's runtime is on (runtime.tf); tasks never run in public
# subnets, and only the web and API (Microsoft sign-in) and screening (signature updates) groups may leave the VPC.
resource "aws_security_group" "app" {
  name        = "${local.name}-app"
  description = "Reserved application task boundary; no public ingress"
  vpc_id      = aws_vpc.staging.id
}

resource "aws_security_group" "database" {
  name        = "${local.name}-database"
  description = "Only staging application tasks can reach PostgreSQL"
  vpc_id      = aws_vpc.staging.id
}

resource "aws_vpc_security_group_ingress_rule" "postgres" {
  security_group_id            = aws_security_group.database.id
  referenced_security_group_id = aws_security_group.app.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_vpc_security_group_egress_rule" "postgres" {
  security_group_id            = aws_security_group.app.id
  referenced_security_group_id = aws_security_group.database.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

resource "aws_ecs_cluster" "staging" {
  name = local.name
  # Read by the hourly close workflow: a test window past this time is closed (ADR-111).
  tags = var.window_expires_at == "" ? {} : { WindowExpiresAt = var.window_expires_at }
  setting {
    name  = "containerInsights"
    value = "disabled"
  }
  depends_on = [terraform_data.approval]
}

resource "aws_ecr_repository" "application" {
  name                 = local.name
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  image_scanning_configuration {
    scan_on_push = true
  }
  depends_on = [terraform_data.approval]
}

# The web app and the ClamAV daemon are separate images with their own immutable repositories (ADR-109).
resource "aws_ecr_repository" "component" {
  for_each             = toset(["web", "clamav"])
  name                 = "${local.name}-${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  image_scanning_configuration {
    scan_on_push = true
  }
  depends_on = [terraform_data.approval]
}

resource "aws_ecr_lifecycle_policy" "component_untagged" {
  for_each   = aws_ecr_repository.component
  repository = each.value.name
  policy = jsonencode({ rules = [{
    rulePriority = 1
    description  = "Expire untagged build layers after seven days; retain tagged rollback versions"
    selection    = { tagStatus = "untagged", countType = "sinceImagePushed", countUnit = "days", countNumber = 7 }
    action       = { type = "expire" }
  }] })
}

resource "aws_ecr_lifecycle_policy" "untagged" {
  repository = aws_ecr_repository.application.name
  policy = jsonencode({ rules = [{
    rulePriority = 1
    description  = "Expire untagged build layers after seven days; retain tagged rollback versions"
    selection    = { tagStatus = "untagged", countType = "sinceImagePushed", countUnit = "days", countNumber = 7 }
    action       = { type = "expire" }
  }] })
}

resource "aws_cloudwatch_log_group" "service" {
  for_each          = toset(["api", "connector", "ingestion", "answer", "migration", "web", "screening"])
  name              = "/ruleledger/staging/${each.key}"
  retention_in_days = 14
  depends_on        = [terraform_data.approval]
}

resource "aws_s3_bucket" "evidence" {
  bucket_prefix = "ruleledger-staging-${var.account_id}-"
  force_destroy = false
  depends_on    = [terraform_data.approval]
}

resource "aws_s3_bucket_public_access_block" "evidence" {
  bucket                  = aws_s3_bucket.evidence.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_versioning" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "evidence" {
  bucket = aws_s3_bucket.evidence.id
  rule {
    # Keep AWS's default refusal of customer-provided keys (SSE-C); otherwise Terraform would remove it.
    blocked_encryption_types = ["SSE-C"]
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_policy" "tls" {
  bucket = aws_s3_bucket.evidence.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid       = "DenyInsecureTransport"
    Effect    = "Deny"
    Principal = "*"
    Action    = "s3:*"
    Resource  = [aws_s3_bucket.evidence.arn, "${aws_s3_bucket.evidence.arn}/*"]
    Condition = { Bool = { "aws:SecureTransport" = "false" } }
  }] })
}

resource "aws_s3_bucket_lifecycle_configuration" "incomplete_uploads" {
  bucket = aws_s3_bucket.evidence.id
  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_db_subnet_group" "staging" {
  count      = var.enable_database ? 1 : 0
  name       = local.name
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_instance" "staging" {
  count                       = var.enable_database ? 1 : 0
  identifier                  = local.name
  engine                      = "postgres"
  engine_version              = "16"
  instance_class              = var.database_class
  db_name                     = "ruleledger_staging"
  username                    = "staging_admin"
  manage_master_user_password = true
  allocated_storage           = 20
  max_allocated_storage       = 30
  storage_type                = "gp3"
  storage_encrypted           = true
  publicly_accessible         = false
  multi_az                    = false
  db_subnet_group_name        = aws_db_subnet_group.staging[0].name
  vpc_security_group_ids      = [aws_security_group.database.id]
  backup_retention_period     = 7
  deletion_protection         = true
  skip_final_snapshot         = false
  final_snapshot_identifier   = "${local.name}-final"
  auto_minor_version_upgrade  = true
  apply_immediately           = false
  depends_on                  = [aws_budgets_budget.monthly]
}
