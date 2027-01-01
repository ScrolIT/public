terraform {
  # 1.11 for write-only arguments (value_wo in news_store.tf).
  required_version = ">= 1.11.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }

  # Partial backend configuration.
  # The state bucket name is injected at init time from ../backend.hcl:
  #   terraform init -backend-config=../backend.hcl
  backend "s3" {
    key          = "dev/terraform.tfstate"
    region       = "ap-northeast-2"
    encrypt      = true
    use_lockfile = true
  }
}
