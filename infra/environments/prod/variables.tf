variable "aws_region" {
  description = "Default AWS region for all services (except CloudFront ACM cert in us-east-1)."
  type        = string
  default     = "eu-west-2"
}

variable "project_name" {
  description = "Project name prefix."
  type        = string
  default     = "release-radar"
}

variable "environment" {
  description = "Environment name."
  type        = string
  default     = "prod"
}

variable "github_repository" {
  description = "GitHub repository in owner/name format."
  type        = string
  default     = "LyttleGit/release-radar"
}

variable "owner_email" {
  description = "Email address of the single Cognito owner user."
  type        = string

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.owner_email))
    error_message = "owner_email must be a valid email address."
  }
}

variable "alarm_email" {
  description = "Optional email address for CloudWatch alarm notifications."
  type        = string
  default     = null
}

variable "app_version" {
  description = "Application version string used in HTTP User-Agent."
  type        = string
  default     = "0.1.0"
}

variable "http_user_agent" {
  description = "Optional custom User-Agent override for MusicBrainz/Discogs."
  type        = string
  default     = null
}

variable "ingestion_schedule_expression" {
  description = "EventBridge Scheduler cron/rate expression."
  type        = string
  default     = "cron(0 6 * * ? *)"
}

variable "ingestion_schedule_timezone" {
  description = "IANA timezone for EventBridge Scheduler."
  type        = string
  default     = "Europe/London"
}

variable "log_retention_days" {
  description = "CloudWatch Logs retention in days."
  type        = number
  default     = 14
}

variable "cors_extra_origins" {
  description = "Additional CORS origins (e.g. local Vite dev server)."
  type        = list(string)
  default     = ["http://localhost:5173"]
}

variable "api_throttle_rate_limit" {
  description = "API Gateway steady-state rate limit (requests/sec)."
  type        = number
  default     = 10
}

variable "api_throttle_burst_limit" {
  description = "API Gateway burst limit."
  type        = number
  default     = 20
}

variable "frontend_price_class" {
  description = "CloudFront distribution price class."
  type        = string
  default     = "PriceClass_100"
}

variable "permissions_boundary_policy_name" {
  description = "Name of the workload permissions boundary policy created by bootstrap."
  type        = string
  default     = "release-radar-workload-boundary"
}

variable "domain_name" {
  description = "Optional custom domain FQDN for the frontend (API uses api.<domain_name>)."
  type        = string
  default     = null

  validation {
    condition     = var.domain_name == null || can(regex("^([a-z0-9-]+\\.)+[a-z]{2,}$", var.domain_name))
    error_message = "domain_name must be null or a valid lowercase FQDN."
  }
}

variable "route53_zone_id" {
  description = "Optional Route 53 hosted zone ID for custom_domain. Must be set if and only if domain_name is set."
  type        = string
  default     = null

  validation {
    condition     = (var.domain_name == null) == (var.route53_zone_id == null)
    error_message = "domain_name and route53_zone_id must either both be set or both be null."
  }
}
