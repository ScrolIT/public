resource "aws_security_group" "dev_server" {
  name = "${var.project}-${var.stage}-server-sg"
  # Outdated (inbound is now HTTP from CloudFront only, see below), but a new
  # description forces a replacement of the group, which cannot be deleted
  # while the instance still uses it.
  description = "Allow HTTPS inbound to the dev server"
  vpc_id      = aws_vpc.main.id

  tags = {
    Name = "${var.project}-${var.stage}-server-sg"
  }
}

# AWS-managed list of the addresses CloudFront uses to reach origins.
data "aws_ec2_managed_prefix_list" "cloudfront_origin_facing" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

# The only inbound path: CloudFront, through the VPC origin in cloudfront.tf.
# The public IP stays on the instance for outbound traffic, but nothing else
# can connect to it. A prefix list counts as its max entries (about 55)
# against the per-group rule quota of 60, so this rule leaves little room for
# another prefix-list rule in the same group.
resource "aws_vpc_security_group_ingress_rule" "http_from_cloudfront" {
  security_group_id = aws_security_group.dev_server.id
  description       = "HTTP from CloudFront"
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront_origin_facing.id
  from_port         = var.origin_http_port
  to_port           = var.origin_http_port
  ip_protocol       = "tcp"
}

resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.dev_server.id
  description       = "Allow all outbound"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}
