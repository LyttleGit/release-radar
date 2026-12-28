output "oidc_provider_arn" {
  description = "GitHub Actions OIDC provider ARN."
  value       = local.oidc_provider_arn
}

output "deploy_role_arn" {
  description = "IAM role ARN assumed by GitHub Actions deploy workflow."
  value       = aws_iam_role.deploy.arn
}

output "plan_role_arn" {
  description = "IAM role ARN assumed by GitHub Actions PR plan workflow."
  value       = aws_iam_role.plan.arn
}

output "oidc_subjects" {
  description = "Expected OIDC sub claims for deploy and plan roles."
  value = {
    deploy = local.deploy_subject
    plan   = local.plan_subject
  }
}
