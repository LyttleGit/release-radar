data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  name_prefix              = "${var.project_name}-${var.environment}"
  account_id               = data.aws_caller_identity.current.account_id
  partition                = data.aws_partition.current.partition
  ssm_prefix               = "/${var.project_name}/${var.environment}"
  permissions_boundary_arn = "arn:${local.partition}:iam::${local.account_id}:policy/${var.project_name}/${var.permissions_boundary_policy_name}"
  role_path                = "/${var.project_name}/workload/"
  http_user_agent          = coalesce(var.http_user_agent, "ReleaseRadar/${var.app_version} ( https://github.com/${var.github_repository} )")

  custom_domain_enabled = var.domain_name != null
  api_domain_name       = local.custom_domain_enabled ? "api.${var.domain_name}" : null

  # Wildcard execute-api avoids a circular dependency between CloudFront and API Gateway.
  content_security_policy = join("; ", [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: https:",
    "font-src 'self' data:",
    "connect-src 'self' https://*.execute-api.${var.aws_region}.amazonaws.com https://cognito-idp.${var.aws_region}.amazonaws.com${local.custom_domain_enabled ? " https://${local.api_domain_name}" : ""}",
    "manifest-src 'self'",
    "worker-src 'self'",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
  ])
}

module "dynamodb" {
  source = "../../modules/dynamodb"

  table_name = local.name_prefix
}

module "cognito_auth" {
  source = "../../modules/cognito_auth"

  name_prefix = local.name_prefix
  aws_region  = var.aws_region
  owner_email = var.owner_email
}

module "custom_domain" {
  count  = local.custom_domain_enabled ? 1 : 0
  source = "../../modules/custom_domain"

  providers = {
    aws           = aws
    aws.us_east_1 = aws.us_east_1
  }

  frontend_domain_name = var.domain_name
  api_domain_name      = local.api_domain_name
  route53_zone_id      = var.route53_zone_id
}

module "frontend_cdn" {
  source = "../../modules/frontend_cdn"

  name_prefix             = local.name_prefix
  bucket_name             = "${local.name_prefix}-frontend-${local.account_id}"
  aliases                 = local.custom_domain_enabled ? [var.domain_name] : []
  acm_certificate_arn     = one(module.custom_domain[*].frontend_certificate_arn)
  route53_zone_id         = var.route53_zone_id
  price_class             = var.frontend_price_class
  content_security_policy = local.content_security_policy
}

data "archive_file" "backend" {
  type             = "zip"
  source_dir       = "${path.root}/../../../backend/src"
  output_path      = "${path.root}/.build/backend.zip"
  output_file_mode = "0644"
}

module "ingestion_pipeline" {
  source = "../../modules/ingestion_pipeline"

  name_prefix              = local.name_prefix
  account_id               = local.account_id
  partition                = local.partition
  aws_region               = var.aws_region
  environment              = var.environment
  lambda_zip_path          = data.archive_file.backend.output_path
  lambda_zip_hash          = data.archive_file.backend.output_base64sha256
  table_name               = module.dynamodb.table_name
  table_arn                = module.dynamodb.table_arn
  ssm_prefix               = local.ssm_prefix
  owner_user_id            = module.cognito_auth.owner_sub
  http_user_agent          = local.http_user_agent
  schedule_expression      = var.ingestion_schedule_expression
  schedule_timezone        = var.ingestion_schedule_timezone
  log_retention_days       = var.log_retention_days
  permissions_boundary_arn = local.permissions_boundary_arn
  role_path                = local.role_path
  alarm_email              = var.alarm_email
}

module "api_lambda" {
  source = "../../modules/api_lambda"

  name_prefix             = local.name_prefix
  account_id              = local.account_id
  partition               = local.partition
  aws_region              = var.aws_region
  environment             = var.environment
  lambda_zip_path         = data.archive_file.backend.output_path
  lambda_zip_hash         = data.archive_file.backend.output_base64sha256
  table_name              = module.dynamodb.table_name
  table_arn               = module.dynamodb.table_arn
  ssm_prefix              = local.ssm_prefix
  owner_user_id           = module.cognito_auth.owner_sub
  ingestion_function_name = module.ingestion_pipeline.function_name
  ingestion_function_arn  = module.ingestion_pipeline.function_arn
  cognito_issuer_url      = module.cognito_auth.issuer_url
  cognito_client_id       = module.cognito_auth.user_pool_client_id
  cors_allowed_origins = distinct(concat(
    ["https://${module.frontend_cdn.distribution_domain_name}"],
    local.custom_domain_enabled ? ["https://${var.domain_name}"] : [],
    var.cors_extra_origins,
  ))
  throttle_rate_limit      = var.api_throttle_rate_limit
  throttle_burst_limit     = var.api_throttle_burst_limit
  log_retention_days       = var.log_retention_days
  permissions_boundary_arn = local.permissions_boundary_arn
  role_path                = local.role_path
  custom_domain_name       = local.api_domain_name
  certificate_arn          = one(module.custom_domain[*].api_certificate_arn)
  route53_zone_id          = var.route53_zone_id
}
