variable "account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.account_id))
    error_message = "The dedicated staging account's 12-digit ID."
  }
}
variable "region" {
  type = string
  validation {
    condition     = can(regex("^[a-z]{2}-[a-z]+-[0-9]+$", var.region))
    error_message = "Supply the staging region, e.g. ap-south-1."
  }
}
variable "github_repository" {
  type        = string
  default     = "akshat-ships/ruleledger"
  description = "owner/name of the only repository whose workflows may assume the deploy role."
  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "Use owner/name."
  }
}
variable "github_owner_id" {
  type        = string
  default     = "281560688"
  description = "Numeric ID of the repository owner (api.github.com/repos/<owner>/<name> -> owner.id); part of GitHub's immutable OIDC subject."
  validation {
    condition     = can(regex("^[0-9]+$", var.github_owner_id))
    error_message = "A numeric GitHub owner ID."
  }
}
variable "github_repository_id" {
  type        = string
  default     = "1472202033"
  description = "Numeric ID of the repository (api.github.com/repos/<owner>/<name> -> id). Empty accepts only the name-based subject."
  validation {
    condition     = can(regex("^[0-9]*$", var.github_repository_id))
    error_message = "A numeric GitHub repository ID, or empty."
  }
}
variable "staging_hostname" {
  type        = string
  description = "The HTTPS name people open during a test window, e.g. staging.example.com."
  validation {
    condition     = can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,}$", var.staging_hostname))
    error_message = "A lowercase DNS name you control."
  }
}
