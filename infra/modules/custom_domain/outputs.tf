output "frontend_certificate_arn" {
  description = "Validated us-east-1 ACM certificate ARN for CloudFront."
  value       = aws_acm_certificate_validation.frontend.certificate_arn
}

output "api_certificate_arn" {
  description = "Validated regional ACM certificate ARN for API Gateway."
  value       = aws_acm_certificate_validation.api.certificate_arn
}
