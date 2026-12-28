variable "frontend_domain_name" {
  description = "FQDN for the CloudFront frontend distribution."
  type        = string
}

variable "api_domain_name" {
  description = "FQDN for the API Gateway HTTP API custom domain."
  type        = string
}

variable "route53_zone_id" {
  description = "Route 53 hosted zone ID for DNS validation."
  type        = string
}
