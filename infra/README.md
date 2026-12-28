# Release Radar — Infrastructure Operations Runbook

All AWS resources are deployed to **`eu-west-2` (London)** by default, with the sole exception of the CloudFront ACM certificate when a custom domain is enabled (AWS requires CloudFront certificates in `us-east-1`).

---

## 1. Prerequisites

- **Terraform** `>= 1.10.0` (tested on `1.17.3`)
- **AWS CLI** `>= 2.15`
- **AWS IAM Identity Center (SSO)** configured with an administrative/deployment permission set (no IAM Users or static access keys).

Log in locally via SSO before running any Terraform or SSM commands:

```bash
aws configure sso --profile release-radar
aws sso login --profile release-radar
export AWS_PROFILE=release-radar
```

---

## 2. One-Time Bootstrap (`infra/bootstrap`)

`infra/bootstrap` creates:
- The encrypted, versioned S3 bucket for Terraform remote state (`release-radar-tfstate-<account_id>`).
- The workload IAM permissions boundary policy (`release-radar-workload-boundary`).
- The GitHub Actions OIDC provider and two CI roles (`release-radar-github-deploy` and `release-radar-github-plan`).

```bash
cd infra/bootstrap
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars if your GitHub repo or region differs
terraform init
terraform apply
```

Capture the outputs:

```bash
terraform output -json github_repository_variables
```

*(Optional)* After the first apply, you can migrate bootstrap's own local state into the new S3 bucket by uncommenting the `backend "s3"` block in `infra/bootstrap/backend.tf` (filling in your bucket name) and running `terraform init -migrate-state`.

---

## 3. GitHub Repository & Environment Setup

In your GitHub repository settings:

1. Create a **Deployment Environment** named **`production`** (recommended: add a deployment branch rule restricting it to `main`).
2. Add the following **Repository Variables** (Settings -> Secrets and variables -> Actions -> Variables):

| Variable | Required | Source |
| :--- | :--- | :--- |
| `AWS_DEPLOY_ROLE_ARN` | Yes | `terraform output` from `infra/bootstrap` |
| `AWS_PLAN_ROLE_ARN` | Yes | `terraform output` from `infra/bootstrap` |
| `TF_STATE_BUCKET` | Yes | `terraform output` from `infra/bootstrap` |
| `OWNER_EMAIL` | Yes | Your personal email for the single Cognito user |
| `ALARM_EMAIL` | No | Optional email for CloudWatch DLQ/Lambda error alerts |

---

## 4. First Production Deploy (`infra/environments/prod`)

You can deploy via GitHub Actions (push to `main` or `workflow_dispatch` on `Deploy`) or locally under SSO:

```bash
cd infra/environments/prod
cp backend.hcl.example backend.hcl
# Set bucket = "<your TF_STATE_BUCKET>" in backend.hcl

terraform init -backend-config=backend.hcl
TF_VAR_owner_email="you@example.com" terraform apply
```

---

## 5. Seed External API Secrets (Out-of-Band)

Secrets are **never** stored in Terraform state. After the first deploy, populate SSM Parameter Store (`SecureString`) using your SSO session:

```bash
./scripts/seed-ssm-secrets.sh --env prod --region eu-west-2 --profile release-radar
```

Parameters skipped with Enter are initialized to `UNCONFIGURED` if missing so Lambda startup never fails on missing parameters.

---

## 6. First Cognito Login

Terraform creates the single owner user (`aws_cognito_user.owner`) and Cognito emails a temporary password to `owner_email`.

- Sign in through the PWA (Phase 4 handles the `NEW_PASSWORD_REQUIRED` challenge), **or**
- Set a permanent password via AWS CLI:

```bash
aws cognito-idp admin-set-user-password \
  --user-pool-id "$(terraform -chdir=infra/environments/prod output -raw cognito_user_pool_id)" \
  --username "you@example.com" \
  --password "<your-strong-password>" \
  --permanent \
  --region eu-west-2
```

---

## 7. Enabling a Custom Domain (Placeholder)

`infra/environments/prod/terraform.tfvars` ships with `domain_name = null` and `route53_zone_id = null`. When you are ready:

1. Register a domain and create a **Route 53 Hosted Zone** (~\$0.50/month — the only non-free AWS item).
2. Set both `domain_name` (e.g. `"radar.yourdomain.com"`) and `route53_zone_id` in `infra/environments/prod/terraform.tfvars`.
3. Run `terraform apply`. Terraform will provision:
   - A `us-east-1` ACM certificate for `domain_name` (CloudFront requirement) + DNS validation records.
   - A `eu-west-2` ACM certificate for `api.<domain_name>` (API Gateway HTTP API) + DNS validation records.
   - CloudFront aliases, API Gateway custom domain mapping, and Route 53 `A`/`AAAA` alias records.

---

## 8. Security Model Summary

- **Workload Permissions Boundary:** Every Lambda and Scheduler role in `prod` lives under `/release-radar/workload/` and is constrained by `release-radar-workload-boundary`.
- **CI/CD Least Privilege:** The `deploy` role can only manage workload roles under `/release-radar/workload/*` that carry the boundary, and has **zero** SSM parameter permissions. The `plan` role uses `ReadOnlyAccess` with explicit `Deny` on `ssm:GetParameter*` and DynamoDB data reads.

---

## 9. Destroy Caveats

The following safeguards prevent accidental data loss and must be explicitly disabled before a full teardown:
- **DynamoDB:** `deletion_protection_enabled = true`
- **Cognito User Pool:** `deletion_protection = "ACTIVE"`
- **Bootstrap State Bucket:** `lifecycle { prevent_destroy = true }`
