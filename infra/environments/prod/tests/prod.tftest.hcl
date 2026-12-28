mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = {
      account_id = "123456789012"
    }
  }

  mock_data "aws_partition" {
    defaults = {
      partition = "aws"
    }
  }

  mock_resource "aws_cloudfront_distribution" {
    defaults = {
      arn            = "arn:aws:cloudfront::123456789012:distribution/EXAMPLE"
      domain_name    = "d111111abcdef8.cloudfront.net"
      hosted_zone_id = "Z2FDTNDATAQYW2"
    }
  }

  mock_resource "aws_cognito_user" {
    defaults = {
      sub = "00000000-0000-0000-0000-000000000000"
    }
  }

  mock_resource "aws_iam_role" {
    defaults = {
      arn = "arn:aws:iam::123456789012:role/release-radar/workload/mock-role"
    }
  }

  mock_resource "aws_cloudwatch_log_group" {
    defaults = {
      arn = "arn:aws:logs:eu-west-2:123456789012:log-group:/aws/mock"
    }
  }

  mock_resource "aws_sns_topic" {
    defaults = {
      arn = "arn:aws:sns:eu-west-2:123456789012:release-radar-prod-alerts"
    }
  }

  mock_resource "aws_sqs_queue" {
    defaults = {
      arn = "arn:aws:sqs:eu-west-2:123456789012:release-radar-prod-ingestion-dlq"
    }
  }

  mock_resource "aws_lambda_function" {
    defaults = {
      arn        = "arn:aws:lambda:eu-west-2:123456789012:function:release-radar-prod-mock"
      invoke_arn = "arn:aws:apigateway:eu-west-2:lambda:path/2015-03-31/functions/arn:aws:lambda:eu-west-2:123456789012:function:release-radar-prod-mock/invocations"
    }
  }

  mock_resource "aws_acm_certificate" {
    defaults = {
      arn                       = "arn:aws:acm:eu-west-2:123456789012:certificate/00000000-0000-0000-0000-000000000000"
      domain_validation_options = []
    }
  }

  mock_resource "aws_acm_certificate_validation" {
    defaults = {
      certificate_arn = "arn:aws:acm:eu-west-2:123456789012:certificate/00000000-0000-0000-0000-000000000000"
    }
  }

  mock_resource "aws_apigatewayv2_api" {
    defaults = {
      execution_arn = "arn:aws:execute-api:eu-west-2:123456789012:abc123def4"
      api_endpoint  = "https://abc123def4.execute-api.eu-west-2.amazonaws.com"
    }
  }
}

mock_provider "aws" {
  alias = "us_east_1"
}

variables {
  owner_email = "owner@example.com"
}

run "default_no_custom_domain" {
  command = apply

  assert {
    condition     = output.custom_domain_enabled == false
    error_message = "custom_domain_enabled should default to false."
  }

  assert {
    condition     = output.site_url == "https://d111111abcdef8.cloudfront.net"
    error_message = "site_url should fall back to CloudFront domain when custom domain is disabled."
  }

  assert {
    condition     = output.aws_region == "eu-west-2"
    error_message = "Default region must be eu-west-2."
  }
}

run "with_custom_domain" {
  command = apply

  variables {
    domain_name     = "radar.example.com"
    route53_zone_id = "Z0123456789ABCDEFGHIJ"
  }

  override_resource {
    target = module.custom_domain[0].aws_acm_certificate.frontend
    values = {
      arn = "arn:aws:acm:us-east-1:123456789012:certificate/11111111-1111-1111-1111-111111111111"
      domain_validation_options = [{
        domain_name           = "radar.example.com"
        resource_record_name  = "_abc.radar.example.com."
        resource_record_type  = "CNAME"
        resource_record_value = "_xyz.acm-validations.aws."
      }]
    }
  }

  override_resource {
    target = module.custom_domain[0].aws_acm_certificate.api
    values = {
      arn = "arn:aws:acm:eu-west-2:123456789012:certificate/22222222-2222-2222-2222-222222222222"
      domain_validation_options = [{
        domain_name           = "api.radar.example.com"
        resource_record_name  = "_def.api.radar.example.com."
        resource_record_type  = "CNAME"
        resource_record_value = "_uvw.acm-validations.aws."
      }]
    }
  }

  assert {
    condition     = output.custom_domain_enabled == true
    error_message = "custom_domain_enabled should be true when domain_name and route53_zone_id are set."
  }

  assert {
    condition     = output.site_url == "https://radar.example.com"
    error_message = "site_url should use the custom domain."
  }

  assert {
    condition     = output.api_base_url == "https://api.radar.example.com"
    error_message = "api_base_url should use api.<domain_name>."
  }
}

run "domain_requires_zone" {
  command = plan

  variables {
    domain_name     = "radar.example.com"
    route53_zone_id = null
  }

  expect_failures = [var.route53_zone_id]
}
