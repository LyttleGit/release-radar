variable "name_prefix" {
  description = "Resource name prefix."
  type        = string
}

variable "account_id" {
  description = "AWS account ID."
  type        = string
}

variable "partition" {
  description = "AWS partition (e.g. aws)."
  type        = string
}

variable "aws_region" {
  description = "AWS region."
  type        = string
}

variable "environment" {
  description = "Environment name (e.g. prod)."
  type        = string
}

variable "lambda_zip_path" {
  description = "Path to the packaged backend Lambda zip."
  type        = string
}

variable "lambda_zip_hash" {
  description = "Base64 SHA256 hash of the backend Lambda zip."
  type        = string
}

variable "table_name" {
  description = "DynamoDB table name."
  type        = string
}

variable "table_arn" {
  description = "DynamoDB table ARN."
  type        = string
}

variable "ssm_prefix" {
  description = "SSM Parameter Store prefix (e.g. /release-radar/prod)."
  type        = string
}

variable "owner_user_id" {
  description = "Cognito sub of the single owner user."
  type        = string
}

variable "http_user_agent" {
  description = "Custom User-Agent header for MusicBrainz and Discogs."
  type        = string
}

variable "schedule_expression" {
  description = "EventBridge Scheduler cron/rate expression."
  type        = string
  default     = "cron(0 6 * * ? *)"
}

variable "schedule_timezone" {
  description = "IANA timezone for EventBridge Scheduler."
  type        = string
  default     = "Europe/London"
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention in days."
  type        = number
  default     = 14
}

variable "permissions_boundary_arn" {
  description = "IAM permissions boundary policy ARN for workload roles."
  type        = string
}

variable "role_path" {
  description = "IAM role path for workload roles."
  type        = string
}

variable "alarm_email" {
  description = "Optional email address for CloudWatch alarm notifications."
  type        = string
  default     = null
}
