locals {
  oidc_url       = "https://token.actions.githubusercontent.com"
  deploy_subject = "repo:${var.github_repository}:environment:${var.github_environment}"
  plan_subject   = "repo:${var.github_repository}:pull_request"

  oidc_provider_arn = var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : data.aws_iam_openid_connect_provider.existing[0].arn

  deploy_state_storage_data_doc = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "StateBucketList"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = var.state_bucket_arn
      },
      {
        Sid    = "StateObjectsRW"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
        ]
        Resource = "${var.state_bucket_arn}/${var.state_key_prefix}/*"
      },
      {
        Sid    = "FrontendBucketManage"
        Effect = "Allow"
        Action = ["s3:*"]
        Resource = [
          "arn:${var.partition}:s3:::${var.name_prefix}-*-frontend-*",
          "arn:${var.partition}:s3:::${var.name_prefix}-*-frontend-*/*",
        ]
      },
      {
        Sid    = "DynamoDBManage"
        Effect = "Allow"
        Action = ["dynamodb:*"]
        Resource = [
          "arn:${var.partition}:dynamodb:${var.aws_region}:${var.account_id}:table/${var.name_prefix}-*",
          "arn:${var.partition}:dynamodb:${var.aws_region}:${var.account_id}:table/${var.name_prefix}-*/index/*",
        ]
      },
      {
        Sid      = "SQSManage"
        Effect   = "Allow"
        Action   = ["sqs:*"]
        Resource = "arn:${var.partition}:sqs:${var.aws_region}:${var.account_id}:${var.name_prefix}-*"
      },
      {
        Sid      = "SNSManage"
        Effect   = "Allow"
        Action   = ["sns:*"]
        Resource = "arn:${var.partition}:sns:${var.aws_region}:${var.account_id}:${var.name_prefix}-*"
      },
      {
        Sid    = "CloudWatchAlarms"
        Effect = "Allow"
        Action = [
          "cloudwatch:PutMetricAlarm",
          "cloudwatch:DeleteAlarms",
          "cloudwatch:TagResource",
          "cloudwatch:UntagResource",
          "cloudwatch:ListTagsForResource",
        ]
        Resource = "arn:${var.partition}:cloudwatch:${var.aws_region}:${var.account_id}:alarm:${var.name_prefix}-*"
      },
      {
        Sid      = "CloudWatchDescribeAlarms"
        Effect   = "Allow"
        Action   = ["cloudwatch:DescribeAlarms"]
        Resource = "*"
      },
      {
        Sid    = "CloudWatchLogsManage"
        Effect = "Allow"
        Action = ["logs:*"]
        Resource = [
          "arn:${var.partition}:logs:${var.aws_region}:${var.account_id}:log-group:/aws/lambda/${var.name_prefix}-*",
          "arn:${var.partition}:logs:${var.aws_region}:${var.account_id}:log-group:/aws/lambda/${var.name_prefix}-*:*",
          "arn:${var.partition}:logs:${var.aws_region}:${var.account_id}:log-group:/aws/apigateway/${var.name_prefix}-*",
          "arn:${var.partition}:logs:${var.aws_region}:${var.account_id}:log-group:/aws/apigateway/${var.name_prefix}-*:*",
        ]
      },
      {
        Sid      = "CloudWatchLogsDescribe"
        Effect   = "Allow"
        Action   = ["logs:DescribeLogGroups"]
        Resource = "arn:${var.partition}:logs:${var.aws_region}:${var.account_id}:log-group:*"
      },
      {
        Sid    = "APIGatewayLogDelivery"
        Effect = "Allow"
        Action = [
          "logs:CreateLogDelivery",
          "logs:GetLogDelivery",
          "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery",
          "logs:ListLogDeliveries",
          "logs:PutResourcePolicy",
          "logs:DescribeResourcePolicies",
        ]
        Resource = "*"
      },
    ]
  })

  deploy_compute_edge_doc = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "LambdaManage"
        Effect = "Allow"
        Action = ["lambda:*"]
        Resource = [
          "arn:${var.partition}:lambda:${var.aws_region}:${var.account_id}:function:${var.name_prefix}-*",
          "arn:${var.partition}:lambda:${var.aws_region}:${var.account_id}:function:${var.name_prefix}-*:*",
        ]
      },
      {
        Sid    = "APIGatewayManage"
        Effect = "Allow"
        Action = ["apigateway:*"]
        Resource = [
          "arn:${var.partition}:apigateway:${var.aws_region}::/apis",
          "arn:${var.partition}:apigateway:${var.aws_region}::/apis/*",
          "arn:${var.partition}:apigateway:${var.aws_region}::/domainnames",
          "arn:${var.partition}:apigateway:${var.aws_region}::/domainnames/*",
          "arn:${var.partition}:apigateway:${var.aws_region}::/tags/*",
        ]
      },
      {
        Sid    = "SchedulerManage"
        Effect = "Allow"
        Action = ["scheduler:*"]
        Resource = [
          "arn:${var.partition}:scheduler:${var.aws_region}:${var.account_id}:schedule-group/${var.name_prefix}-*",
          "arn:${var.partition}:scheduler:${var.aws_region}:${var.account_id}:schedule/${var.name_prefix}-*/*",
        ]
      },
      {
        Sid    = "CloudFrontManage"
        Effect = "Allow"
        Action = [
          "cloudfront:*Distribution*",
          "cloudfront:*OriginAccessControl*",
          "cloudfront:*ResponseHeadersPolic*",
          "cloudfront:*Invalidation*",
          "cloudfront:TagResource",
          "cloudfront:UntagResource",
          "cloudfront:ListTagsForResource",
          "cloudfront:GetCachePolicy",
        ]
        Resource = "*"
      },
      {
        Sid    = "ACMManage"
        Effect = "Allow"
        Action = [
          "acm:RequestCertificate",
          "acm:DescribeCertificate",
          "acm:DeleteCertificate",
          "acm:ListCertificates",
          "acm:ListTagsForCertificate",
          "acm:AddTagsToCertificate",
          "acm:RemoveTagsFromCertificate",
        ]
        Resource = "*"
      },
      {
        Sid    = "Route53ZoneManage"
        Effect = "Allow"
        Action = [
          "route53:GetHostedZone",
          "route53:ListResourceRecordSets",
          "route53:ChangeResourceRecordSets",
          "route53:ListTagsForResource",
        ]
        Resource = "arn:${var.partition}:route53:::hostedzone/*"
      },
      {
        Sid      = "Route53ChangeRead"
        Effect   = "Allow"
        Action   = ["route53:GetChange"]
        Resource = "arn:${var.partition}:route53:::change/*"
      },
    ]
  })

  deploy_iam_identity_doc = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "WorkloadRolesManage"
        Effect = "Allow"
        Action = [
          "iam:GetRole",
          "iam:ListRolePolicies",
          "iam:GetRolePolicy",
          "iam:ListAttachedRolePolicies",
          "iam:ListInstanceProfilesForRole",
          "iam:ListRoleTags",
          "iam:TagRole",
          "iam:UntagRole",
          "iam:UpdateRole",
          "iam:UpdateRoleDescription",
          "iam:UpdateAssumeRolePolicy",
          "iam:DeleteRole",
          "iam:DeleteRolePolicy",
        ]
        Resource = "arn:${var.partition}:iam::${var.account_id}:role${var.workload_role_path}*"
      },
      {
        Sid    = "WorkloadRolesCreateWithBoundary"
        Effect = "Allow"
        Action = [
          "iam:CreateRole",
          "iam:PutRolePolicy",
          "iam:AttachRolePolicy",
          "iam:DetachRolePolicy",
          "iam:PutRolePermissionsBoundary",
        ]
        Resource = "arn:${var.partition}:iam::${var.account_id}:role${var.workload_role_path}*"
        Condition = {
          StringEquals = {
            "iam:PermissionsBoundary" = var.permissions_boundary_arn
          }
        }
      },
      {
        Sid      = "WorkloadRolesPass"
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = "arn:${var.partition}:iam::${var.account_id}:role${var.workload_role_path}*"
        Condition = {
          StringEquals = {
            "iam:PassedToService" = [
              "lambda.amazonaws.com",
              "scheduler.amazonaws.com",
            ]
          }
        }
      },
      {
        Sid      = "DenyBoundaryRemoval"
        Effect   = "Deny"
        Action   = ["iam:DeleteRolePermissionsBoundary"]
        Resource = "*"
      },
      {
        Sid    = "DenyBoundaryModification"
        Effect = "Deny"
        Action = [
          "iam:CreatePolicyVersion",
          "iam:DeletePolicy",
          "iam:DeletePolicyVersion",
          "iam:SetDefaultPolicyVersion",
        ]
        Resource = var.permissions_boundary_arn
      },
      {
        Sid    = "CognitoPoolListCreate"
        Effect = "Allow"
        Action = [
          "cognito-idp:CreateUserPool",
          "cognito-idp:ListUserPools",
        ]
        Resource = "*"
      },
      {
        Sid      = "CognitoPoolManage"
        Effect   = "Allow"
        Action   = ["cognito-idp:*"]
        Resource = "arn:${var.partition}:cognito-idp:${var.aws_region}:${var.account_id}:userpool/*"
      },
    ]
  })
}

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_oidc_provider ? 1 : 0
  url            = local.oidc_url
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_openid_connect_provider" "existing" {
  count = var.create_oidc_provider ? 0 : 1
  url   = local.oidc_url
}

resource "aws_iam_role" "deploy" {
  name                 = "${var.name_prefix}-github-deploy"
  path                 = var.ci_path
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Federated = local.oidc_provider_arn
        }
        Action = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub" = local.deploy_subject
          }
        }
      }
    ]
  })
}

resource "aws_iam_policy" "deploy_state_storage_data" {
  name   = "${var.name_prefix}-deploy-state-storage-data"
  path   = var.ci_path
  policy = local.deploy_state_storage_data_doc

  lifecycle {
    precondition {
      condition     = length(local.deploy_state_storage_data_doc) <= 6144
      error_message = "deploy-state-storage-data policy exceeds IAM 6144-char managed policy limit."
    }
  }
}

resource "aws_iam_policy" "deploy_compute_edge" {
  name   = "${var.name_prefix}-deploy-compute-edge"
  path   = var.ci_path
  policy = local.deploy_compute_edge_doc

  lifecycle {
    precondition {
      condition     = length(local.deploy_compute_edge_doc) <= 6144
      error_message = "deploy-compute-edge policy exceeds IAM 6144-char managed policy limit."
    }
  }
}

resource "aws_iam_policy" "deploy_iam_identity" {
  name   = "${var.name_prefix}-deploy-iam-identity"
  path   = var.ci_path
  policy = local.deploy_iam_identity_doc

  lifecycle {
    precondition {
      condition     = length(local.deploy_iam_identity_doc) <= 6144
      error_message = "deploy-iam-identity policy exceeds IAM 6144-char managed policy limit."
    }
  }
}

resource "aws_iam_role_policy_attachment" "deploy_state_storage_data" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_state_storage_data.arn
}

resource "aws_iam_role_policy_attachment" "deploy_compute_edge" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_compute_edge.arn
}

resource "aws_iam_role_policy_attachment" "deploy_iam_identity" {
  role       = aws_iam_role.deploy.name
  policy_arn = aws_iam_policy.deploy_iam_identity.arn
}

resource "aws_iam_role" "plan" {
  name                 = "${var.name_prefix}-github-plan"
  path                 = var.ci_path
  max_session_duration = 3600

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Federated = local.oidc_provider_arn
        }
        Action = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub" = local.plan_subject
          }
        }
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "plan_readonly" {
  role       = aws_iam_role.plan.name
  policy_arn = "arn:${var.partition}:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "plan_guardrails" {
  name = "${var.name_prefix}-github-plan-guardrails"
  role = aws_iam_role.plan.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "StateBucketList"
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = var.state_bucket_arn
      },
      {
        Sid      = "StateObjectsRead"
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${var.state_bucket_arn}/${var.state_key_prefix}/*"
      },
      {
        Sid      = "CognitoUserRefresh"
        Effect   = "Allow"
        Action   = ["cognito-idp:AdminGetUser"]
        Resource = "arn:${var.partition}:cognito-idp:${var.aws_region}:${var.account_id}:userpool/*"
      },
      {
        Sid      = "DenySecrets"
        Effect   = "Deny"
        Action   = ["ssm:GetParameter*"]
        Resource = "arn:${var.partition}:ssm:${var.aws_region}:${var.account_id}:parameter/${var.name_prefix}/*"
      },
      {
        Sid    = "DenyDynamoDBData"
        Effect = "Deny"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:BatchGetItem",
          "dynamodb:Query",
          "dynamodb:Scan",
          "dynamodb:PartiQLSelect",
        ]
        Resource = [
          "arn:${var.partition}:dynamodb:${var.aws_region}:${var.account_id}:table/${var.name_prefix}-*",
          "arn:${var.partition}:dynamodb:${var.aws_region}:${var.account_id}:table/${var.name_prefix}-*/index/*",
        ]
      },
    ]
  })
}
