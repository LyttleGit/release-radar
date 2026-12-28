# CloudFront requires ACM certificates in us-east-1.
resource "aws_acm_certificate" "frontend" {
  provider          = aws.us_east_1
  domain_name       = var.frontend_domain_name
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "frontend_validation" {
  for_each = toset([var.frontend_domain_name])

  allow_overwrite = true
  name            = one(aws_acm_certificate.frontend.domain_validation_options).resource_record_name
  records         = [one(aws_acm_certificate.frontend.domain_validation_options).resource_record_value]
  ttl             = 60
  type            = one(aws_acm_certificate.frontend.domain_validation_options).resource_record_type
  zone_id         = var.route53_zone_id
}

resource "aws_acm_certificate_validation" "frontend" {
  provider                = aws.us_east_1
  certificate_arn         = aws_acm_certificate.frontend.arn
  validation_record_fqdns = [for record in aws_route53_record.frontend_validation : record.fqdn]
}

# Regional ACM certificate for API Gateway HTTP API (eu-west-2).
resource "aws_acm_certificate" "api" {
  domain_name       = var.api_domain_name
  validation_method = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "api_validation" {
  for_each = toset([var.api_domain_name])

  allow_overwrite = true
  name            = one(aws_acm_certificate.api.domain_validation_options).resource_record_name
  records         = [one(aws_acm_certificate.api.domain_validation_options).resource_record_value]
  ttl             = 60
  type            = one(aws_acm_certificate.api.domain_validation_options).resource_record_type
  zone_id         = var.route53_zone_id
}

resource "aws_acm_certificate_validation" "api" {
  certificate_arn         = aws_acm_certificate.api.arn
  validation_record_fqdns = [for record in aws_route53_record.api_validation : record.fqdn]
}
