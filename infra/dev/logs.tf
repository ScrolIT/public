# Log group the dev server's containers write to through Docker's awslogs
# driver (docker-compose.dev.yml in the repository root). It is created here
# rather than by the driver (awslogs-create-group) so it gets a retention
# period and the default tags; a group the driver creates keeps logs forever.
resource "aws_cloudwatch_log_group" "app" {
  name              = "/${var.project}/${var.stage}/app"
  retention_in_days = var.app_log_retention_days

  tags = {
    Name = "${var.project}-${var.stage}-app-logs"
  }
}

# dockerd sends the logs with the instance role's credentials, so the role
# needs to create a stream per container and write to it. CreateLogGroup is
# left out on purpose: the group above must exist before a container starts.
data "aws_iam_policy_document" "app_logs" {
  statement {
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["${aws_cloudwatch_log_group.app.arn}:*"]
  }
}

resource "aws_iam_role_policy" "app_logs" {
  name   = "${var.project}-${var.stage}-app-logs"
  role   = aws_iam_role.dev_server.id
  policy = data.aws_iam_policy_document.app_logs.json
}
