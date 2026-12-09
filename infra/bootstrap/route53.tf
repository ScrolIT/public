# Public hosted zone for the project domain, registered at gabia.
#
# The zone lives here rather than in dev/: each new zone gets a new set of
# four name servers, and those have to be entered at gabia by hand. Keeping it
# out of dev/ means a destroy and re-apply of dev/ leaves the delegation
# intact. dev/ looks the zone up by name and only adds records to it.
resource "aws_route53_zone" "main" {
  name = var.domain_name

  tags = {
    Name = var.domain_name
  }
}
