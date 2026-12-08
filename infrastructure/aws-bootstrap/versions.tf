terraform {
  required_version = ">= 1.10, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.27.0"
    }
  }
  # Run once from an administrator's machine. This small state stays local (keep the file; it can be re-imported).
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = { Product = "Ruleledger", Environment = "staging", CostCenter = "ruleledger-staging", ManagedBy = "terraform-bootstrap" }
  }
}
