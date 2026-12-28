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

variable "ingestion_function_name" {
  description = "Name of the ingestion Lambda function for Force Refresh."
  type        = string
}

variable "ingestion_function_arn" {
  description = "ARN of the ingestion Lambda function for Force Refresh."
  type        = string
}

variable "cognito_issuer_url" {
  description = "Cognito User Pool OIDC issuer URL."
  type        = string
}

variable "cognito_client_id" {
  description = "Cognito App Client ID."
  type        = string
}

variable "cors_allowed_origins" {
  description = "Allowed CORS origins for HTTP API."
  type        = list(string)
}

variable "throttle_rate_limit" {
  description = "API Gateway default route steady-state rate limit (requests/sec)."
  type        = number
  default     = 10
}

variable "throttle_burst_limit" {
  description = "API Gateway default route burst limit."
  type        = number
  default     = 20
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

variable "custom_domain_name" {
  description = "Optional custom domain name for API Gateway (e.g. api.example.com)."
  type        = string
  default     = null
}

variable "certificate_arn" {
  description = "Optional regional ACM certificate ARN for API Gateway custom domain."
  type        = string
  default     = null
}

variable "route53_zone_id" {
  description = "Optional Route 53 hosted zone ID for API custom domain alias records."
  type        = string
  default     = null
}
