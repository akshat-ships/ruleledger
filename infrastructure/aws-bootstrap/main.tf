# One-time setup for the staging pipeline (ADR-111): Terraform state, GitHub's keyless sign-in, the deploy role and the
# certificate. Nothing here runs the product or costs more than cents a month.

locals {
  name        = "ruleledger-staging"
  state_bucket = "ruleledger-tfstate-${var.account_id}-${var.region}"
  # Regional services the deploy role may manage, only in the staging region.
  regional = ["ec2:*", "ecs:*", "ecr:*", "elasticloadbalancing:*", "rds:*", "logs:*", "servicediscovery:*"]
  managed_role_arn = "arn:aws:iam::${var.account_id}:role/${local.name}-*"
}

# --- Terraform state: versioned, encrypted, private, TLS only; S3-native locking (no DynamoDB table).
resource "aws_s3_bucket" "state" {
  bucket = local.state_bucket
}
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    # Keep AWS's default refusal of customer-provided keys (SSE-C); otherwise Terraform would remove it.
    blocked_encryption_types = ["SSE-C"]
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}
resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
resource "aws_s3_bucket_policy" "state_tls" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Sid = "TLSOnly", Effect = "Deny", Principal = "*", Action = "s3:*",
    Resource = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"], Condition = { Bool = { "aws:SecureTransport" = "false" } }
  }] })
}

# --- GitHub Actions signs in with a short-lived token; no AWS key is ever stored in GitHub.
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

# `staging` is the GitHub environment that needs your approval (open a window). `staging-close` needs none, so the
# hourly guard can close an expired window unattended; its role cannot create anything that costs money.
# GitHub names repositories created after 15 July 2026 by owner and repository ID as well as name
# ("repo:owner@123/name@456:..."). Both forms are accepted, each pinned to this one repository and environment.
locals {
  environments = { deployer = "staging", closer = "staging-close" }
  repo_owner   = split("/", var.github_repository)[0]
  repo_name    = split("/", var.github_repository)[1]
  roles = { for role, environment in local.environments : role => compact([
    "repo:${var.github_repository}:environment:${environment}",
    var.github_repository_id == "" ? "" : "repo:${local.repo_owner}@${var.github_owner_id}/${local.repo_name}@${var.github_repository_id}:environment:${environment}",
  ]) }
}
resource "aws_iam_role" "github" {
  for_each             = local.roles
  name                 = "ruleledger-github-${each.key}"
  max_session_duration = 3600
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Principal = { Federated = aws_iam_openid_connect_provider.github.arn }, Action = "sts:AssumeRoleWithWebIdentity",
    Condition = { StringEquals = { "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com", "token.actions.githubusercontent.com:sub" = each.value } }
  }] })
}

data "aws_iam_policy_document" "deploy" {
  statement {
    sid       = "StagingServicesInRegion"
    actions   = local.regional
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.region]
    }
  }
  statement {
    sid       = "TerraformState"
    actions   = ["s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/staging/*"]
  }
  statement {
    sid       = "EvidenceBucket"
    actions   = ["s3:*"]
    resources = ["arn:aws:s3:::${local.name}-${var.account_id}-*"]
  }
  statement {
    sid       = "ListBuckets"
    actions   = ["s3:ListAllMyBuckets", "s3:GetBucketLocation"]
    resources = ["*"]
  }
  statement {
    sid       = "StagingRolesOnly"
    actions   = ["iam:GetRole", "iam:CreateRole", "iam:DeleteRole", "iam:UpdateRole", "iam:TagRole", "iam:UntagRole", "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies", "iam:GetRolePolicy", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:ListInstanceProfilesForRole",
      "iam:UpdateAssumeRolePolicy"]
    resources = [local.managed_role_arn]
  }
  statement {
    sid       = "PassStagingRolesToEcsOnly"
    actions   = ["iam:PassRole"]
    resources = [local.managed_role_arn]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }
  statement {
    sid       = "ServiceLinkedRoles"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values   = ["ecs.amazonaws.com", "elasticloadbalancing.amazonaws.com", "rds.amazonaws.com", "servicediscovery.amazonaws.com"]
    }
  }
  statement {
    # RDS creates and rotates the administrator secret itself; the deploy role can never read a secret's value.
    sid       = "SecretsMetadataOnly"
    actions   = ["secretsmanager:DescribeSecret", "secretsmanager:ListSecrets", "secretsmanager:CreateSecret", "secretsmanager:TagResource", "kms:DescribeKey"]
    resources = ["*"]
  }
  statement {
    sid       = "CloudMapZones"
    actions   = ["route53:CreateHostedZone", "route53:DeleteHostedZone", "route53:GetHostedZone", "route53:ListHostedZonesByName",
      "route53:ChangeResourceRecordSets", "route53:ListResourceRecordSets", "route53:GetChange", "route53:AssociateVPCWithHostedZone",
      "route53:DisassociateVPCFromHostedZone", "route53:ChangeTagsForResource", "route53:ListTagsForResource"]
    resources = ["*"]
  }
  statement {
    sid       = "ReadOnlyLookups"
    actions   = ["acm:DescribeCertificate", "acm:ListCertificates", "acm:ListTagsForCertificate", "sts:GetCallerIdentity", "budgets:*"]
    resources = ["*"]
  }
  statement {
    sid       = "NeverReadSecrets"
    effect    = "Deny"
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue", "secretsmanager:UpdateSecret", "secretsmanager:DeleteSecret"]
    resources = ["*"]
  }
}

# The closer may tear down and stop, never create what costs money or start anything.
data "aws_iam_policy_document" "close_limits" {
  statement {
    sid    = "NoNewCost"
    effect = "Deny"
    actions = ["ec2:CreateNatGateway", "ec2:AllocateAddress", "ec2:CreateVpcEndpoint", "ec2:RunInstances", "elasticloadbalancing:CreateLoadBalancer",
      "ecs:CreateService", "ecs:RunTask", "ecs:StartTask", "rds:StartDBInstance", "rds:CreateDBInstance", "iam:CreateRole", "iam:PutRolePolicy",
    "iam:PassRole"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "deploy" {
  for_each = aws_iam_role.github
  name     = "staging-deploy"
  role     = each.value.name
  policy   = data.aws_iam_policy_document.deploy.json
}
resource "aws_iam_role_policy" "close_limits" {
  name   = "no-new-cost"
  role   = aws_iam_role.github["closer"].name
  policy = data.aws_iam_policy_document.close_limits.json
}

# --- DNS and HTTPS for the staging name. The load balancer is recreated each window, so its address changes; a zone
# delegated to Route 53 lets each window point the name at it automatically. Add the four NS records from
# `name_servers` for this name at your DNS provider once (while `apply` waits on the certificate).
resource "aws_route53_zone" "staging" {
  name    = var.staging_hostname
  comment = "Ruleledger staging test windows"
}
resource "aws_acm_certificate" "staging" {
  domain_name       = var.staging_hostname
  validation_method = "DNS"
  lifecycle {
    create_before_destroy = true
  }
}
resource "aws_route53_record" "certificate_validation" {
  for_each = { for o in aws_acm_certificate.staging.domain_validation_options : o.domain_name => o }
  zone_id  = aws_route53_zone.staging.zone_id
  name     = each.value.resource_record_name
  type     = each.value.resource_record_type
  records  = [each.value.resource_record_value]
  ttl      = 300
}
resource "aws_acm_certificate_validation" "staging" {
  certificate_arn         = aws_acm_certificate.staging.arn
  validation_record_fqdns = [for record in aws_route53_record.certificate_validation : record.fqdn]
  timeouts {
    create = "60m"
  }
}
