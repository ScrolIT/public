# Dashboard over the queues between the crawler, the poller and the news
# store. The first row, in quarters (width 6 of 24), holds the depth and age
# of the crawled queue's DLQ and then of the summarized queue's DLQ. The other
# rows are on a grid of thirds (width 8). The second is the summarized queue:
# its depth, the age behind the news_summarized_old alarm, and the poller's
# sends into it. The third is the crawled queue: its depth, the age behind the
# news_old alarm, and the poller's receives and deletes. The poller runs
# outside AWS and publishes no metrics of its own, so its graphs come from the
# queues around it.
# The next three rows are the news store Lambda (GitHub issue #27). The
# fourth shows what it stored, from the metrics its handler publishes through
# EMF; the fifth how it ran, from Lambda's and its event source mapping's
# built-in metrics; the sixth, a full-width table, its failure log lines.
# Lambda's Errors is left out: the handler reports failed messages instead of
# raising, so it stays zero even when every store fails.
# The seventh row shows whether the local poller has paused, and counts the
# failures the summarizers catch and retry, from the metric filters in
# runtime_errors.tf (GitHub issue #87).
# The last two rows are full-width tables of the warnings and errors of the
# poller and its model server, shipped from the GPU host by Fluent Bit
# (logs.tf, GitHub issue #33). Empty tables do not prove the host is
# healthy: Fluent Bit may be down too, so check the crawled queue's age as well.
#
# The queue graphs use the queues' built-in SQS metrics. The DLQs'
# NumberOfMessagesSent is left out: it counts only the over-length articles
# the crawler sends directly, not the messages SQS moves there after
# maxReceiveCount failures, so it would understate the inflow.
#
# The age graphs divide the metric with an expression, but CloudWatch still
# labels the axis with the source metric's unit (Seconds), so they hide the
# unit and name the axis themselves.
resource "aws_cloudwatch_dashboard" "pipeline" {
  dashboard_name = "${var.project}-${var.stage}-pipeline"

  dashboard_body = jsonencode({
    start          = "-P7D"
    periodOverride = "inherit"
    widgets = [
      # Waiting is the metric and statistic behind the news_dlq_not_empty
      # alarm (sqs.tf). Received or hidden messages are ones someone is looking
      # at, or that redrive-dlq.sh skipped and hid for up to 11 hours, so the
      # DLQ is empty only when both lines are at zero. SQS stops sending
      # metrics for a queue that stays empty, so gaps mean an empty DLQ.
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 6
        height = 6
        properties = {
          title   = "Messages in ${aws_sqs_queue.news_dlq.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Maximum"
          period  = 300
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.news_dlq.name, { label = "Waiting" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesNotVisible", "QueueName", aws_sqs_queue.news_dlq.name, { label = "Received or hidden" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # In days. A line that keeps climbing means nobody has looked at the
      # messages. For messages SQS moved, the age counts from the move, while
      # they are deleted 14 days after they first entered the source queue, so
      # they can expire well before the line reaches 14.
      {
        type   = "metric"
        x      = 6
        y      = 0
        width  = 6
        height = 6
        properties = {
          title   = "Oldest message in ${aws_sqs_queue.news_dlq.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          period  = 300
          metrics = [
            [{ expression = "age / 86400", label = "Oldest message age", id = "days" }],
            ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.news_dlq.name, { id = "age", stat = "Maximum", visible = false }]
          ]
          yAxis = { left = { min = 0, label = "Days", showUnits = false } }
        }
      },
      # The same two graphs for the summarized queue's DLQ and its
      # news_summarized_dlq_not_empty alarm.
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 6
        height = 6
        properties = {
          title   = "Messages in ${aws_sqs_queue.news_summarized_dlq.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Maximum"
          period  = 300
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.news_summarized_dlq.name, { label = "Waiting" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesNotVisible", "QueueName", aws_sqs_queue.news_summarized_dlq.name, { label = "Received or hidden" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      {
        type   = "metric"
        x      = 18
        y      = 0
        width  = 6
        height = 6
        properties = {
          title   = "Oldest message in ${aws_sqs_queue.news_summarized_dlq.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          period  = 300
          metrics = [
            [{ expression = "age / 86400", label = "Oldest message age", id = "days" }],
            ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.news_summarized_dlq.name, { id = "age", stat = "Maximum", visible = false }]
          ]
          yAxis = { left = { min = 0, label = "Days", showUnits = false } }
        }
      },
      # Visible messages wait for the news store mapping, which stays off
      # while the dev instance hibernates, so the waiting count rises then and
      # drains after a wake. Not visible ones are being stored or wait out the
      # 300-second visibility timeout after a failed store. A waiting count
      # that keeps growing while the instance is awake is the backlog behind
      # the news_summarized_old alarm.
      {
        type   = "metric"
        x      = 0
        y      = 6
        width  = 8
        height = 6
        properties = {
          title   = "Messages in ${aws_sqs_queue.news_summarized.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Maximum"
          period  = 300
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.news_summarized.name, { label = "Waiting" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesNotVisible", "QueueName", aws_sqs_queue.news_summarized.name, { label = "In flight or retrying" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # The metric behind the news_summarized_old alarm (sqs.tf), in hours,
      # with the alarm's threshold drawn as a line taken from the alarm
      # itself. A line that climbs steadily means the news store mapping is
      # not receiving.
      {
        type   = "metric"
        x      = 8
        y      = 6
        width  = 8
        height = 6
        properties = {
          title   = "Oldest message in ${aws_sqs_queue.news_summarized.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          period  = 300
          metrics = [
            [{ expression = "age / 3600", label = "Oldest message age", id = "hours" }],
            ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.news_summarized.name, { id = "age", stat = "Maximum", visible = false }]
          ]
          annotations = {
            horizontal = [
              { label = "${aws_cloudwatch_metric_alarm.news_summarized_old.alarm_name} threshold", value = aws_cloudwatch_metric_alarm.news_summarized_old.threshold / 3600 },
            ]
          }
          yAxis = { left = { min = 0, label = "Hours", showUnits = false } }
        }
      },
      # Only the poller sends to the summarized queue, so its sends are the
      # poller's successful summaries.
      {
        type   = "metric"
        x      = 16
        y      = 6
        width  = 8
        height = 6
        properties = {
          title   = "Summaries sent to ${aws_sqs_queue.news_summarized.name} per hour"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 3600
          metrics = [
            ["AWS/SQS", "NumberOfMessagesSent", "QueueName", aws_sqs_queue.news_summarized.name, { label = "Summarized" }]
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # Visible messages wait for the poller; not visible ones are being
      # summarized or wait out a retry delay. A visible count that keeps
      # growing is the backlog behind the news_old alarm.
      {
        type   = "metric"
        x      = 0
        y      = 12
        width  = 8
        height = 6
        properties = {
          title   = "Messages in ${aws_sqs_queue.news.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Maximum"
          period  = 300
          metrics = [
            ["AWS/SQS", "ApproximateNumberOfMessagesVisible", "QueueName", aws_sqs_queue.news.name, { label = "Waiting" }],
            ["AWS/SQS", "ApproximateNumberOfMessagesNotVisible", "QueueName", aws_sqs_queue.news.name, { label = "In flight or retrying" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # The metric behind the news_old alarm (sqs.tf), in hours, with the
      # alarm's threshold drawn as a line taken from the alarm itself. A line
      # that climbs steadily means the poller is not receiving.
      {
        type   = "metric"
        x      = 8
        y      = 12
        width  = 8
        height = 6
        properties = {
          title   = "Oldest message in ${aws_sqs_queue.news.name}"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          period  = 300
          metrics = [
            [{ expression = "age / 3600", label = "Oldest message age", id = "hours" }],
            ["AWS/SQS", "ApproximateAgeOfOldestMessage", "QueueName", aws_sqs_queue.news.name, { id = "age", stat = "Maximum", visible = false }]
          ]
          annotations = {
            horizontal = [
              { label = "${aws_cloudwatch_metric_alarm.news_old.alarm_name} threshold", value = aws_cloudwatch_metric_alarm.news_old.threshold / 3600 },
            ]
          }
          yAxis = { left = { min = 0, label = "Hours", showUnits = false } }
        }
      },
      # Received counts every receive, retries included, and the poller
      # deletes only after a summary is sent, so the gap between the lines is
      # roughly the failed attempts.
      {
        type   = "metric"
        x      = 16
        y      = 12
        width  = 8
        height = 6
        properties = {
          title   = "Received and deleted from ${aws_sqs_queue.news.name} per hour"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 3600
          metrics = [
            ["AWS/SQS", "NumberOfMessagesReceived", "QueueName", aws_sqs_queue.news.name, { label = "Received" }],
            ["AWS/SQS", "NumberOfMessagesDeleted", "QueueName", aws_sqs_queue.news.name, { label = "Deleted" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # The handler publishes Stored and StoreFailed with zeros on every
      # invocation, so a flat zero line means it ran without storing, and a
      # gap means it did not run (the mapping is off while the instance
      # hibernates). Stored counts only new articles (201); a result for an
      # article already stored (200) succeeds without being counted.
      # DlqBound is the part of StoreFailed that failed for the last time and
      # goes to the summarized DLQ.
      {
        type   = "metric"
        x      = 0
        y      = 18
        width  = 8
        height = 6
        properties = {
          title   = "Results stored by ${aws_lambda_function.news_store.function_name} per hour"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 3600
          metrics = [
            [local.news_store_namespace, "Stored", "FunctionName", aws_lambda_function.news_store.function_name, { label = "Stored" }],
            [local.news_store_namespace, "StoreFailed", "FunctionName", aws_lambda_function.news_store.function_name, { label = "Failed" }],
            [local.news_store_namespace, "DlqBound", "FunctionName", aws_lambda_function.news_store.function_name, { label = "Failed for good (to the DLQ)" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # 4xx is mostly the token (401, 403), 5xx the backend, network an
      # instance that is down or a CloudFront problem, and other anything
      # else, such as failing to read the token from SSM. Each failure is
      # published on its own with the article in its properties, so only
      # reasons that occurred have data points.
      {
        type   = "metric"
        x      = 8
        y      = 18
        width  = 8
        height = 6
        properties = {
          title   = "Store failures by reason per hour"
          region  = var.region
          view    = "timeSeries"
          stacked = true
          stat    = "Sum"
          period  = 3600
          metrics = [
            for reason in ["4xx", "5xx", "network", "other"] :
            [local.news_store_namespace, "StoreFailed", "FunctionName", aws_lambda_function.news_store.function_name, "Reason", reason, { label = reason }]
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # In minutes, for new articles only. Crawl to store covers the whole
      # pipeline, including the wait for the poller's GPU host; summary to
      # store is the wait in the summarized queue plus the store itself, so
      # the gap between them is the time to summarize.
      {
        type   = "metric"
        x      = 16
        y      = 18
        width  = 8
        height = 6
        properties = {
          title   = "Time until an article is stored"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          period  = 3600
          metrics = [
            [{ expression = "e2e_p50 / 60", label = "Crawl to store (median)", id = "e2e_p50_min" }],
            [{ expression = "e2e_max / 60", label = "Crawl to store (max)", id = "e2e_max_min" }],
            [{ expression = "s2s_p50 / 60", label = "Summary to store (median)", id = "s2s_p50_min" }],
            [local.news_store_namespace, "EndToEndLatency", "FunctionName", aws_lambda_function.news_store.function_name, { id = "e2e_p50", stat = "p50", visible = false }],
            [local.news_store_namespace, "EndToEndLatency", "FunctionName", aws_lambda_function.news_store.function_name, { id = "e2e_max", stat = "Maximum", visible = false }],
            [local.news_store_namespace, "SummaryToStoreLatency", "FunctionName", aws_lambda_function.news_store.function_name, { id = "s2s_p50", stat = "p50", visible = false }],
          ]
          yAxis = { left = { min = 0, label = "Minutes", showUnits = false } }
        }
      },
      # One invocation is a batch of up to five messages, so this is not a
      # count of articles. Zero while the mapping is off.
      {
        type   = "metric"
        x      = 0
        y      = 24
        width  = 8
        height = 6
        properties = {
          title   = "Invocations of ${aws_lambda_function.news_store.function_name} per hour"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 3600
          metrics = [
            ["AWS/Lambda", "Invocations", "FunctionName", aws_lambda_function.news_store.function_name, { label = "Invocations" }]
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # Duration is one batch, ApiLatency one post as the handler sees it.
      # The function times out at news_store_timeout_seconds, and each post
      # gives up after REQUEST_TIMEOUT_SECONDS.
      {
        type   = "metric"
        x      = 8
        y      = 24
        width  = 8
        height = 6
        properties = {
          title   = "Batch duration and internal API latency"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          period  = 3600
          metrics = [
            ["AWS/Lambda", "Duration", "FunctionName", aws_lambda_function.news_store.function_name, { label = "Batch (average)", stat = "Average" }],
            ["AWS/Lambda", "Duration", "FunctionName", aws_lambda_function.news_store.function_name, { label = "Batch (max)", stat = "Maximum" }],
            [local.news_store_namespace, "ApiLatency", "FunctionName", aws_lambda_function.news_store.function_name, { label = "API call (median)", stat = "p50" }],
            [local.news_store_namespace, "ApiLatency", "FunctionName", aws_lambda_function.news_store.function_name, { label = "API call (p99)", stat = "p99" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # The mapping's own counts (metrics_config in news_store.tf). Polled
      # shows that it reads the queue and Deleted that stored messages leave
      # it. FailedInvoke counts messages the function was not invoked with
      # (a deleted function, a missing permission), which no other metric
      # catches, but also those of failed invocations and the failed messages
      # the handler reports, so read it with Store failures beside it.
      {
        type   = "metric"
        x      = 16
        y      = 24
        width  = 8
        height = 6
        properties = {
          title   = "Messages handled by the news store mapping per hour"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 3600
          metrics = [
            ["AWS/Lambda", "PolledEventCount", "EventSourceMappingUUID", aws_lambda_event_source_mapping.news_store.uuid, { label = "Polled" }],
            ["AWS/Lambda", "DeletedEventCount", "EventSourceMappingUUID", aws_lambda_event_source_mapping.news_store.uuid, { label = "Deleted" }],
            ["AWS/Lambda", "FailedInvokeEventCount", "EventSourceMappingUUID", aws_lambda_event_source_mapping.news_store.uuid, { label = "Failed invoke" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # The news store's failures as the handler logs them, one WARNING line
      # per failed message with its article, status or network error and
      # receive count, plus ERROR lines and Lambda timeouts. The graphs above
      # count failures; this names them. Successful stores (INFO, hundreds a
      # day) are left out so failures do not drown in them; the backend's
      # side of those is in the app logs dashboard. The EMF JSON lines carry
      # the same failures as properties but start with "{", so the filter
      # leaves them out.
      {
        type   = "log"
        x      = 0
        y      = 30
        width  = 24
        height = 6
        properties = {
          title  = "News store failures: warnings, errors and timeouts"
          region = var.region
          view   = "table"
          query = join("\n", [
            "SOURCE '${aws_cloudwatch_log_group.news_store.name}'",
            "| filter @message like /^\\[(WARNING|ERROR)\\]/",
            # Lambda writes its own lines for timeouts and crashes with no
            # [LEVEL] prefix: "Task timed out" in the old plain-text format,
            # and "Status: timeout" or "Status: error" on the REPORT (or
            # INIT_REPORT) line in the new one, which drops the "Task timed
            # out" line. Such an invocation publishes no metrics, so this is
            # its only trace on the dashboard.
            "  or @message like /Task timed out|Status: (timeout|error)/",
            "| parse @message /^\\[(?<level>[A-Z]+)\\]\\s+\\d{4}-\\d\\d-\\d\\dT\\S+\\s+\\S+\\s+(?<msg>.*)/",
            "| fields coalesce(msg, @message) as message",
            "| sort @timestamp desc",
            "| display @timestamp, level, message",
            "| limit 500",
          ])
        }
      },
      # The first graph is the line a paused poller logs every five minutes: any
      # point means it was paused then. In the other two, one point is the
      # failed attempts in five minutes, retries included. The filters publish
      # nothing while nothing fails, so an empty graph is the normal state, but
      # also what stopped logs look like. The first two
      # graphs are the metrics behind the runtime_error alarms; the third has
      # no alarm until its threshold is decided.
      {
        type   = "metric"
        x      = 0
        y      = 36
        width  = 8
        height = 6
        properties = {
          title   = "Local poller: paused (receiving nothing)"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 300
          metrics = [
            [local.runtime_error_filters["poller-paused"].namespace, local.runtime_error_filters["poller-paused"].metric_name, { label = "poller_paused lines" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      {
        type   = "metric"
        x      = 8
        y      = 36
        width  = 8
        height = 6
        properties = {
          title   = "${aws_lambda_function.summarizer.function_name}: authentication failures"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 300
          metrics = [
            [local.runtime_error_filters["summarizer-generation-auth-failed"].namespace, local.runtime_error_filters["summarizer-generation-auth-failed"].metric_name, { label = "Generation (OpenRouter 401)" }],
            [local.runtime_error_filters["summarizer-verification-auth-failed"].namespace, local.runtime_error_filters["summarizer-verification-auth-failed"].metric_name, { label = "Verification (Jev 401)" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      {
        type   = "metric"
        x      = 16
        y      = 36
        width  = 8
        height = 6
        properties = {
          title   = "Local poller: unclassified failures (no alarm)"
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = 300
          metrics = [
            [local.runtime_error_filters["poller-unknown-failure"].namespace, local.runtime_error_filters["poller-unknown-failure"].metric_name, { label = "UNKNOWN" }],
          ]
          yAxis = { left = { min = 0 } }
        }
      },
      # The poller logs one JSON object per line (summary-pipeline/poller/
      # README.md), whose fields Logs Insights finds by itself. A failed
      # receive is one poller_failure line; stage and error_code say where and
      # why, and message_id finds the message in the DLQ. A paused poller adds
      # a poller_paused line every five minutes.
      {
        type   = "log"
        x      = 0
        y      = 42
        width  = 24
        height = 6
        properties = {
          title  = "Local poller: warnings and errors"
          region = var.region
          view   = "table"
          query = join("\n", [
            "SOURCE '${aws_cloudwatch_log_group.poller.name}'",
            "| filter level in ['WARNING', 'ERROR', 'CRITICAL']",
            "| sort @timestamp desc",
            "| display @timestamp, level, event, stage, error_code, http_status, receive_count, coalesce(error, message) as detail, article_id, message_id",
            "| limit 500",
          ])
        }
      },
      # llama-server lines are "<UTC time> <time since start> <level letter>
      # <text>". Dropping the info and debug lines, rather than picking W and
      # E, keeps the ones without a level: a failed assertion, a CUDA error,
      # start.sh's own messages. The prompt cache warning is routine, hundreds
      # a day.
      {
        type   = "log"
        x      = 0
        y      = 48
        width  = 24
        height = 6
        properties = {
          title  = "Local model server (llama-server): warnings and errors"
          region = var.region
          view   = "table"
          query = join("\n", [
            "SOURCE '${aws_cloudwatch_log_group.llm.name}'",
            "| filter @message not like /^\\S+ [\\d.]+ [ID] /",
            "  and @message not like /making room for prompt cache entry/",
            "| sort @timestamp desc",
            "| display @timestamp, @message",
            "| limit 500",
          ])
        }
      },
    ]
  })
}
