provider "aws" {
  region = var.region

  default_tags {
    tags = {
      project    = var.project
      stage      = var.stage
      managed_by = "terraform"
    }
  }
}
