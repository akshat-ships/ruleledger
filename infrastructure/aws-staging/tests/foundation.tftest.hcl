mock_provider "aws" {}

variables {
  account_id               = "000000000000"
  region                   = "ap-south-1"
  availability_zones       = ["ap-south-1a", "ap-south-1b"]
  billing_alert_email      = "billing@example.invalid"
  gross_monthly_budget_usd = 150
  net_monthly_budget_usd   = 25
}

run "unapproved_plan_rejected" {
  command = plan
  expect_failures = [terraform_data.approval]
}

run "cost_conservative_foundation" {
  command = plan
  variables {
    deployment_approved = true
  }
  assert {
    condition     = length(aws_db_instance.staging) == 0
    error_message = "Default staging must not provision RDS compute."
  }
  assert {
    condition     = alltrue([for subnet in aws_subnet.private : !subnet.map_public_ip_on_launch])
    error_message = "Staging subnets must not assign public IPs."
  }
  assert {
    condition     = aws_s3_bucket_public_access_block.evidence.block_public_policy && aws_s3_bucket_public_access_block.evidence.block_public_acls
    error_message = "Evidence bucket must block public access."
  }
  assert {
    condition     = aws_ecr_repository.application.image_tag_mutability == "IMMUTABLE"
    error_message = "Release tags must be immutable."
  }
  assert {
    condition = length(aws_ecs_service.runtime) == 0 && length(aws_vpc_endpoint.runtime) == 0 && length(aws_lb.api) == 0
    error_message = "Default foundation must not create runtime services or billable endpoints."
  }
  assert {
    condition     = length(aws_nat_gateway.egress) == 0 && length(aws_internet_gateway.public) == 0 && length(aws_subnet.public) == 0
    error_message = "Default foundation must have no internet path."
  }
  assert {
    condition     = alltrue([for repo in aws_ecr_repository.component : repo.image_tag_mutability == "IMMUTABLE"])
    error_message = "Web and ClamAV release tags must be immutable."
  }
}

run "unapproved_runtime_start_rejected" {
  command = plan
  variables {
    deployment_approved = true
    start_services = true
  }
  expect_failures = [terraform_data.runtime_gate]
}

run "runtime_dark_launch" {
  command = plan
  variables {
    deployment_approved = true
    enable_database = true
    enable_runtime = true
    enable_private_ingress = true
    api_certificate_arn = "arn:aws:acm:ap-south-1:000000000000:certificate/12345678-1234-1234-1234-123456789abc"
    organization_id = "synthetic-org"
    image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    web_image_digest = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
      web = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:web-AbCdEf"
    }
    worker_model_ids = {
      ingestion = ["apac.anthropic.claude-sonnet-5-5"]
      answer = ["amazon.titan-embed-text-v2:0", "amazon.nova-lite-v1:0"]
    }
  }
  assert {
    condition = length(aws_ecs_task_definition.runtime) == 5 && length(aws_ecs_service.runtime) == 4
    error_message = "Register four service lanes (api, web, two workers) and one manual migration task."
  }
  assert {
    condition = !contains(keys(aws_ecs_service.runtime), "screening") && length(aws_nat_gateway.egress) == 1 && alltrue([for lane, groups in output.lane_security_groups : contains(["api", "web"], lane) == contains(groups, "identity_egress")])
    error_message = "Without upload screening there is no screening lane; only the web and API tasks may leave the VPC, for Microsoft sign-in."
  }
  assert {
    condition = aws_lb_target_group.web[0].port == 3000 && aws_lb_target_group.api[0].port == 8000 && length(aws_lb_listener_rule.api) == 2 && aws_lb_listener_rule.api[0].priority == 10
    error_message = "The web app is the default; API paths are routed to the API."
  }
  assert {
    condition = alltrue([for service in aws_ecs_service.runtime : service.desired_count == 0 && !one(service.network_configuration).assign_public_ip])
    error_message = "Services must stay stopped and private until approved."
  }
  assert {
    condition = aws_lb.api[0].internal && aws_lb_listener.api[0].protocol == "HTTPS" && aws_lb_target_group.api[0].target_type == "ip"
    error_message = "Optional API ingress must remain internal and use HTTPS."
  }
  assert {
    condition = aws_lb.api[0].internal && length(aws_subnet.public) == 2 && length(aws_vpc_security_group_ingress_rule.private_https) == 1 && length(aws_vpc_security_group_ingress_rule.public_https) == 0
    error_message = "Without listed ranges the load balancer stays internal, reachable from the VPC only; public subnets hold only the NAT gateway."
  }
  assert {
    condition = output.lane_security_groups["api"] == ["app", "api_direct", "identity_egress"] && output.lane_security_groups["web"] == ["app", "web_client", "identity_egress"] && output.lane_security_groups["ingestion"] == ["app"] && aws_vpc_security_group_ingress_rule.api_direct[0].from_port == 8000
    error_message = "Only the web task may call the API directly."
  }
  assert {
    condition = aws_vpc_security_group_egress_rule.identity_https[0].from_port == 443 && aws_vpc_security_group_egress_rule.identity_https[0].to_port == 443
    error_message = "Sign-in egress is HTTPS only."
  }
  assert {
    condition = length(jsondecode(aws_iam_role_policy.bedrock["ingestion"].policy).Statement) == 2 && jsondecode(aws_iam_role_policy.bedrock["ingestion"].policy).Statement[1].Resource == "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5" && jsondecode(aws_iam_role_policy.bedrock["ingestion"].policy).Statement[1].Condition.StringEquals["bedrock:InferenceProfileArn"] == "arn:aws:bedrock:ap-south-1:000000000000:inference-profile/apac.anthropic.claude-sonnet-5-5"
    error_message = "An inference profile may invoke its models only through that profile."
  }
}

run "teams_window_opens_only_the_bot_endpoint" {
  command = plan
  variables {
    deployment_approved = true
    enable_database = true
    enable_runtime = true
    enable_private_ingress = true
    public_ingress_cidrs = ["203.0.113.7/32", "198.51.100.0/24"]
    enable_teams = true
    window_expires_at = "2026-12-10T18:00:00Z"
    dns_zone_id = "Z0123456789ABCDEFGHIJ"
    public_hostname = "staging.example.com"
    api_certificate_arn = "arn:aws:acm:ap-south-1:000000000000:certificate/12345678-1234-1234-1234-123456789abc"
    organization_id = "synthetic-org"
    image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    web_image_digest = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
      web = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:web-AbCdEf"
    }
    worker_model_ids = {
      ingestion = ["amazon.nova-lite-v1:0"]
      answer = ["amazon.titan-embed-text-v2:0", "amazon.nova-lite-v1:0"]
    }
  }
  assert {
    condition = [for rule in aws_vpc_security_group_ingress_rule.teams_https : rule.cidr_ipv4] == ["0.0.0.0/0"] && length(aws_vpc_security_group_ingress_rule.public_https) == 0 && length(aws_lb_listener_rule.api) == 0
    error_message = "With Teams on, the load balancer accepts HTTPS from anywhere and its rules do the gating."
  }
  assert {
    condition = flatten([for c in aws_lb_listener_rule.teams_messages[0].condition : [for p in c.path_pattern : tolist(p.values)]]) == ["/teams/messages"] && aws_lb_listener_rule.teams_messages[0].priority == 1
    error_message = "Only the bot's endpoint is reachable from outside the listed ranges."
  }
  assert {
    condition = length(aws_lb_listener_rule.gated) == 6 && alltrue([for rule in aws_lb_listener_rule.gated : length(setsubtract(toset(flatten([for c in rule.condition : [for x in c.source_ip : tolist(x.values)]])), toset(["203.0.113.7/32", "198.51.100.0/24"]))) == 0 && length(flatten([for c in rule.condition : [for x in c.source_ip : tolist(x.values)]])) == 1])
    error_message = "Every other path is limited to a listed range, one set of rules per range."
  }
  assert {
    condition = one(aws_lb_listener.api[0].default_action).type == "fixed-response"
    error_message = "Anything else is refused."
  }
  assert {
    condition = output.lane_security_groups["answer"] == ["app", "teams_egress"] && output.lane_security_groups["ingestion"] == ["app"]
    error_message = "Only the answer worker may reach Microsoft, and only with Teams on."
  }
}

run "public_window_locked_to_listed_ranges" {
  command = plan
  variables {
    deployment_approved = true
    enable_database = true
    enable_runtime = true
    enable_private_ingress = true
    public_ingress_cidrs = ["203.0.113.7/32"]
    window_expires_at = "2026-12-10T18:00:00Z"
    dns_zone_id = "Z0123456789ABCDEFGHIJ"
    public_hostname = "staging.example.com"
    api_certificate_arn = "arn:aws:acm:ap-south-1:000000000000:certificate/12345678-1234-1234-1234-123456789abc"
    organization_id = "synthetic-org"
    image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    web_image_digest = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
      web = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:web-AbCdEf"
    }
    worker_model_ids = {
      ingestion = ["amazon.nova-lite-v1:0"]
      answer = ["amazon.titan-embed-text-v2:0", "amazon.nova-lite-v1:0"]
    }
  }
  assert {
    condition = !aws_lb.api[0].internal && length(aws_subnet.public) == 2 && length(aws_vpc_security_group_ingress_rule.private_https) == 0 && [for rule in aws_vpc_security_group_ingress_rule.public_https : rule.cidr_ipv4] == ["203.0.113.7/32"]
    error_message = "A public window is reachable only from the listed ranges."
  }
  assert {
    condition = output.lane_security_groups["ingestion"] == ["app"] && output.lane_security_groups["answer"] == ["app"] && alltrue([for service in aws_ecs_service.runtime : !one(service.network_configuration).assign_public_ip])
    error_message = "A public load balancer gives no task a public address, and the workers no internet path."
  }
  assert {
    condition = aws_ecs_cluster.staging.tags["WindowExpiresAt"] == "2026-12-10T18:00:00Z"
    error_message = "The window's expiry is recorded for the close workflow."
  }
  assert {
    condition = aws_route53_record.public[0].name == "staging.example.com" && aws_route53_record.public[0].type == "A"
    error_message = "The staging name follows the window's load balancer."
  }
}

run "open_internet_rejected" {
  command = plan
  variables {
    deployment_approved = true
    public_ingress_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.public_ingress_cidrs]
}

run "global_inference_profile_rejected" {
  command = plan
  variables {
    deployment_approved = true
    enable_database = true
    enable_runtime = true
    organization_id = "synthetic-org"
    image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    web_image_digest = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
      web = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:web-AbCdEf"
    }
    worker_model_ids = {
      ingestion = ["global.anthropic.claude-sonnet-5-5"]
      answer = ["amazon.titan-embed-text-v2:0"]
    }
  }
  expect_failures = [terraform_data.runtime_gate]
}

run "upload_screening_has_narrow_egress" {
  command = plan
  variables {
    deployment_approved = true
    enable_database = true
    enable_runtime = true
    enable_upload_screening = true
    organization_id = "synthetic-org"
    image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    web_image_digest = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    clamav_image_digest = "sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
      web = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:web-AbCdEf"
      screening = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:screening-AbCdEf"
    }
    worker_model_ids = {
      ingestion = ["amazon.nova-lite-v1:0"]
      answer = ["amazon.titan-embed-text-v2:0", "amazon.nova-lite-v1:0"]
    }
  }
  assert {
    condition = length(aws_nat_gateway.egress) == 1 && length(aws_ecs_service.runtime) == 5
    error_message = "Screening adds one service and one NAT gateway."
  }
  assert {
    condition = output.lane_security_groups["screening"] == ["app", "screening_egress"] && alltrue([for lane, groups in output.lane_security_groups : lane == "screening" || !contains(groups, "screening_egress")])
    error_message = "Only the screening task may use the internet egress security group."
  }
  assert {
    condition = aws_vpc_security_group_egress_rule.screening_https[0].from_port == 443 && aws_vpc_security_group_egress_rule.screening_https[0].to_port == 443
    error_message = "Screening egress is HTTPS only."
  }
}

run "screening_without_clamav_digest_rejected" {
  command = plan
  variables {
    deployment_approved = true
    enable_upload_screening = true
  }
  expect_failures = [terraform_data.runtime_gate]
}

run "explicit_database_opt_in" {
  command = plan
  variables {
    deployment_approved = true
    enable_database     = true
  }
  assert {
    condition     = aws_db_instance.staging[0].storage_encrypted && !aws_db_instance.staging[0].publicly_accessible && aws_db_instance.staging[0].deletion_protection
    error_message = "Optional RDS must be encrypted, private and deletion protected."
  }
  assert {
    condition     = aws_db_instance.staging[0].max_allocated_storage <= 30
    error_message = "Staging storage ceiling must remain bounded."
  }
}

run "foundry_workers_reach_microsoft_not_bedrock" {
  command = plan
  variables {
    deployment_approved = true
    enable_database = true
    enable_runtime = true
    model_provider = "foundry"
    enable_private_ingress = true
    api_certificate_arn = "arn:aws:acm:ap-south-1:000000000000:certificate/12345678-1234-1234-1234-123456789abc"
    organization_id = "synthetic-org"
    image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    web_image_digest = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
      web = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:web-AbCdEf"
    }
  }
  assert {
    condition = output.lane_security_groups["ingestion"] == ["app", "model_egress"] && output.lane_security_groups["answer"] == ["app", "model_egress"] && !contains(output.lane_security_groups["api"], "model_egress")
    error_message = "With Foundry, only the two workers may reach Microsoft for models."
  }
  assert {
    condition = length(aws_iam_role_policy.bedrock) == 0 && !contains(keys(aws_vpc_endpoint.runtime), "bedrock-runtime")
    error_message = "With Foundry, the workers get no Bedrock grants and no Bedrock endpoint."
  }
}

run "foundry_refuses_bedrock_grants" {
  command = plan
  variables {
    deployment_approved = true
    enable_database = true
    enable_runtime = true
    model_provider = "foundry"
    enable_private_ingress = true
    api_certificate_arn = "arn:aws:acm:ap-south-1:000000000000:certificate/12345678-1234-1234-1234-123456789abc"
    organization_id = "synthetic-org"
    image_digest = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    web_image_digest = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
      web = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:web-AbCdEf"
    }
    worker_model_ids = {
      ingestion = ["amazon.nova-lite-v1:0"]
      answer = ["amazon.nova-lite-v1:0"]
    }
  }
  expect_failures = [terraform_data.runtime_gate]
}
