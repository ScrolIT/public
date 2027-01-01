# Container-image summarizer Lambda (summary-pipeline/poller/poller/lambda_handler.py)
# using OpenRouter (OpenRouterBackend) as an optional fallback when the local
# GPU poller is offline or saturated.
#
# The SQS event source mapping starts disabled and ignores enabled changes in
# Terraform, so operators or the EventBridge-triggered toggle Lambda
# (summarizer_fallback_toggle) toggle it only when needed without triggering
# unnecessary OpenRouter spend during normal local GPU operation.
#
# The main-queue fallback uses hysteresis ON/OFF alarms on visible queue depth
# (ON >= 40 for 2x300s, OFF <= 20 for 1x60s) with max_concurrency = 2 so
# OpenRouter drains only peak excess and leaves queued work for the local GPU.
#
# The function is created from the image tagged latest, which has to be pushed
# to the repository from bootstrap/ecr.tf before the first apply.
locals {
  summarizer_name                 = "${var.project}-${var.stage}-summarizer"
  summarizer_fallback_toggle_name = "${local.summarizer_name}-fallback-toggle"
}

data "aws_ecr_repository" "summarizer" {
  name = "${var.project}/${var.stage}/summarizer"
}

# Shared OpenRouter API key used by both OpenRouterBackend and JevVerifier.
# Written outside Terraform via put-openrouter-api-key.sh using write-only
# value_wo so the real key never enters Terraform state.
resource "aws_ssm_parameter" "openrouter_api_key" {
  name             = "/${var.project}/${var.stage}/openrouter-api-key"
  description      = "OpenRouter API key used by the summarizer Lambda"
  type             = "SecureString"
  value_wo         = "unset"
  value_wo_version = 1

  tags = {
    Name = "${var.project}-${var.stage}-openrouter-api-key"
  }
}

resource "aws_cloudwatch_log_group" "summarizer" {
  name              = "/aws/lambda/${local.summarizer_name}"
  retention_in_days = var.summarizer_log_retention_days

  tags = {
    Name = "${local.summarizer_name}-logs"
  }
}

resource "aws_iam_role" "summarizer" {
  name               = "${local.summarizer_name}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  tags = {
    Name = "${local.summarizer_name}-role"
  }
}

data "aws_iam_policy_document" "summarizer" {
  statement {
    sid       = "ConsumeCrawledQueue"
    effect    = "Allow"
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
    resources = [aws_sqs_queue.news.arn]
  }

  statement {
    sid       = "SendToSummarizedQueue"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [aws_sqs_queue.news_summarized.arn]
  }

  statement {
    sid       = "ReadOpenRouterApiKey"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.openrouter_api_key.arn]
  }

  statement {
    sid       = "WriteLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.summarizer.arn}:*"]
  }
}

resource "aws_iam_role_policy" "summarizer" {
  name   = local.summarizer_name
  role   = aws_iam_role.summarizer.id
  policy = data.aws_iam_policy_document.summarizer.json
}

resource "aws_lambda_function" "summarizer" {
  function_name = local.summarizer_name
  role          = aws_iam_role.summarizer.arn
  package_type  = "Image"
  image_uri     = "${data.aws_ecr_repository.summarizer.repository_url}:latest"
  architectures = ["x86_64"]
  memory_size   = var.summarizer_memory_mb
  timeout       = var.summarizer_timeout_seconds

  environment {
    variables = {
      LLM_BACKEND                  = "openrouter"
      LLM_MODEL                    = var.summarizer_model
      LLM_PROVIDER_ORDER           = var.summarizer_provider_order
      LLM_TIMEOUT_SECONDS          = "150"
      SUMMARY_DEADLINE_SECONDS     = tostring(var.summarizer_timeout_seconds - 30) # LAMBDA_DEADLINE_BUFFER_SECONDS in lambda_handler.py
      OPENROUTER_API_KEY_PARAMETER = aws_ssm_parameter.openrouter_api_key.name
      SUMMARIZED_QUEUE_URL         = aws_sqs_queue.news_summarized.url
    }
  }

  lifecycle {
    ignore_changes = [image_uri]
  }

  depends_on = [
    aws_iam_role_policy.summarizer,
    aws_cloudwatch_log_group.summarizer,
  ]

  tags = {
    Name = local.summarizer_name
  }
}

# Main queue fallback mapping: kept disabled until an operator or automation
# enables it while the local GPU poller is down or backed up.
resource "aws_lambda_event_source_mapping" "summarizer_fallback" {
  event_source_arn        = aws_sqs_queue.news.arn
  function_name           = aws_lambda_function.summarizer.arn
  batch_size              = 1
  function_response_types = ["ReportBatchItemFailures"]
  enabled                 = false

  scaling_config {
    maximum_concurrency = var.summarizer_fallback_max_concurrency
  }

  metrics_config {
    metrics = ["EventCount"]
  }

  lifecycle {
    ignore_changes = [enabled]
  }

  depends_on = [aws_iam_role_policy.summarizer]

  tags = {
    Name = "${local.summarizer_name}-fallback"
  }
}

resource "aws_ssm_parameter" "summarizer_fallback_mapping_uuid" {
  name        = "/${var.project}/${var.stage}/summarizer-fallback-mapping-uuid"
  description = "UUID of the summarizer Lambda's main-queue fallback SQS event source mapping"
  type        = "String"
  value       = aws_lambda_event_source_mapping.summarizer_fallback.uuid

  tags = {
    Name = "${var.project}-${var.stage}-summarizer-fallback-mapping-uuid"
  }
}

# Lambda stamps Errors with the time the invocation started, not when it failed,
# so a timeout shows up var.summarizer_timeout_seconds (10 minutes) in the past.
# With a single 5-minute period the alarm had already moved on and missed it
# while later invocations kept arriving (GitHub issue #93). Four periods cover
# the timeout plus the delay before the metric arrives; one bad period is
# enough. The alarm returns to OK about 20 minutes after the failed invocation
# started.
resource "aws_cloudwatch_metric_alarm" "summarizer_errors" {
  alarm_name        = "${local.summarizer_name}-errors"
  alarm_description = "[Review] Impact: an invocation of ${aws_lambda_function.summarizer.function_name} timed out or ended with an unhandled error, so its article is delayed. The message returns to the queue after 30 minutes, and the third failure moves it to the DLQ. First action: find the REPORT line in ${aws_cloudwatch_log_group.summarizer.name}. Status: timeout means the time limit; otherwise read the error above it. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = "AWS/Lambda"
  metric_name = "Errors"
  dimensions = {
    FunctionName = aws_lambda_function.summarizer.function_name
  }

  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 4
  datapoints_to_alarm = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${local.summarizer_name}-errors"
  }
}

# Hysteresis ON/OFF alarms on the main crawled queue:
# - ON  fires ALARM when ApproximateNumberOfMessagesVisible >= 40 for 2x300s.
# - OFF fires ALARM when ApproximateNumberOfMessagesVisible <= 20 for 1x60s,
#   leaving enough queued messages to keep the local GPU busy.
# The SNS actions only record the changes in Slack. The toggle runs from the
# EventBridge rule below, which reacts to ALARM alone, so neither the topic
# nor the OK notifications affect it.
resource "aws_cloudwatch_metric_alarm" "summarizer_fallback_on" {
  alarm_name        = "${local.summarizer_name}-fallback-on"
  alarm_description = "[Info] Impact: none by itself, a normal automatic switch. ${aws_sqs_queue.news.name} held >= ${var.summarizer_fallback_on_visible_threshold} waiting articles for ${var.summarizer_fallback_on_alarm_datapoints_to_alarm}x${var.summarizer_fallback_on_alarm_period_seconds}s, which asks for ${local.summarizer_name} to be turned on. OK does not turn it off. First action: none; if the queue keeps growing, check that the fallback mapping is Enabled. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = "AWS/SQS"
  metric_name = "ApproximateNumberOfMessagesVisible"
  dimensions = {
    QueueName = aws_sqs_queue.news.name
  }

  statistic           = "Maximum"
  period              = var.summarizer_fallback_on_alarm_period_seconds
  evaluation_periods  = var.summarizer_fallback_on_alarm_evaluation_periods
  datapoints_to_alarm = var.summarizer_fallback_on_alarm_datapoints_to_alarm
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = var.summarizer_fallback_on_visible_threshold
  treat_missing_data  = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${local.summarizer_name}-fallback-on"
  }
}

resource "aws_cloudwatch_metric_alarm" "summarizer_fallback_off" {
  alarm_name        = "${local.summarizer_name}-fallback-off"
  alarm_description = "[Info] Impact: none by itself, and ALARM is the usual state while the queue is short. ${aws_sqs_queue.news.name} held <= ${var.summarizer_fallback_off_visible_threshold} waiting articles over ${var.summarizer_fallback_off_alarm_period_seconds}s, which asks for ${local.summarizer_name} to be turned off. OK only means that no longer holds, not that something recovered. First action: none; if the Lambda keeps running, check that the fallback mapping is Disabled. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = "AWS/SQS"
  metric_name = "ApproximateNumberOfMessagesVisible"
  dimensions = {
    QueueName = aws_sqs_queue.news.name
  }

  statistic           = "Minimum"
  period              = var.summarizer_fallback_off_alarm_period_seconds
  evaluation_periods  = var.summarizer_fallback_off_alarm_evaluation_periods
  datapoints_to_alarm = var.summarizer_fallback_off_alarm_datapoints_to_alarm
  comparison_operator = "LessThanOrEqualToThreshold"
  threshold           = var.summarizer_fallback_off_visible_threshold
  treat_missing_data  = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  lifecycle {
    precondition {
      condition     = var.summarizer_fallback_off_visible_threshold < var.summarizer_fallback_on_visible_threshold
      error_message = "summarizer_fallback_off_visible_threshold must be strictly less than summarizer_fallback_on_visible_threshold."
    }
  }

  tags = {
    Name = "${local.summarizer_name}-fallback-off"
  }
}

# Lightweight standalone Lambda (summary-pipeline/poller/poller/fallback_toggle.py)
# that toggles the main-queue fallback event source mapping when CloudWatch
# transitions the fallback ON or OFF alarm into ALARM.
data "archive_file" "summarizer_fallback_toggle" {
  type        = "zip"
  output_path = "${path.module}/.build/summarizer-fallback-toggle.zip"

  source {
    content  = file("${path.module}/../../summary-pipeline/poller/poller/fallback_toggle.py")
    filename = "fallback_toggle.py"
  }
}

resource "aws_cloudwatch_log_group" "summarizer_fallback_toggle" {
  name              = "/aws/lambda/${local.summarizer_fallback_toggle_name}"
  retention_in_days = var.summarizer_log_retention_days

  tags = {
    Name = "${local.summarizer_fallback_toggle_name}-logs"
  }
}

resource "aws_iam_role" "summarizer_fallback_toggle" {
  name               = "${local.summarizer_fallback_toggle_name}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  tags = {
    Name = "${local.summarizer_fallback_toggle_name}-role"
  }
}

data "aws_iam_policy_document" "summarizer_fallback_toggle" {
  statement {
    sid       = "ToggleSummarizerFallbackMapping"
    effect    = "Allow"
    actions   = ["lambda:GetEventSourceMapping", "lambda:UpdateEventSourceMapping"]
    resources = [aws_lambda_event_source_mapping.summarizer_fallback.arn]
  }

  statement {
    sid       = "WriteLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.summarizer_fallback_toggle.arn}:*"]
  }
}

resource "aws_iam_role_policy" "summarizer_fallback_toggle" {
  name   = local.summarizer_fallback_toggle_name
  role   = aws_iam_role.summarizer_fallback_toggle.id
  policy = data.aws_iam_policy_document.summarizer_fallback_toggle.json
}

resource "aws_lambda_function" "summarizer_fallback_toggle" {
  function_name    = local.summarizer_fallback_toggle_name
  role             = aws_iam_role.summarizer_fallback_toggle.arn
  runtime          = "python3.13"
  architectures    = ["x86_64"]
  handler          = "fallback_toggle.handler"
  filename         = data.archive_file.summarizer_fallback_toggle.output_path
  source_code_hash = data.archive_file.summarizer_fallback_toggle.output_base64sha256
  memory_size      = 128
  timeout          = 30

  environment {
    variables = {
      MAPPING_UUID       = aws_lambda_event_source_mapping.summarizer_fallback.uuid
      ENABLE_ALARM_NAME  = aws_cloudwatch_metric_alarm.summarizer_fallback_on.alarm_name
      DISABLE_ALARM_NAME = aws_cloudwatch_metric_alarm.summarizer_fallback_off.alarm_name
    }
  }

  depends_on = [
    aws_iam_role_policy.summarizer_fallback_toggle,
    aws_cloudwatch_log_group.summarizer_fallback_toggle,
  ]

  tags = {
    Name = local.summarizer_fallback_toggle_name
  }
}

resource "aws_cloudwatch_event_rule" "summarizer_fallback_alarm" {
  name        = "${local.summarizer_fallback_toggle_name}-alarm"
  description = "Routes fallback ON and OFF alarm transitions into ALARM to ${aws_lambda_function.summarizer_fallback_toggle.function_name}."
  state       = var.summarizer_fallback_auto_toggle_enabled ? "ENABLED" : "DISABLED"

  event_pattern = jsonencode({
    source        = ["aws.cloudwatch"]
    "detail-type" = ["CloudWatch Alarm State Change"]
    detail = {
      alarmName = [
        aws_cloudwatch_metric_alarm.summarizer_fallback_on.alarm_name,
        aws_cloudwatch_metric_alarm.summarizer_fallback_off.alarm_name,
      ]
      state = {
        value = ["ALARM"]
      }
    }
  })

  tags = {
    Name = "${local.summarizer_fallback_toggle_name}-alarm"
  }
}

resource "aws_cloudwatch_event_target" "summarizer_fallback_toggle" {
  rule = aws_cloudwatch_event_rule.summarizer_fallback_alarm.name
  arn  = aws_lambda_function.summarizer_fallback_toggle.arn
}

resource "aws_lambda_permission" "summarizer_fallback_eventbridge" {
  statement_id  = "AllowEventBridgeInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.summarizer_fallback_toggle.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.summarizer_fallback_alarm.arn
}

# The backend reads the same OpenRouter API key to backfill article embeddings.
data "aws_iam_policy_document" "dev_server_openrouter_api_key" {
  statement {
    sid       = "ReadOpenRouterApiKey"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.openrouter_api_key.arn]
  }
}

resource "aws_iam_role_policy" "dev_server_openrouter_api_key" {
  name   = "${var.project}-${var.stage}-openrouter-api-key-read"
  role   = aws_iam_role.dev_server.id
  policy = data.aws_iam_policy_document.dev_server_openrouter_api_key.json
}
