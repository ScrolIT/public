# GitHub Actions role for the workflows of this repository (ScrolIT/private) that
# stops and starts the dev instance and waits for it to settle.
#
# It trusts exactly the same repository, `sub` and `aud` as the app deploy
# role, so it reuses that role's trust policy document instead of repeating it.

resource "aws_iam_role" "dev_instance_power" {
  name                 = "${var.project}-github-actions-dev-instance-power"
  description          = "Assumed by GitHub Actions in ${var.github_owner}/${var.app_github_repo} to stop and start the dev instance"
  assume_role_policy   = data.aws_iam_policy_document.app_deploy_assume_role.json
  max_session_duration = 3600

  tags = {
    Name = "${var.project}-github-actions-dev-instance-power"
  }
}

data "aws_iam_policy_document" "dev_instance_power" {
  # Target instances are narrowed by tag rather than by ID, as with the app
  # deploy role's SendCommand. Instances in dev/ carry the project/stage tags
  # through the provider's default_tags, so this policy stays valid when the
  # instance is recreated with a new ID. StopInstances also covers a
  # hibernating stop (`--hibernate`).
  statement {
    sid    = "StopAndStartDevInstances"
    effect = "Allow"
    actions = [
      "ec2:StopInstances",
      "ec2:StartInstances",
    ]
    resources = ["arn:${local.partition}:ec2:${var.region}:${local.account_id}:instance/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/project"
      values   = [var.project]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/stage"
      values   = [var.stage]
    }
  }

  # Lets a workflow poll the instance state until a stop or start finishes.
  # Describe actions support no resource-level restriction, so it has to be
  # "*"; it only reads, and exposes every instance in the account.
  statement {
    sid       = "Ec2DescribeInstances"
    effect    = "Allow"
    actions   = ["ec2:DescribeInstances"]
    resources = ["*"]
  }

  # Lets a workflow find the instance to target without a hardcoded ID.
  statement {
    sid       = "SsmReadDevInstanceId"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [local.dev_instance_id_parameter_arn]
  }
}

resource "aws_iam_policy" "dev_instance_power" {
  name        = "${var.project}-github-actions-dev-instance-power"
  description = "EC2 stop, start and describe permissions for the dev instance, and its instance ID lookup"
  policy      = data.aws_iam_policy_document.dev_instance_power.json

  tags = {
    Name = "${var.project}-github-actions-dev-instance-power"
  }
}

resource "aws_iam_role_policy_attachment" "dev_instance_power" {
  role       = aws_iam_role.dev_instance_power.name
  policy_arn = aws_iam_policy.dev_instance_power.arn
}
