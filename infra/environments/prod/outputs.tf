output "aws_region" {
  description = "Primary AWS region."
  value       = var.aws_region
}

output "site_url" {
  description = "Public HTTPS URL of the Release Radar PWA."
  value       = local.custom_domain_enabled ? "https://${var.domain_name}" : "https://${module.frontend_cdn.distribution_domain_name}"
}

output "cloudfront_distribution_id" {
  description = "CloudFront distribution ID."
  value       = module.frontend_cdn.distribution_id
}

output "cloudfront_domain_name" {
  description = "CloudFront distribution domain name."
  value       = module.frontend_cdn.distribution_domain_name
}

output "frontend_bucket_name" {
  description = "Private S3 bucket name for frontend static assets."
  value       = module.frontend_cdn.bucket_name
}

output "api_base_url" {
  description = "Base URL of the HTTP API."
  value       = module.api_lambda.base_url
}

output "cognito_user_pool_id" {
  description = "Cognito User Pool ID."
  value       = module.cognito_auth.user_pool_id
}

output "cognito_user_pool_client_id" {
  description = "Cognito App Client ID."
  value       = module.cognito_auth.user_pool_client_id
}

output "cognito_issuer_url" {
  description = "Cognito OIDC issuer URL."
  value       = module.cognito_auth.issuer_url
}

output "dynamodb_table_name" {
  description = "DynamoDB single-table name."
  value       = module.dynamodb.table_name
}

output "ingestion_function_name" {
  description = "Ingestion Lambda function name."
  value       = module.ingestion_pipeline.function_name
}

output "ingestion_dlq_url" {
  description = "Ingestion SQS Dead-Letter Queue URL."
  value       = module.ingestion_pipeline.dlq_url
}

output "alerts_topic_arn" {
  description = "SNS alerts topic ARN."
  value       = module.ingestion_pipeline.alerts_topic_arn
}

output "ssm_parameter_prefix" {
  description = "SSM Parameter Store prefix for out-of-band secrets."
  value       = local.ssm_prefix
}

output "custom_domain_enabled" {
  description = "Whether a custom domain is configured."
  value       = local.custom_domain_enabled
}

output "frontend_runtime_config" {
  description = "Environment variables injected into the Vite frontend build."
  value = {
    VITE_AWS_REGION           = var.aws_region
    VITE_API_BASE_URL         = module.api_lambda.base_url
    VITE_COGNITO_USER_POOL_ID = module.cognito_auth.user_pool_id
    VITE_COGNITO_CLIENT_ID    = module.cognito_auth.user_pool_client_id
  }
}
