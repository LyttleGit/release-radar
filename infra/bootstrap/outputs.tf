output "state_bucket_name" {
  description = "S3 bucket name for Terraform remote state."
  value       = aws_s3_bucket.tfstate.id
}

output "permissions_boundary_arn" {
  description = "Workload IAM permissions boundary policy ARN."
  value       = aws_iam_policy.workload_boundary.arn
}

output "deploy_role_arn" {
  description = "GitHub Actions deploy role ARN."
  value       = module.github_oidc.deploy_role_arn
}

output "plan_role_arn" {
  description = "GitHub Actions PR plan role ARN."
  value       = module.github_oidc.plan_role_arn
}

output "oidc_subjects" {
  description = "OIDC subject claims for deploy and plan roles."
  value       = module.github_oidc.oidc_subjects
}

output "github_repository_variables" {
  description = "Ready-to-paste GitHub repository variables."
  value = {
    AWS_DEPLOY_ROLE_ARN = module.github_oidc.deploy_role_arn
    AWS_PLAN_ROLE_ARN   = module.github_oidc.plan_role_arn
    TF_STATE_BUCKET     = aws_s3_bucket.tfstate.id
  }
}
