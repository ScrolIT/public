data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition

  oidc_url  = "https://token.actions.githubusercontent.com"
  oidc_host = "token.actions.githubusercontent.com"

  # GitHub's immutable `sub` format appends the numeric owner and repository
  # IDs to their names, so that renaming or recreating a repository cannot let
  # someone else inherit the trust. Repositories created after 2026-07-15 use
  # it by default and it cannot be disabled. Clearing the *_id variables falls
  # back to the legacy name-only format.
  # app_deploy_role.tf builds its repository reference and subjects on top of
  # owner_ref.
  owner_ref = var.github_owner_id == "" ? var.github_owner : "${var.github_owner}@${var.github_owner_id}"

  oidc_provider_arn = var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : data.aws_iam_openid_connect_provider.github[0].arn
}

# Since 2023 AWS verifies the GitHub OIDC endpoint's certificate itself, so
# thumbprint_list is left unmanaged.
resource "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 1 : 0

  url            = local.oidc_url
  client_id_list = ["sts.amazonaws.com"]

  tags = {
    Name = "github-actions-oidc"
  }
}

data "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 0 : 1

  url = local.oidc_url
}
