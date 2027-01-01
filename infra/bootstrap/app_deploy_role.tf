# GitHub Actions role for the workflows of this repository (ScrolIT/private).
#
# It pushes images, deploys the existing Lambdas, and runs deploy
# commands on the dev instance; it cannot provision infrastructure.

locals {
  # See the immutable `sub` note in oidc.tf; local.owner_ref is defined there.
  app_repo_ref = var.app_github_repo_id == "" ? var.app_github_repo : "${var.app_github_repo}@${var.app_github_repo_id}"

  # e.g. "repo:ScrolIT@323919827/private@1260239833:ref:refs/heads/main"
  app_allowed_subjects = [
    for pattern in var.app_github_subject_patterns :
    "repo:${local.owner_ref}/${local.app_repo_ref}:${pattern}"
  ]

  # SSM parameter that dev/ec2.tf writes the instance ID to. dev/ builds the
  # name the same way; both roles may read it.
  dev_instance_id_parameter_arn = "arn:${local.partition}:ssm:${var.region}:${local.account_id}:parameter/${var.project}/${var.stage}/instance-id"

  # The function names must match dev/news_store.tf, dev/summarizer.tf, and deploy workflows.
  news_store_function_arn = "arn:${local.partition}:lambda:${var.region}:${local.account_id}:function:${var.project}-${var.stage}-news-store"
}

data "aws_iam_policy_document" "app_deploy_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }

    # Without this condition any GitHub repository could assume the role.
    condition {
      test     = "StringLike"
      variable = "${local.oidc_host}:sub"
      values   = local.app_allowed_subjects
    }
  }
}

resource "aws_iam_role" "app_deploy" {
  name                 = "${var.project}-github-actions-app-deploy"
  description          = "Assumed by GitHub Actions in ${var.github_owner}/${var.app_github_repo} to push images and deploy"
  assume_role_policy   = data.aws_iam_policy_document.app_deploy_assume_role.json
  max_session_duration = 3600

  tags = {
    Name = "${var.project}-github-actions-app-deploy"
  }
}

data "aws_iam_policy_document" "app_deploy" {
  # --- ECR push -------------------------------------------------------------
  # Token for docker login. The action supports no resource-level
  # restriction, so it has to be "*".
  statement {
    sid       = "EcrGetAuthorizationToken"
    effect    = "Allow"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  # Layer upload and image registration needed for a push. The read actions
  # serve layer reuse and the build cache (`--cache-from`).
  statement {
    sid    = "EcrPushToAppRepositories"
    effect = "Allow"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:InitiateLayerUpload",
      "ecr:UploadLayerPart",
      "ecr:CompleteLayerUpload",
      "ecr:PutImage",
      "ecr:BatchGetImage",
      "ecr:GetDownloadUrlForLayer",
      "ecr:DescribeImages",
      "ecr:DescribeRepositories",
      "ecr:ListImages",
    ]
    resources = [aws_ecr_repository.dev.arn, aws_ecr_repository.crawler.arn, aws_ecr_repository.summarizer.arn]
  }

  # Updating code and waiting for completion do not require configuration,
  # invocation, or IAM PassRole permissions on the existing function.
  statement {
    sid    = "DeployCrawlerLambda"
    effect = "Allow"
    actions = [
      "lambda:UpdateFunctionCode",
      "lambda:GetFunction",
      "lambda:GetFunctionConfiguration",
    ]
    resources = [local.crawler_function_arn]
  }

  statement {
    sid    = "DeployNewsStoreLambda"
    effect = "Allow"
    actions = [
      "lambda:UpdateFunctionCode",
      "lambda:GetFunction",
      "lambda:GetFunctionConfiguration",
    ]
    resources = [local.news_store_function_arn]
  }

  statement {
    sid    = "DeploySummarizerLambda"
    effect = "Allow"
    actions = [
      "lambda:UpdateFunctionCode",
      "lambda:GetFunction",
      "lambda:GetFunctionConfiguration",
    ]
    resources = [local.summarizer_function_arn]
  }

  # --- SSM Send Command -----------------------------------------------------
  # Target instances are narrowed by tag rather than by ID. Instances in dev/
  # carry the project/stage tags through the provider's default_tags, so this
  # policy stays valid even when an instance is recreated with a new ID.
  statement {
    sid       = "SsmSendCommandToDevInstances"
    effect    = "Allow"
    actions   = ["ssm:SendCommand"]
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

  # SendCommand needs permission on both the instance and the document.
  # ARNs of AWS-managed documents carry no account ID.
  statement {
    sid     = "SsmSendCommandDocuments"
    effect  = "Allow"
    actions = ["ssm:SendCommand"]
    resources = [
      for name in var.app_ssm_documents :
      "arn:${local.partition}:ssm:${var.region}::document/${name}"
    ]
  }

  # Lets a workflow find the instance to target without a hardcoded ID.
  statement {
    sid       = "SsmReadDevInstanceId"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [local.dev_instance_id_parameter_arn]
  }

  # Needed to poll for command results. None of these support
  # resource-level restriction.
  statement {
    sid    = "SsmReadCommandResults"
    effect = "Allow"
    actions = [
      "ssm:GetCommandInvocation",
      "ssm:ListCommands",
      "ssm:ListCommandInvocations",
      "ssm:DescribeInstanceInformation",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_policy" "app_deploy" {
  name        = "${var.project}-github-actions-app-deploy"
  description = "ECR push, SSM SendCommand and instance ID lookup permissions for the app deploy role"
  policy      = data.aws_iam_policy_document.app_deploy.json

  tags = {
    Name = "${var.project}-github-actions-app-deploy"
  }
}

resource "aws_iam_role_policy_attachment" "app_deploy" {
  role       = aws_iam_role.app_deploy.name
  policy_arn = aws_iam_policy.app_deploy.arn
}
