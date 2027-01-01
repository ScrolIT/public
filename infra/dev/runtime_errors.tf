# Failures the summarizers catch and retry, counted from their JSON logs
# (GitHub issue #87). Lambda's Errors and the DLQ alarms miss or lag behind
# these: the local poller has no Lambda metrics, and the summarizer Lambda
# returns failed messages in batchItemFailures without raising.
#
# Each receive that fails logs exactly one poller_failure (local poller) or
# summarizer_failure (Lambda) line, so one matched line is one failed attempt
# and a retried message counts again. poller_paused is different: the local
# poller stops receiving when its key or credit is refused, or when six
# different messages fail in a row, and logs it every five minutes until an
# article succeeds. It tells that the poller is paused, not how much failed.
#
# The patterns match the event names and error codes in
# summary-pipeline/poller/poller/ (main.py, breaker.py, lambda_handler.py,
# errors.py); renaming one there empties its metric without any error.
#
# Two rules keep the cost down:
# - No default_value. A custom metric is billed for the hours it has data, so
#   these cost nothing while nothing fails. The price is that no data also
#   means the logs may have stopped; the news_old alarm covers that.
# - No dimensions. article_id, message_id and URLs would create one metric per
#   value. Look those up with Logs Insights.
locals {
  runtime_error_filters = {
    # Whatever the reason: error_code in the line tells it.
    poller-paused = {
      log_group   = aws_cloudwatch_log_group.poller.name
      pattern     = "{ $.event = \"poller_paused\" }"
      namespace   = "ScrolIT/Poller"
      metric_name = "PollerPaused"
    }
    # An exception errors.py does not name: a bug, or an error worth its own
    # code. One is worth a look, and none occurred in the first 1,120 articles
    # (GitHub issue #92). Only the local poller's are counted; the Lambda's
    # reach the DLQ alarm if they persist.
    poller-unknown-failure = {
      log_group   = aws_cloudwatch_log_group.poller.name
      pattern     = "{ $.event = \"poller_failure\" && $.error_code = \"UNKNOWN\" }"
      namespace   = "ScrolIT/Poller"
      metric_name = "UnknownFailure"
    }
    # The error code alone tells the Lambda's two stages apart: LLM_* comes
    # from generation and JEV_* from verification.
    summarizer-generation-auth-failed = {
      log_group   = aws_cloudwatch_log_group.summarizer.name
      pattern     = "{ $.event = \"summarizer_failure\" && $.error_code = \"LLM_AUTH_FAILED\" }"
      namespace   = "ScrolIT/Summarizer"
      metric_name = "GenerationAuthFailed"
    }
    summarizer-verification-auth-failed = {
      log_group   = aws_cloudwatch_log_group.summarizer.name
      pattern     = "{ $.event = \"summarizer_failure\" && $.error_code = \"JEV_AUTH_FAILED\" }"
      namespace   = "ScrolIT/Summarizer"
      metric_name = "VerificationAuthFailed"
    }
  }

  runtime_error_alarms = {
    poller-paused                       = "[Urgent] Impact: articles keep failing in the local poller, so it stopped receiving. They wait in the queue, unless the summarizer Lambda fallback takes them. First action: read error_code and stage in the latest poller_paused log line. *_AUTH_FAILED: replace the key on the GPU host and recreate the poller. *_BILLING_FAILED or a spending limit: top up or raise the limit. MESSAGE_*: compare the crawler and poller versions. Otherwise: read the traceback in the poller_failure lines before it. Dashboard: ${local.pipeline_dashboard_url}"
    poller-unknown-failure              = "[Review] Impact: the local poller failed on an article with an error it does not recognize, so its cause is not classified. The article is retried and moves to the DLQ after three failed receives; other articles usually go on. First action: read error and traceback in every poller_failure line with error_code UNKNOWN since this alarm began, because later ones send no new alert. Then fix the bug, or give the error its own code in errors.py. Dashboard: ${local.pipeline_dashboard_url}"
    summarizer-generation-auth-failed   = "[Urgent] Impact: OpenRouter rejected the summarizer Lambda's API key (HTTP 401) while generating, so the fallback cannot summarize. First action: check the SSM parameter ${aws_ssm_parameter.openrouter_api_key.name}. The local poller uses another key. Dashboard: ${local.pipeline_dashboard_url}"
    summarizer-verification-auth-failed = "[Urgent] Impact: Jev rejected the summarizer Lambda's API key (HTTP 401) while verifying, so the fallback cannot finish any summary. First action: check the SSM parameter ${aws_ssm_parameter.openrouter_api_key.name} and its access to Jev. The local poller uses another key. Dashboard: ${local.pipeline_dashboard_url}"
  }
}

resource "aws_cloudwatch_log_metric_filter" "runtime_error" {
  for_each = local.runtime_error_filters

  name           = "${var.project}-${var.stage}-${each.key}"
  log_group_name = each.value.log_group
  pattern        = each.value.pattern

  metric_transformation {
    namespace = each.value.namespace
    name      = each.value.metric_name
    value     = "1"
    unit      = "Count"
  }
}

resource "aws_cloudwatch_metric_alarm" "runtime_error" {
  for_each = local.runtime_error_alarms

  alarm_name        = "${var.project}-${var.stage}-${each.key}"
  alarm_description = each.value

  namespace   = aws_cloudwatch_log_metric_filter.runtime_error[each.key].metric_transformation[0].namespace
  metric_name = aws_cloudwatch_log_metric_filter.runtime_error[each.key].metric_transformation[0].name

  # One failure in any of the last six periods is enough, so the first one
  # raises the alarm at once. It returns to OK only after about 30 minutes
  # without a failure: an article can take up to 20 minutes to reach the
  # verification that fails, and with a single period the alarm would go
  # back and forth between articles, sending an alert each time. A paused
  # local poller logs every five minutes, which keeps its alarm in ALARM.
  # For UNKNOWN the window joins an article's retries into one alert.
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 6
  datapoints_to_alarm = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  # The metric has no data while nothing fails. OK therefore does not prove
  # recovery: a stopped poller, Fluent Bit or fallback mapping looks the same.
  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${var.project}-${var.stage}-${each.key}"
  }
}
