terraform {
  required_version = ">= 1.10, < 2.0"
  # State lives in the bucket made by infrastructure/aws-bootstrap; supply it with -backend-config at init (ADR-111).
  # CI's contract checks run with -backend=false.
  backend "s3" {}
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.75.0"
    }
  }
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = {
      Product     = "Ruleledger"
      Environment = "staging"
      CostCenter  = "ruleledger-staging"
      ManagedBy   = "terraform"
    }
  }
}
