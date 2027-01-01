# The crawler (summary-pipeline/crawler) runs as a container-image Lambda that
# EventBridge Scheduler invokes on a schedule. Each run first sends the
# messages earlier runs could not send, then reads the feeds, sends new
# articles to the news queue (over-length ones straight to the DLQ) and
# records every sent article in the seen table, so later runs skip it. A
# message whose send fails is held in the pending table instead, and the run
# ends in an error that the alarm at the bottom reports. See
# summary-pipeline/crawler/LAMBDA.md.
#
# The function is created from the image tagged latest, which has to be pushed
# to the repository from bootstrap/ecr.tf before the first apply.
locals {
  crawler_name = "${var.project}-${var.stage}-crawler"
}

data "aws_ecr_repository" "crawler" {
  name = "${var.project}/${var.stage}/crawler"
}

# One item per sent, held, failed or abandoned article, keyed by article_id.
# Sent items carry no status attribute; failed/abandoned items record the
# attempt count so repeatedly failing articles are skipped after
# crawler_max_fail_attempts. It only saves the crawler from fetching an
# article again; whatever stores the summaries still drops duplicate
# article_ids itself.
resource "aws_dynamodb_table" "crawler_seen" {
  name         = "${local.crawler_name}-seen"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "article_id"

  attribute {
    name = "article_id"
    type = "S"
  }

  # No TTL: once a sent record expired, a post still in its feed would be sent
  # and summarized again, and abandoned articles are kept until manually cleared.

  tags = {
    Name = "${local.crawler_name}-seen"
  }
}

# Messages whose send failed, one item per article, until a later run sends
# them. Empty while SQS works, so the crawler reads it with a full scan. The
# message attribute holds the whole v1 message (at most about 240 KB).
resource "aws_dynamodb_table" "crawler_pending" {
  name         = "${local.crawler_name}-pending"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "article_id"

  attribute {
    name = "article_id"
    type = "S"
  }

  tags = {
    Name = "${local.crawler_name}-pending"
  }
}

# Created here rather than by Lambda so it gets a retention period; the
# function's role cannot create log groups.
resource "aws_cloudwatch_log_group" "crawler" {
  name              = "/aws/lambda/${local.crawler_name}"
  retention_in_days = var.crawler_log_retention_days

  tags = {
    Name = "${local.crawler_name}-logs"
  }
}

data "aws_iam_policy_document" "lambda_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "crawler" {
  name               = "${local.crawler_name}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  tags = {
    Name = "${local.crawler_name}-role"
  }
}

# The queue URLs come in through environment variables, so GetQueueUrl is not
# needed. Pulling the image needs nothing here either: Lambda pulls it with
# its own identity, allowed by the repository policy in bootstrap/ecr.tf.
data "aws_iam_policy_document" "crawler" {
  statement {
    sid       = "SendToNewsQueues"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.news.arn, aws_sqs_queue.news_dlq.arn]
  }

  # A held message is written to both tables in one TransactWriteItems call,
  # which DynamoDB authorizes as a PutItem on each table.
  statement {
    sid       = "ReadWriteSeenRecord"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [aws_dynamodb_table.crawler_seen.arn]
  }

  statement {
    sid       = "HoldAndResendPending"
    effect    = "Allow"
    actions   = ["dynamodb:PutItem", "dynamodb:Scan", "dynamodb:DeleteItem"]
    resources = [aws_dynamodb_table.crawler_pending.arn]
  }

  statement {
    sid       = "WriteLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.crawler.arn}:*"]
  }
}

resource "aws_iam_role_policy" "crawler" {
  name   = local.crawler_name
  role   = aws_iam_role.crawler.id
  policy = data.aws_iam_policy_document.crawler.json
}

resource "aws_lambda_function" "crawler" {
  function_name = local.crawler_name
  role          = aws_iam_role.crawler.arn
  package_type  = "Image"
  image_uri     = "${data.aws_ecr_repository.crawler.repository_url}:latest"
  architectures = ["x86_64"]
  memory_size   = var.crawler_memory_mb
  timeout       = var.crawler_timeout_seconds

  environment {
    variables = {
      NEWS_QUEUE_URL     = aws_sqs_queue.news.url
      NEWS_DLQ_URL       = aws_sqs_queue.news_dlq.url
      SEEN_TABLE_NAME    = aws_dynamodb_table.crawler_seen.name
      PENDING_TABLE_NAME = aws_dynamodb_table.crawler_pending.name
      MAX_PER_FEED       = tostring(var.crawler_max_per_feed)
      MAX_FAIL_ATTEMPTS  = tostring(var.crawler_max_fail_attempts)
    }
  }

  # The deploy workflow points the function at each new image by digest, so
  # Terraform only sets the image when it creates the function.
  lifecycle {
    ignore_changes = [image_uri]
  }

  # The role must be able to write logs before the first invocation.
  depends_on = [aws_iam_role_policy.crawler]

  tags = {
    Name = local.crawler_name
  }
}

# EventBridge Scheduler invokes the function asynchronously, and Lambda would
# retry a failed asynchronous run twice. A retry right after a failure is
# unlikely to fare better, and the next scheduled run picks up whatever was
# not sent, so retries are off.
resource "aws_lambda_function_event_invoke_config" "crawler" {
  function_name          = aws_lambda_function.crawler.function_name
  maximum_retry_attempts = 0
}

data "aws_iam_policy_document" "scheduler_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "crawler_scheduler" {
  name               = "${local.crawler_name}-scheduler-role"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume_role.json

  tags = {
    Name = "${local.crawler_name}-scheduler-role"
  }
}

data "aws_iam_policy_document" "crawler_scheduler" {
  statement {
    effect    = "Allow"
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.crawler.arn, "${aws_lambda_function.crawler.arn}:*"]
  }
}

resource "aws_iam_role_policy" "crawler_scheduler" {
  name   = "${local.crawler_name}-scheduler"
  role   = aws_iam_role.crawler_scheduler.id
  policy = data.aws_iam_policy_document.crawler_scheduler.json
}

# Overlapping runs are not a concern: a run takes well under a minute
# (summary-pipeline/crawler/LAMBDA.md) against an interval of an hour, so no
# reserved concurrency is set.
resource "aws_scheduler_schedule" "crawler" {
  name                = local.crawler_name
  schedule_expression = var.crawler_schedule_expression
  state               = var.crawler_schedule_enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.crawler.arn
    role_arn = aws_iam_role.crawler_scheduler.arn

    retry_policy {
      maximum_retry_attempts = 0
    }
  }
}

# Alerts when a run fails for any reason: messages left in the pending table
# (the handler raises MessagesHeld), DynamoDB errors, a crash or a timeout.
# Without it a broken queue URL or a missing permission would lose articles
# quietly, since a run that cannot send otherwise ends normally. The period
# matches the hourly schedule, so the alarm stays in ALARM while every run
# fails and returns to OK after an hour without errors; the alert can come up
# to that hour late.
resource "aws_cloudwatch_metric_alarm" "crawler_errors" {
  alarm_name        = "${local.crawler_name}-errors"
  alarm_description = "[Review] Impact: a run of ${aws_lambda_function.crawler.function_name} failed, so new articles may arrive late. Messages it could not send are held in ${aws_dynamodb_table.crawler_pending.name} for the next run. First action: read the last run in ${aws_cloudwatch_log_group.crawler.name}; if the error is MessagesHeld, check that the table is empty after the next run. Dashboard: ${local.crawler_dashboard_url}"

  namespace   = "AWS/Lambda"
  metric_name = "Errors"
  dimensions = {
    FunctionName = aws_lambda_function.crawler.function_name
  }

  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  # No invocations, such as while the schedule is off, is not an error.
  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${local.crawler_name}-errors"
  }
}

# Feed health alarms on the crawler's EMF metrics (ScrolIT/Crawler). The
# crawler runs once an hour, so "every hour of the last N hours" means the
# problem showed up on every run; a site that fails now and then does not
# alarm. The metrics have no per-site dimension (one series per feed would
# cost one custom metric each), so the alarm says something is wrong and the
# log lines named in each description say which site.
locals {
  crawler_metric_namespace = "ScrolIT/Crawler"
  crawler_health_alarms = {
    fetch-blocked = {
      metric_name = "FetchBlocked"
      statistic   = "Sum"
      hours       = 3
      description = "[Info] Impact: feed or article page requests were refused (HTTP 401/403/429/451) on every run of the last 3 hours, so articles from some site are likely missing. First action: find the site in the crawler's log group with Logs Insights: filter @message like /page blocked|feed fetch failed: HTTP (401|403|429|451)/. Dashboard: ${local.crawler_dashboard_url}"
    }
    feed-errors = {
      metric_name = "FeedErrors"
      statistic   = "Sum"
      hours       = 6
      description = "[Info] Impact: at least one feed could not be used (fetch failed or no entries) on every run of the last 6 hours, so its new articles are missing. First action: find the feed in the crawler's log group with Logs Insights: filter @message like /feed fetch failed|feed has no entries/. Dashboard: ${local.crawler_dashboard_url}"
    }
    feeds-stale = {
      metric_name = "FeedsStale"
      statistic   = "Maximum"
      hours       = 3
      description = "[Info] Impact: a feed's newest entry is older than its stale_after_days (180 by default), so it has likely stopped or moved. First action: find the feed in the crawler's log group with Logs Insights: filter @message like /newest entry is/. Dashboard: ${local.crawler_dashboard_url}"
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "crawler_health" {
  for_each = local.crawler_health_alarms

  alarm_name        = "${local.crawler_name}-${each.key}"
  alarm_description = each.value.description

  namespace   = local.crawler_metric_namespace
  metric_name = each.value.metric_name
  dimensions = {
    FunctionName = aws_lambda_function.crawler.function_name
  }

  statistic           = each.value.statistic
  period              = 3600
  evaluation_periods  = each.value.hours
  datapoints_to_alarm = each.value.hours
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  # No runs, such as while the schedule is off, is not a feed problem.
  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${local.crawler_name}-${each.key}"
  }
}
