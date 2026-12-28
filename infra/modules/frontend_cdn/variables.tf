variable "name_prefix" {
  description = "Resource name prefix."
  type        = string
}

variable "bucket_name" {
  description = "Private S3 bucket name for frontend static assets."
  type        = string
}

variable "aliases" {
  description = "Optional custom domain aliases for CloudFront."
  type        = list(string)
  default     = []
}

variable "acm_certificate_arn" {
  description = "Optional us-east-1 ACM certificate ARN for custom domain aliases."
  type        = string
  default     = null
}

variable "route53_zone_id" {
  description = "Optional Route 53 hosted zone ID for alias records."
  type        = string
  default     = null
}

variable "price_class" {
  description = "CloudFront price class."
  type        = string
  default     = "PriceClass_100"
}

variable "content_security_policy" {
  description = "Content-Security-Policy header value."
  type        = string
}
