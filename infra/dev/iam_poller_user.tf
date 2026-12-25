# The poller runs outside AWS (a local container now, a VM on premises in
# prod), so it cannot use an instance profile. It gets this user's access key
# instead, issued outside Terraform like the operator's:
#
#   ./create-operator-access-key.sh poller_user_name scrolit-poller > poller-key.txt
resource "aws_iam_user" "poller" {
  name = "${var.project}-${var.stage}-poller"

  # The access key is not managed here; see aws_iam_user.dev_operator.
  force_destroy = true

  tags = {
    Name = "${var.project}-${var.stage}-poller"
  }
}

# Consumes the main queue and sends results to the summarized queue. Messages
# reach the DLQ through the redrive policy, which needs no permission from the
# consumer.
data "aws_iam_policy_document" "poller" {
  statement {
    sid    = "ConsumeNewsQueue"
    effect = "Allow"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:ChangeMessageVisibility",
      "sqs:GetQueueAttributes",
      "sqs:GetQueueUrl",
    ]
    resources = [aws_sqs_queue.news.arn]
  }

  statement {
    sid       = "SendSummaries"
    effect    = "Allow"
    actions   = ["sqs:SendMessage", "sqs:GetQueueUrl"]
    resources = [aws_sqs_queue.news_summarized.arn]
  }

  # For Fluent Bit, which runs beside the poller with the same key
  # (summary-pipeline/compose.yml). It creates its streams without looking
  # them up, so it needs no logs:DescribeLogStreams, and logs:CreateLogGroup
  # is left out on purpose: logs.tf creates the groups.
  statement {
    sid    = "ShipLogs"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = [
      "${aws_cloudwatch_log_group.poller.arn}:*",
      "${aws_cloudwatch_log_group.llm.arn}:*",
    ]
  }
}

resource "aws_iam_user_policy" "poller" {
  name   = "${var.project}-${var.stage}-poller"
  user   = aws_iam_user.poller.name
  policy = data.aws_iam_policy_document.poller.json
}
