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

  mock_resource "aws_s3_bucket" {
    defaults = {
      arn = "arn:aws:s3:::release-radar-tfstate-123456789012"
      id  = "release-radar-tfstate-123456789012"
    }
  }

  mock_resource "aws_iam_policy" {
    defaults = {
      arn = "arn:aws:iam::123456789012:policy/release-radar/mock-policy"
    }
  }
}

run "bootstrap_oidc_and_policies" {
  command = apply

  assert {
    condition     = output.oidc_subjects.deploy == "repo:LyttleGit/release-radar:environment:production"
    error_message = "Deploy OIDC subject must match production environment."
  }

  assert {
    condition     = output.oidc_subjects.plan == "repo:LyttleGit/release-radar:pull_request"
    error_message = "Plan OIDC subject must match pull_request."
  }
}
