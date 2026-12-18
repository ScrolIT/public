# Static hosting and deployment plumbing for the frontend SPA
# (frontend-prototype/). CloudFront (cloudfront.tf) serves the bucket as its
# default origin through OAC and sends backend API paths to the EC2 VPC origin.

locals {
  frontend_origin_id = "${var.project}-${var.stage}-frontend"
}

resource "aws_s3_bucket" "frontend" {
  bucket = "${var.project}-${var.stage}-frontend-${local.account_id}"

  # Contents are reproducible Vite build artifacts uploaded by GitHub Actions,
  # so let `terraform destroy` remove the bucket without emptying it by hand.
  force_destroy = true

  tags = {
    Name = "${var.project}-${var.stage}-frontend"
  }
}

resource "aws_s3_bucket_ownership_controls" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_cloudfront_origin_access_control" "frontend" {
  name                              = "${var.project}-${var.stage}-frontend"
  description                       = "OAC for the ${var.project}-${var.stage} frontend S3 origin"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

data "aws_iam_policy_document" "frontend_bucket" {
  statement {
    sid       = "AllowCloudFrontRead"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.frontend.arn}/*"]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.dev.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "frontend" {
  bucket = aws_s3_bucket.frontend.id
  policy = data.aws_iam_policy_document.frontend_bucket.json

  depends_on = [aws_s3_bucket_public_access_block.frontend]
}

# Rewrites extensionless paths (e.g. /, /feed/42, /library) to /index.html on
# the S3 default behavior only, so BrowserRouter deep links work without using
# distribution-wide custom_error_response (which would overwrite 403/404 JSON
# errors from /api/* and /internal/*).
resource "aws_cloudfront_function" "frontend_spa_rewrite" {
  name    = "${var.project}-${var.stage}-frontend-spa-rewrite"
  runtime = "cloudfront-js-2.0"
  comment = "Rewrite extensionless paths on the S3 origin to /index.html for React Router"
  publish = true

  code = <<-EOF
    function handler(event) {
      var request = event.request;
      var uri = request.uri;
      var lastSegment = uri.slice(uri.lastIndexOf('/') + 1);
      if (lastSegment.indexOf('.') === -1) {
        request.uri = '/index.html';
      }
      return request;
    }
  EOF
}

# Lets deploy-frontend.yml find the bucket name and distribution ID without
# hardcoding the AWS account ID or the generated CloudFront ID in the workflow.
resource "aws_ssm_parameter" "frontend_bucket" {
  name        = "/${var.project}/${var.stage}/frontend-bucket"
  description = "Name of the S3 bucket that holds the ${var.project}-${var.stage} frontend build"
  type        = "String"
  value       = aws_s3_bucket.frontend.bucket

  tags = {
    Name = "${var.project}-${var.stage}-frontend-bucket"
  }
}

resource "aws_ssm_parameter" "cloudfront_distribution_id" {
  name        = "/${var.project}/${var.stage}/cloudfront-distribution-id"
  description = "ID of the ${var.project}-${var.stage} CloudFront distribution"
  type        = "String"
  value       = aws_cloudfront_distribution.dev.id

  tags = {
    Name = "${var.project}-${var.stage}-cloudfront-distribution-id"
  }
}

# The GitHub Actions app deploy role (bootstrap/app_deploy_role.tf) uploads
# frontend builds to S3 and invalidates CloudFront. Attached from dev/ because
# only this configuration knows the bucket and CloudFront distribution ARNs.
data "aws_iam_role" "app_deploy" {
  name = "${var.project}-github-actions-app-deploy"
}

data "aws_iam_policy_document" "frontend_deploy" {
  statement {
    sid     = "ReadFrontendDeployParameters"
    effect  = "Allow"
    actions = ["ssm:GetParameter"]
    resources = [
      aws_ssm_parameter.frontend_bucket.arn,
      aws_ssm_parameter.cloudfront_distribution_id.arn,
    ]
  }

  statement {
    sid       = "ListFrontendBucket"
    effect    = "Allow"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.frontend.arn]
  }

  statement {
    sid       = "SyncFrontendObjects"
    effect    = "Allow"
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.frontend.arn}/*"]
  }

  statement {
    sid       = "InvalidateFrontendDistribution"
    effect    = "Allow"
    actions   = ["cloudfront:CreateInvalidation", "cloudfront:GetInvalidation"]
    resources = [aws_cloudfront_distribution.dev.arn]
  }
}

resource "aws_iam_role_policy" "frontend_deploy" {
  name   = "${var.project}-${var.stage}-frontend-deploy"
  role   = data.aws_iam_role.app_deploy.name
  policy = data.aws_iam_policy_document.frontend_deploy.json
}
