# Container image repository for the dev server.
# Name is "<project>/<stage>" (e.g. "scrolit/dev").
#
# The repository lives here rather than in dev/: the policy in
# app_deploy_role.tf refers to its ARN, and the images have to outlive a
# destroy of dev/.
resource "aws_ecr_repository" "dev" {
  name                 = "${var.project}/${var.stage}"
  image_tag_mutability = var.ecr_image_tag_mutability
  force_delete         = var.ecr_force_delete

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = {
    Name = "${var.project}/${var.stage}"
  }
}

# Keep the repository from growing without bound:
# expire untagged images quickly, and cap the number of tagged images kept.
resource "aws_ecr_lifecycle_policy" "dev" {
  repository = aws_ecr_repository.dev.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Expire untagged images after ${var.ecr_untagged_expiry_days} days."
        selection = {
          tagStatus   = "untagged"
          countType   = "sinceImagePushed"
          countUnit   = "days"
          countNumber = var.ecr_untagged_expiry_days
        }
        action = {
          type = "expire"
        }
      },
      {
        rulePriority = 2
        description  = "Keep only the most recent ${var.ecr_max_image_count} images."
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = var.ecr_max_image_count
        }
        action = {
          type = "expire"
        }
      },
    ]
  })
}

# Container image repository for the crawler Lambda (dev/crawler.tf).
# Name is "<project>/<stage>/crawler" (e.g. "scrolit/dev/crawler").
#
# It lives here for the same reasons as the repository above, and one more: a
# Lambda function can only be created from an image that is already pushed,
# so the repository has to exist before dev/ is applied. Tags must stay
# mutable (var.ecr_image_tag_mutability), because latest and deployed move.
resource "aws_ecr_repository" "crawler" {
  name                 = "${var.project}/${var.stage}/crawler"
  image_tag_mutability = var.ecr_image_tag_mutability
  force_delete         = var.ecr_force_delete

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = {
    Name = "${var.project}/${var.stage}/crawler"
  }
}

# Not the dev repository's policy above. An EC2 container keeps running from
# the image it pulled, but Lambda fetches its image from ECR again from time
# to time and goes Failed if the image is gone. The function holds the digest
# it resolved at its last update, and pushing a new latest leaves that image
# untagged, so expiring untagged images by age could delete the image the
# function runs on while its update is pending or the function sits unused.
#
# Images are therefore never expired by age, and tagged images never at all.
# The only tags in use are latest and deployed (moved onto the function's
# image after each update, see dev/README.md), so tagged images stay at two.
# Untagged ones are trimmed by count, which still leaves the deployed image a
# few pushes of margin if the deployed tag was not moved.
resource "aws_ecr_lifecycle_policy" "crawler" {
  repository = aws_ecr_repository.crawler.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep only the most recent ${var.crawler_ecr_untagged_keep_count} untagged images."
        selection = {
          tagStatus   = "untagged"
          countType   = "imageCountMoreThan"
          countNumber = var.crawler_ecr_untagged_keep_count
        }
        action = {
          type = "expire"
        }
      },
    ]
  })
}

locals {
  # dev/crawler.tf and dev/summarizer.tf create the functions under these names.
  crawler_function_arn    = "arn:${local.partition}:lambda:${var.region}:${local.account_id}:function:${var.project}-${var.stage}-crawler"
  summarizer_function_arn = "arn:${local.partition}:lambda:${var.region}:${local.account_id}:function:${var.project}-${var.stage}-summarizer"
}

# Lambda pulls a container image with the service's own identity, not the
# function's execution role, so the repository has to allow it. Without this
# policy Lambda would try to add one itself when the function is created.
data "aws_iam_policy_document" "crawler_ecr_lambda_pull" {
  statement {
    sid     = "LambdaPullCrawlerImage"
    effect  = "Allow"
    actions = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }

    condition {
      test     = "StringLike"
      variable = "aws:sourceArn"
      values   = [local.crawler_function_arn]
    }
  }
}

resource "aws_ecr_repository_policy" "crawler" {
  repository = aws_ecr_repository.crawler.name
  policy     = data.aws_iam_policy_document.crawler_ecr_lambda_pull.json
}

# Container image repository for the summarizer Lambda (dev/summarizer.tf).
# Follows the same pull-policy and untagged-by-count lifecycle rules as the
# crawler repository above.
resource "aws_ecr_repository" "summarizer" {
  name                 = "${var.project}/${var.stage}/summarizer"
  image_tag_mutability = var.ecr_image_tag_mutability
  force_delete         = var.ecr_force_delete

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = {
    Name = "${var.project}/${var.stage}/summarizer"
  }
}

resource "aws_ecr_lifecycle_policy" "summarizer" {
  repository = aws_ecr_repository.summarizer.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep only the most recent ${var.summarizer_ecr_untagged_keep_count} untagged images."
        selection = {
          tagStatus   = "untagged"
          countType   = "imageCountMoreThan"
          countNumber = var.summarizer_ecr_untagged_keep_count
        }
        action = {
          type = "expire"
        }
      },
    ]
  })
}

data "aws_iam_policy_document" "summarizer_ecr_lambda_pull" {
  statement {
    sid     = "LambdaPullSummarizerImage"
    effect  = "Allow"
    actions = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }

    condition {
      test     = "StringLike"
      variable = "aws:sourceArn"
      values   = [local.summarizer_function_arn]
    }
  }
}

resource "aws_ecr_repository_policy" "summarizer" {
  repository = aws_ecr_repository.summarizer.name
  policy     = data.aws_iam_policy_document.summarizer_ecr_lambda_pull.json
}
