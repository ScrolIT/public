provider "aws" {
  region = var.region

  # Applied to every taggable resource in this configuration.
  default_tags {
    tags = {
      project    = var.project
      stage      = var.stage
      managed_by = "terraform"
    }
  }
}

# CloudFront only accepts viewer certificates from us-east-1, so the ACM
# certificate in acm.tf is created through this provider.
provider "aws" {
  alias  = "us_east_1"
  region = "us-east-1"

  default_tags {
    tags = {
      project    = var.project
      stage      = var.stage
      managed_by = "terraform"
    }
  }
}
