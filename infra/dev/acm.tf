locals {
  # e.g. "dev.scroll-it.site"
  fqdn = "${var.subdomain}.${var.domain_name}"
}

# Created in bootstrap/route53.tf; dev/ only adds records to it.
data "aws_route53_zone" "main" {
  name         = var.domain_name
  private_zone = false
}

# Viewer certificate for the CloudFront distribution.
resource "aws_acm_certificate" "dev" {
  provider = aws.us_east_1

  domain_name       = local.fqdn
  validation_method = "DNS"

  # The distribution holds on to the certificate, so a replacement has to be
  # issued and swapped in before the old one can be deleted.
  lifecycle {
    create_before_destroy = true
  }

  tags = {
    Name = "${var.project}-${var.stage}-cert"
  }
}

resource "aws_route53_record" "cert_validation" {
  for_each = {
    for o in aws_acm_certificate.dev.domain_validation_options : o.domain_name => {
      name   = o.resource_record_name
      type   = o.resource_record_type
      record = o.resource_record_value
    }
  }

  zone_id         = data.aws_route53_zone.main.zone_id
  name            = each.value.name
  type            = each.value.type
  records         = [each.value.record]
  ttl             = 300
  allow_overwrite = true
}

# Blocks until ACM sees the validation record, which only happens once gabia
# delegates the domain to the zone's name servers. Before that, this waits
# out its timeout and fails the apply.
resource "aws_acm_certificate_validation" "dev" {
  provider = aws.us_east_1

  certificate_arn         = aws_acm_certificate.dev.arn
  validation_record_fqdns = [for r in aws_route53_record.cert_validation : r.fqdn]
}
