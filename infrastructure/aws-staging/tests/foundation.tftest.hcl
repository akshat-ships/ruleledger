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
    runtime_secret_arns = {
      api = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:api-AbCdEf"
      ingestion = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:ingestion-AbCdEf"
      answer = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:answer-AbCdEf"
      migration = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:migration-AbCdEf"
    }
    worker_model_ids = {
      ingestion = ["amazon.nova-lite-v1:0"]
      answer = ["amazon.titan-embed-text-v2:0", "amazon.nova-lite-v1:0"]
    }
  }
  assert {
    condition = length(aws_ecs_task_definition.runtime) == 4 && length(aws_ecs_service.runtime) == 3
    error_message = "Register three service lanes and one manual migration task."
  }
  assert {
    condition = alltrue([for service in aws_ecs_service.runtime : service.desired_count == 0 && !one(service.network_configuration).assign_public_ip])
    error_message = "Services must stay stopped and private until approved."
  }
  assert {
    condition = aws_lb.api[0].internal && aws_lb_listener.api[0].protocol == "HTTPS" && aws_lb_target_group.api[0].target_type == "ip"
    error_message = "Optional API ingress must remain internal and use HTTPS."
  }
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
