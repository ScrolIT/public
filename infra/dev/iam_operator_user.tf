data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  partition  = data.aws_partition.current.partition

  instance_id_parameter_arn = "arn:${local.partition}:ssm:${var.region}:${local.account_id}:parameter/${var.project}/${var.stage}/instance-id"
}

# Human operator who opens shells on the dev server. It has no login profile,
# so the web console is closed to it. Its access key is issued outside
# Terraform by create-operator-access-key.sh, so the secret never reaches the
# state file.
resource "aws_iam_user" "dev_operator" {
  name = "${var.project}-${var.stage}-operator"

  # The access key is not managed here, and IAM refuses to delete a user that
  # still has one. This lets `terraform destroy` delete it along with the user.
  force_destroy = true

  # `project`, `stage` and `managed_by` come from the provider's default_tags.
  tags = {
    Name = "${var.project}-${var.stage}-operator"
  }
}

data "aws_iam_policy_document" "dev_operator" {
  # The one parameter the wake-dev workflow reads to find the instance.
  statement {
    sid       = "SsmReadDevInstanceId"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [local.instance_id_parameter_arn]
  }

  # Session Manager access, narrowed by tag rather than instance ID so it
  # survives the instance being replaced. Both tags must match.
  statement {
    sid       = "StartSessionOnDevInstances"
    effect    = "Allow"
    actions   = ["ssm:StartSession"]
    resources = ["arn:${local.partition}:ec2:${var.region}:${local.account_id}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "ssm:resourceTag/project"
      values   = [var.project]
    }

    condition {
      test     = "StringEquals"
      variable = "ssm:resourceTag/stage"
      values   = [var.stage]
    }
  }

  # The default shell document that `aws ssm start-session` uses when none is
  # named. Without it the call is denied even with the instance allowed. Unlike
  # AWS-owned documents, it lives in this account, so the ARN carries the
  # account ID.
  statement {
    sid       = "StartSessionShellDocument"
    effect    = "Allow"
    actions   = ["ssm:StartSession"]
    resources = ["arn:${local.partition}:ssm:${var.region}:${local.account_id}:document/SSM-SessionManagerRunShell"]
  }

  # Lets the user end and resume only the sessions it started itself.
  statement {
    sid       = "ManageOwnSessions"
    effect    = "Allow"
    actions   = ["ssm:TerminateSession", "ssm:ResumeSession"]
    resources = ["arn:${local.partition}:ssm:*:*:session/$${aws:username}-*"]
  }
}

resource "aws_iam_user_policy" "dev_operator" {
  name   = "${var.project}-${var.stage}-operator"
  user   = aws_iam_user.dev_operator.name
  policy = data.aws_iam_policy_document.dev_operator.json
}
