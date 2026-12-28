output "user_pool_id" {
  description = "Cognito User Pool ID."
  value       = aws_cognito_user_pool.this.id
}

output "user_pool_arn" {
  description = "Cognito User Pool ARN."
  value       = aws_cognito_user_pool.this.arn
}

output "user_pool_client_id" {
  description = "Cognito App Client ID."
  value       = aws_cognito_user_pool_client.web.id
}

output "issuer_url" {
  description = "OIDC issuer URL for JWT authorizer validation."
  value       = "https://cognito-idp.${var.aws_region}.amazonaws.com/${aws_cognito_user_pool.this.id}"
}

output "owner_sub" {
  description = "Cognito sub of the single owner user."
  value       = aws_cognito_user.owner.sub
}
