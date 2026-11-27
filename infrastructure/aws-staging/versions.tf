terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.27.0"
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
