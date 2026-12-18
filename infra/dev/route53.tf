# dev.<domain> points at the distribution. Alias records to CloudFront are
# free to query and need no TTL, and the distribution's address never changes
# with the instance's.
resource "aws_route53_record" "dev" {
  for_each = toset(["A", "AAAA"])

  zone_id = data.aws_route53_zone.main.zone_id
  name    = local.fqdn
  type    = each.value

  alias {
    name                   = aws_cloudfront_distribution.dev.domain_name
    zone_id                = aws_cloudfront_distribution.dev.hosted_zone_id
    evaluate_target_health = false
  }
}
