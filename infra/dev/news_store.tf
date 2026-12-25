# The store Lambda (summary-pipeline/storer) reads the news-summarized queue
# through an SQS event source mapping and posts each message to the backend's
# internal API, which writes news_card and news_source_link. The API is
# reached through CloudFront like any other request, so the function runs
# outside the VPC and authenticates with a shared token kept in SSM. A failed
# post is reported back (ReportBatchItemFailures), so only that message is
# retried, and after maxReceiveCount failures SQS moves it to the
# summarized queue's DLQ, whose alarm reports it (sqs.tf). See GitHub issue #21 for
# the API.
#
# The mapping is created disabled, and Terraform ignores its enabled state
# afterwards: it is turned on by hand once the API is deployed and answers,
# and the hibernate and wake workflows turn it off and on with the instance.
# While it is off, results wait in the queue for up to its 14-day retention.
#
# The function has no dependencies to package: Powertools comes from the
# AWS-managed layer and boto3 from the runtime, so the zip holds handler.py
# alone. Terraform supplies the initial ZIP, and GitHub Actions deploys code
# updates to the existing function.
locals {
  news_store_name = "${var.project}-${var.stage}-news-store"

  # The namespace of the metrics the handler publishes through EMF, used by
  # the alarm below and pipeline_dashboard.tf. It and the metric names there
  # must match NAMESPACE and the name constants in handler.py; EMF does not
  # check names, so a mismatch only leaves the alarm and graphs empty.
  news_store_namespace = "ScrolIT/NewsStore"
}

# The shared token the function sends and the backend checks. Terraform only
# creates the parameter with a placeholder; the real value is written outside
# Terraform by put-internal-api-token.sh.
# The placeholder goes through the write-only value_wo rather than value: with
# value_wo set, the provider stops reading the decrypted value back into the
# state on refresh, so the real token never lands there. ignore_changes would
# only stop Terraform from overwriting it, not from storing it.
# Any change to this resource makes the provider put the value again. Bumping
# value_wo_version writes the placeholder over the real token, and changing
# another argument without a bump fails on the empty value. Either way, run
# put-internal-api-token.sh --rotate afterwards.
# The default aws/ssm key encrypts it, whose key policy lets any principal in
# the account decrypt through SSM, so readers need only ssm:GetParameter.
resource "aws_ssm_parameter" "internal_api_token" {
  name             = "/${var.project}/${var.stage}/internal-api-token"
  description      = "Shared token the news store Lambda sends to the backend's internal API"
  type             = "SecureString"
  value_wo         = "unset"
  value_wo_version = 1

  tags = {
    Name = "${var.project}-${var.stage}-internal-api-token"
  }
}

data "archive_file" "news_store" {
  type        = "zip"
  output_path = "${path.module}/.build/news-store.zip"

  source {
    content  = file("${path.module}/../../summary-pipeline/storer/storer/handler.py")
    filename = "handler.py"
  }
}

# Created here rather than by Lambda so it gets a retention period; the
# function's role cannot create log groups.
resource "aws_cloudwatch_log_group" "news_store" {
  name              = "/aws/lambda/${local.news_store_name}"
  retention_in_days = var.news_store_log_retention_days

  tags = {
    Name = "${local.news_store_name}-logs"
  }
}

resource "aws_iam_role" "news_store" {
  name               = "${local.news_store_name}-role"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json

  tags = {
    Name = "${local.news_store_name}-role"
  }
}

# The event source mapping polls the queue with the function's role, so the
# role needs the actions of the AWSLambdaSQSQueueExecutionRole managed
# policy, narrowed to the one queue.
data "aws_iam_policy_document" "news_store" {
  statement {
    sid       = "ConsumeSummarizedQueue"
    effect    = "Allow"
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
    resources = [aws_sqs_queue.news_summarized.arn]
  }

  statement {
    sid       = "ReadInternalApiToken"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.internal_api_token.arn]
  }

  statement {
    sid       = "WriteLogs"
    effect    = "Allow"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.news_store.arn}:*"]
  }

  statement {
    sid       = "WriteSummaryArchive"
    effect    = "Allow"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.summary_archive.arn}/summarized/*"]
  }
}

resource "aws_iam_role_policy" "news_store" {
  name   = local.news_store_name
  role   = aws_iam_role.news_store.id
  policy = data.aws_iam_policy_document.news_store.json
}

resource "aws_lambda_function" "news_store" {
  function_name    = local.news_store_name
  role             = aws_iam_role.news_store.arn
  runtime          = "python3.13"
  architectures    = ["x86_64"]
  handler          = "handler.handler"
  filename         = data.archive_file.news_store.output_path
  source_code_hash = data.archive_file.news_store.output_base64sha256
  layers           = [var.powertools_layer_arn]
  memory_size      = 256
  timeout          = var.news_store_timeout_seconds

  environment {
    variables = {
      API_URL                 = "https://${local.fqdn}${var.internal_api_path}"
      TOKEN_PARAMETER         = aws_ssm_parameter.internal_api_token.name
      TOKEN_HEADER            = var.internal_api_token_header
      REQUEST_TIMEOUT_SECONDS = "8"
      # Lets the handler count the failures that send a message to the DLQ
      # (the DlqBound metric) without repeating the queue's setting.
      MAX_RECEIVE_COUNT = tostring(jsondecode(aws_sqs_queue_redrive_policy.news_summarized.redrive_policy).maxReceiveCount)
      ARCHIVE_BUCKET    = aws_s3_bucket.summary_archive.bucket
    }
  }

  lifecycle {
    ignore_changes = [filename, source_code_hash]
  }

  depends_on = [aws_cloudwatch_log_group.news_store]

  tags = {
    Name = local.news_store_name
  }
}

# Five messages at 8 seconds each stay under the 45-second timeout, and the
# queue's 300-second visibility timeout covers the six function timeouts AWS
# recommends. At most two functions run at once, so a backlog does not crowd
# the small instance.
#
# The EventCount group publishes the mapping's own metrics in AWS/Lambda under
# the EventSourceMappingUUID dimension. The pipeline dashboard graphs three of
# them: PolledEventCount, DeletedEventCount and FailedInvokeEventCount, the
# only metric that catches a mapping unable to invoke the function at all.
# The group also brings InvokedEventCount, close to PolledEventCount here
# without filters or throttling, and FilteredOutEventCount, always zero
# without filter_criteria. Nothing is published while the mapping is off.
resource "aws_lambda_event_source_mapping" "news_store" {
  event_source_arn        = aws_sqs_queue.news_summarized.arn
  function_name           = aws_lambda_function.news_store.arn
  batch_size              = 5
  function_response_types = ["ReportBatchItemFailures"]
  enabled                 = false

  scaling_config {
    maximum_concurrency = 2
  }

  metrics_config {
    metrics = ["EventCount"]
  }

  lifecycle {
    ignore_changes = [enabled]
  }

  # Lambda checks the queue permissions when it creates the mapping.
  depends_on = [aws_iam_role_policy.news_store]

  tags = {
    Name = local.news_store_name
  }
}

# Alerts when storing keeps failing. The handler publishes StoreFailed through
# EMF (summary-pipeline/storer/storer/handler.py), the total without a
# Reason dimension, zeros included. Lambda's Errors metric cannot do this:
# with raise_on_entire_batch_failure=False it stays zero even when every post
# fails. A failed message comes back after the 300-second visibility timeout,
# so failures in two 15-minute periods in a row mean they persist, while a
# single failure that succeeds on its retry does not alert. Messages that fail
# for good also reach the DLQ and its alarm. Nothing is published while the
# mapping is off, which is not a failure.
resource "aws_cloudwatch_metric_alarm" "news_store_failed" {
  alarm_name        = "${local.news_store_name}-store-failed"
  alarm_description = "[Urgent] Impact: ${aws_lambda_function.news_store.function_name} kept failing to store results from ${aws_sqs_queue.news_summarized.name} in two 15-minute periods in a row, so new summaries are not reaching the service. First action: find the cause in its log group with Logs Insights: filter ispresent(Reason) | fields Reason, status, article_id, receive_count. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = local.news_store_namespace
  metric_name = "StoreFailed"
  dimensions = {
    FunctionName = aws_lambda_function.news_store.function_name
  }

  statistic           = "Sum"
  period              = 900
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${local.news_store_name}-store-failed"
  }
}

# Lets the hibernate and wake workflows find the mapping without a hardcoded
# ID, as /scrolit/dev/instance-id does for the instance.
resource "aws_ssm_parameter" "news_store_mapping_uuid" {
  name        = "/${var.project}/${var.stage}/news-store-mapping-uuid"
  description = "UUID of the news store Lambda's SQS event source mapping"
  type        = "String"
  value       = aws_lambda_event_source_mapping.news_store.uuid

  tags = {
    Name = "${var.project}-${var.stage}-news-store-mapping-uuid"
  }
}

# The instance power role (bootstrap/dev_instance_power_role.tf) turns the
# mapping off before the instance hibernates and back on after it wakes, so
# results wait in the queue instead of failing three times into the DLQ while
# the API is down. The permission is attached from here because only this
# configuration knows the mapping's ARN.
data "aws_iam_role" "dev_instance_power" {
  name = "${var.project}-github-actions-dev-instance-power"
}

data "aws_iam_policy_document" "news_store_mapping_toggle" {
  # GetEventSourceMapping lets wake-dev.yml and hibernate-dev.yml wait until
  # the mapping reaches Enabled or Disabled, since the update call returns
  # while still Enabling or Disabling.
  statement {
    sid       = "ToggleNewsStoreMapping"
    effect    = "Allow"
    actions   = ["lambda:UpdateEventSourceMapping", "lambda:GetEventSourceMapping"]
    resources = [aws_lambda_event_source_mapping.news_store.arn]
  }

  statement {
    sid       = "ReadNewsStoreMappingUuid"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.news_store_mapping_uuid.arn]
  }
}

resource "aws_iam_role_policy" "news_store_mapping_toggle" {
  name   = "${local.news_store_name}-mapping-toggle"
  role   = data.aws_iam_role.dev_instance_power.name
  policy = data.aws_iam_policy_document.news_store_mapping_toggle.json
}

# The backend reads the same token to check the header. Every container on
# the instance gets the instance role's permissions, but this is a read of
# one parameter that only the backend uses.
data "aws_iam_policy_document" "dev_server_internal_api_token" {
  statement {
    sid       = "ReadInternalApiToken"
    effect    = "Allow"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.internal_api_token.arn]
  }
}

resource "aws_iam_role_policy" "dev_server_internal_api_token" {
  name   = "${var.project}-${var.stage}-internal-api-token-read"
  role   = aws_iam_role.dev_server.id
  policy = data.aws_iam_policy_document.dev_server_internal_api_token.json
}
