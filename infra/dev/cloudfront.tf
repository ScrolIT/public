# Public entry point for the dev server.
#
# The VPC origin reaches the instance on its private IP through an ENI that
# CloudFront places in the subnet, so the address that changes on every
# stop/start or hibernate/resume never appears in any of this. While the
# instance is stopped or hibernated, CloudFront answers with a 5xx.

data "aws_cloudfront_cache_policy" "caching_disabled" {
  name = "Managed-CachingDisabled"
}

# Forwards every viewer header, cookie and query string. The Host header is
# left out so the origin sees its own name rather than the alias.
data "aws_cloudfront_origin_request_policy" "all_viewer_except_host_header" {
  name = "Managed-AllViewerExceptHostHeader"
}

# Refers to the instance by ARN, so replacing the instance (a new AMI, for
# one) updates this origin, and that takes up to about 15 minutes to deploy.
resource "aws_cloudfront_vpc_origin" "dev_server" {
  vpc_origin_endpoint_config {
    name                   = "${var.project}-${var.stage}-server"
    arn                    = aws_instance.dev_server.arn
    http_port              = var.origin_http_port
    https_port             = 443
    origin_protocol_policy = "http-only"

    # Required by the API even for http-only.
    origin_ssl_protocols {
      items    = ["TLSv1.2"]
      quantity = 1
    }
  }

  tags = {
    Name = "${var.project}-${var.stage}-server"
  }
}

resource "aws_cloudfront_distribution" "dev" {
  enabled         = true
  comment         = "${var.project}-${var.stage}"
  aliases         = [local.fqdn]
  price_class     = "PriceClass_200" # includes Korea
  http_version    = "http2and3"
  is_ipv6_enabled = true

  origin {
    origin_id   = "${var.project}-${var.stage}-server"
    domain_name = aws_instance.dev_server.private_dns

    vpc_origin_config {
      vpc_origin_id = aws_cloudfront_vpc_origin.dev_server.id
    }
  }

  # A dev API: nothing is cached and every request goes to the instance.
  default_cache_behavior {
    target_origin_id         = "${var.project}-${var.stage}-server"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    cache_policy_id          = data.aws_cloudfront_cache_policy.caching_disabled.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer_except_host_header.id
    compress                 = true
  }

  viewer_certificate {
    acm_certificate_arn      = aws_acm_certificate_validation.dev.certificate_arn
    ssl_support_method       = "sni-only"
    minimum_protocol_version = "TLSv1.2_2021"
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  tags = {
    Name = "${var.project}-${var.stage}-cdn"
  }
}
