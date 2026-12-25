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

# Log groups for the poller and its model server (llama-server), which run on a
# GPU host outside AWS. Fluent Bit in summary-pipeline/compose.yml
# writes to them with the poller user's key (iam_poller_user.tf). As above, the
# groups are created here and the writer gets no logs:CreateLogGroup.
resource "aws_cloudwatch_log_group" "poller" {
  name              = "/${var.project}/${var.stage}/poller"
  retention_in_days = var.poller_log_retention_days

  tags = {
    Name = "${var.project}-${var.stage}-poller-logs"
  }
}

resource "aws_cloudwatch_log_group" "llm" {
  name              = "/${var.project}/${var.stage}/llm"
  retention_in_days = var.llm_log_retention_days

  tags = {
    Name = "${var.project}-${var.stage}-llm-logs"
  }
}
