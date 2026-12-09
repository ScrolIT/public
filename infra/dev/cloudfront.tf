# Public entry point for the dev environment (frontend SPA + backend API).
#
# Backend paths (/api/*, /internal/*, /actuator/*) go to the EC2 instance's
# private IP through a VPC origin ENI that CloudFront places in the subnet, so
# the public IP that changes on stop/start or hibernate/resume never appears
# here. While the instance is stopped or hibernated, backend paths answer with
# a 5xx while static frontend assets keep serving from S3 (frontend.tf).

locals {
  server_origin_id = "${var.project}-${var.stage}-server"

  # Every path served by Spring Boot (SecurityConfig.java and news_store.tf).
  # Ordered behaviors run before default_cache_behavior so these paths bypass
  # the S3 origin and the SPA rewrite function.
  backend_path_patterns = [
    "/api/*",
    "/internal/*",
    "/actuator/*",
  ]
}

data "aws_cloudfront_cache_policy" "caching_disabled" {
  name = "Managed-CachingDisabled"
}

data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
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
    name                   = local.server_origin_id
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
    Name = local.server_origin_id
  }
}

resource "aws_cloudfront_distribution" "dev" {
  enabled             = true
  comment             = "${var.project}-${var.stage}"
  aliases             = [local.fqdn]
  default_root_object = "index.html"
  price_class         = "PriceClass_200" # includes Korea
  http_version        = "http2and3"
  is_ipv6_enabled     = true

  origin {
    origin_id   = local.server_origin_id
    domain_name = aws_instance.dev_server.private_dns

    vpc_origin_config {
      vpc_origin_id = aws_cloudfront_vpc_origin.dev_server.id
    }
  }

  origin {
    origin_id                = local.frontend_origin_id
    domain_name              = aws_s3_bucket.frontend.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.frontend.id
  }

  # Backend API, internal store endpoint, and actuator: never cached.
  dynamic "ordered_cache_behavior" {
    for_each = local.backend_path_patterns
    content {
      path_pattern             = ordered_cache_behavior.value
      target_origin_id         = local.server_origin_id
      viewer_protocol_policy   = "redirect-to-https"
      allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
      cached_methods           = ["GET", "HEAD"]
      cache_policy_id          = data.aws_cloudfront_cache_policy.caching_disabled.id
      origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all_viewer_except_host_header.id
      compress                 = true
    }
  }

  # Frontend SPA and static assets served from S3 through OAC.
  default_cache_behavior {
    target_origin_id       = local.frontend_origin_id
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD", "OPTIONS"]
    cached_methods         = ["GET", "HEAD"]
    cache_policy_id        = data.aws_cloudfront_cache_policy.caching_optimized.id
    compress               = true

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.frontend_spa_rewrite.arn
    }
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
