variable "account_id" {
  type        = string
  description = "Dedicated approved AWS staging account; provider refuses other accounts."
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "An explicit 12-digit AWS account ID is required."
  }
}

variable "region" {
  type        = string
  description = "Approved region after checking service, model and pricing availability."
  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.region))
    error_message = "Supply an explicit AWS region."
  }
}

variable "availability_zones" {
  type        = list(string)
  description = "Two distinct availability zones in the approved region."
  validation {
    condition     = length(var.availability_zones) == 2 && length(distinct(var.availability_zones)) == 2
    error_message = "Exactly two distinct availability zones are required."
  }
}

variable "gross_monthly_budget_usd" {
  type        = number
  description = "Approved monthly pre-credit account cost alert threshold."
  validation {
    condition     = var.gross_monthly_budget_usd >= 1 && var.gross_monthly_budget_usd <= 10000
    error_message = "Specify an approved monthly amount between 1 and 10000 USD."
  }
}

variable "net_monthly_budget_usd" {
  type        = number
  description = "Approved monthly post-credit account cost alert threshold."
  validation {
    condition     = var.net_monthly_budget_usd >= 1 && var.net_monthly_budget_usd <= 10000
    error_message = "Specify an approved monthly amount between 1 and 10000 USD."
  }
}

variable "billing_alert_email" {
  type        = string
  description = "Approved billing alert recipient."
  validation {
    condition     = can(regex("^[^@ ]+@[^@ ]+\\.[^@ ]+$", var.billing_alert_email))
    error_message = "Supply a valid billing alert email."
  }
}

variable "deployment_approved" {
  type        = bool
  default     = false
  description = "Explicit approval after cost and security review; never enabled by CI."
}

variable "enable_database" {
  type        = bool
  default     = false
  description = "Opt in to continuously billed RDS compute and storage."
}

variable "database_class" {
  type    = string
  default = "db.t4g.micro"
  validation {
    condition     = contains(["db.t4g.micro", "db.t4g.small"], var.database_class)
    error_message = "Staging permits only bounded micro/small instances."
  }
}

variable "window_expires_at" {
  type        = string
  default     = ""
  description = "RFC 3339 time a test window closes; the close workflow tears runtime down after it (ADR-111)."
  validation {
    condition     = var.window_expires_at == "" || can(timeadd(var.window_expires_at, "0s"))
    error_message = "Use an RFC 3339 time such as 2026-12-10T18:00:00Z, or leave it empty."
  }
}
