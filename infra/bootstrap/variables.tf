variable "aws_region" {
  description = "Default AWS region."
  type        = string
  default     = "eu-west-2"
}

variable "project_name" {
  description = "Project name prefix."
  type        = string
  default     = "release-radar"
}

variable "github_repository" {
  description = "GitHub repository in owner/name format."
  type        = string
  default     = "LyttleGit/release-radar"
}

variable "github_environment" {
  description = "GitHub Actions deployment environment name."
  type        = string
  default     = "production"
}

variable "create_github_oidc_provider" {
  description = "Create the GitHub OIDC provider (set false if one already exists in the account)."
  type        = bool
  default     = true
}

variable "state_bucket_name" {
  description = "Optional custom S3 bucket name for Terraform remote state. Defaults to <project_name>-tfstate-<account_id>."
  type        = string
  default     = null
}
