output "api_id" {
  description = "API Gateway HTTP API ID."
  value       = aws_apigatewayv2_api.this.id
}

output "api_endpoint" {
  description = "Default execute-api endpoint URL."
  value       = aws_apigatewayv2_api.this.api_endpoint
}

output "base_url" {
  description = "Effective API base URL (custom domain when enabled, else execute-api endpoint)."
  value       = var.custom_domain_name != null ? "https://${var.custom_domain_name}" : aws_apigatewayv2_api.this.api_endpoint
}

output "function_name" {
  description = "API Lambda function name."
  value       = aws_lambda_function.api.function_name
}

output "function_arn" {
  description = "API Lambda function ARN."
  value       = aws_lambda_function.api.arn
}
