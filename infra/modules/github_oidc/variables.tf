variable "name_prefix" {
  description = "Resource name prefix."
  type        = string
  default     = "release-radar"
}

variable "github_repository" {
  description = "GitHub repository in owner/name format."
  type        = string
}

variable "github_environment" {
  description = "GitHub deployment environment name."
  type        = string
  default     = "production"
}

variable "create_oidc_provider" {
  description = "Whether to create the GitHub OIDC provider or look up an existing one."
  type        = bool
  default     = true
}

variable "account_id" {
  description = "AWS account ID."
  type        = string
}

variable "partition" {
  description = "AWS partition."
  type        = string
}

variable "aws_region" {
  description = "AWS region."
  type        = string
}

variable "state_bucket_arn" {
  description = "Terraform remote state S3 bucket ARN."
  type        = string
}

variable "state_key_prefix" {
  description = "S3 key prefix for Terraform state."
  type        = string
  default     = "release-radar/prod"
}

variable "permissions_boundary_arn" {
  description = "Workload permissions boundary ARN."
  type        = string
}

variable "workload_role_path" {
  description = "IAM path for workload roles."
  type        = string
  default     = "/release-radar/workload/"
}

variable "ci_path" {
  description = "IAM path for CI roles and policies."
  type        = string
  default     = "/release-radar/ci/"
}
