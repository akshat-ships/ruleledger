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
