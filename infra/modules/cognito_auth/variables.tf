variable "name_prefix" {
  description = "Resource name prefix."
  type        = string
}

variable "aws_region" {
  description = "AWS region where the Cognito User Pool is deployed."
  type        = string
}

variable "owner_email" {
  description = "Email address of the single personal owner user."
  type        = string
}
