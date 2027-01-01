# Queue between the crawler and the poller. The message body format is
# defined in summary-pipeline/common/news-crawled-message.schema.json.
locals {
  news_queue_name = "${var.project}-${var.stage}-news-crawled"
}

# The DLQ of the news queue: articles that still have to be summarized. It
# holds articles the summarizer (the poller or the fallback Lambda) received
# maxReceiveCount times without deleting, which SQS moves here with the
# DeadLetterQueueSourceArn attribute, and articles over the length limit,
# which the crawler sends here directly, without that attribute, because they
# most likely come from a crawler bug.
#
# Until GitHub issue #35 the summarized queue shared this DLQ, so messages
# from before the split can still be summary results; their
# DeadLetterQueueSourceArn names the summarized queue.
resource "aws_sqs_queue" "news_dlq" {
  name                      = "${local.news_queue_name}-dlq"
  message_retention_seconds = 1209600 # 14 days, the maximum
  sqs_managed_sse_enabled   = true

  tags = {
    Name = "${local.news_queue_name}-dlq"
  }
}

# The DLQ of the summarized queue: summaries that already exist but that the
# news store Lambda failed to finish storing maxReceiveCount times. The card
# may already be in the database, when only the S3 archive write failed.
resource "aws_sqs_queue" "news_summarized_dlq" {
  name                      = "${aws_sqs_queue.news_summarized.name}-dlq"
  message_retention_seconds = 1209600 # 14 days, the maximum
  sqs_managed_sse_enabled   = true

  tags = {
    Name = "${aws_sqs_queue.news_summarized.name}-dlq"
  }
}

resource "aws_sqs_queue" "news" {
  name                    = local.news_queue_name
  sqs_managed_sse_enabled = true

  # 14 days, the maximum, so articles crawled while the poller is down wait
  # for it rather than expire. Standard queues expire a message by its first
  # enqueue time, which a move to the DLQ keeps: a message that waited 10 days
  # here and then failed has 4 days left in the DLQ, and one that waits the
  # full 14 days expires here without reaching the DLQ. The DLQ is already at
  # the maximum, so this cannot be lengthened.
  message_retention_seconds = 1209600

  # Long polling: a receive waits up to 20 seconds for a message.
  receive_wait_time_seconds = 20

  # Must exceed the time the poller takes per message, or the message
  # becomes visible again mid-processing and is summarized twice.
  visibility_timeout_seconds = 1800 # 30 minutes

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.news_dlq.arn
    maxReceiveCount     = 3
  })

  tags = {
    Name = local.news_queue_name
  }
}

# Summary results from the poller, one message per article, waiting to be
# stored. The body format is defined in
# summary-pipeline/common/news-summarized-message.schema.json. The news store
# Lambda (news_store.tf) consumes it while its event source mapping is on;
# while the mapping is off, results wait here for up to the retention period,
# watched by the age alarm below.
resource "aws_sqs_queue" "news_summarized" {
  name                    = "${var.project}-${var.stage}-news-summarized"
  sqs_managed_sse_enabled = true

  message_retention_seconds = 1209600 # 14 days, the maximum
  receive_wait_time_seconds = 20

  # The news store Lambda (news_store.tf) consumes it through an event source
  # mapping. AWS recommends at least six times the function timeout:
  # 6 x var.news_store_timeout_seconds (45) = 270.
  visibility_timeout_seconds = 300

  tags = {
    Name = "${var.project}-${var.stage}-news-summarized"
  }
}

# Set apart from the queue for ordering. SQS refuses a redrive policy that
# points at a DLQ whose redrive allow policy does not list the queue, and the
# allow policy below needs this queue's ARN. So the queue is created first,
# then added to the allow policy, and only then given its redrive policy.
resource "aws_sqs_queue_redrive_policy" "news_summarized" {
  queue_url = aws_sqs_queue.news_summarized.id

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.news_summarized_dlq.arn
    maxReceiveCount     = 3
  })

  depends_on = [aws_sqs_queue_redrive_allow_policy.news_summarized_dlq]
}

# Each DLQ accepts only its own source queue. This does not limit SendMessage,
# so the crawler can still send to the crawled one directly.
resource "aws_sqs_queue_redrive_allow_policy" "news_summarized_dlq" {
  queue_url = aws_sqs_queue.news_summarized_dlq.id

  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.news_summarized.arn]
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "news_dlq" {
  queue_url = aws_sqs_queue.news_dlq.id

  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.news.arn]
  })

  # The summarized queue used this DLQ before it had its own. Move it away
  # first, so it never points at a DLQ that no longer allows it.
  depends_on = [aws_sqs_queue_redrive_policy.news_summarized]
}

# The alarms on the two DLQs. Each fires as soon as a single message waits in
# its queue, whatever the state of the other. CloudWatch notifies only on a
# state change, so more messages arriving while it is in ALARM send nothing.
resource "aws_cloudwatch_metric_alarm" "news_dlq_not_empty" {
  alarm_name        = "${local.news_queue_name}-dlq-not-empty"
  alarm_description = "[Review] Impact: articles in ${aws_sqs_queue.news_dlq.name} will not be summarized until someone handles them. Summarizing failed 3 times, or the crawler sent an over-length article directly (content.truncated is true). More articles arriving while this is in ALARM send no new alert. First action: check the summarizer logs, and whether the result was already sent, before redriving. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = "AWS/SQS"
  metric_name = "ApproximateNumberOfMessagesVisible"
  dimensions = {
    QueueName = aws_sqs_queue.news_dlq.name
  }

  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  # SQS stops sending metrics for a queue that stays empty for a while, so
  # missing data means an empty queue.
  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${local.news_queue_name}-dlq-not-empty"
  }
}

# The not-empty alarms say nothing more once they are in ALARM: in December 2026
# the news DLQ grew from 8 to 1,223 messages without another alert (GitHub
# issue #91). These compare the highest count of the last 3 hours with that of
# the 3 hours before. Normally at most 2 articles a day reach the news DLQ, all
# over the length limit; replaying 30 days of its data, an increase of 5 matched
# that outage and nothing else. The summarized DLQ is normally empty and uses
# the same threshold.
#
# Redriving hides messages, and they must not look like new failures when they
# come back, so hidden ones are added. The two metrics are aggregated before
# they are added, so the maximum of both would count a message twice if it was
# visible and hidden within the same 3 hours. The maximum of one plus the
# minimum of the other stays the same when messages only change sides.
resource "aws_cloudwatch_metric_alarm" "dlq_surge" {
  for_each = {
    news = {
      queue  = aws_sqs_queue.news_dlq.name
      impact = "so articles keep failing or the crawler sends many over-length ones. They are not summarized until someone handles them."
      action = "check poller-paused and whether the summarizer Lambda fallback is on, since the Lambda does not stop by itself; if it keeps failing, disable its event source mapping. If content.truncated is true in the messages, check the crawler."
    }
    news_summarized = {
      queue  = aws_sqs_queue.news_summarized_dlq.name
      impact = "so finished summaries keep failing to be stored and may be missing from the service."
      action = "check news-store-store-failed, the news store logs and the backend API. The cards may already be stored, so check the database before redriving."
    }
  }

  alarm_name        = "${each.value.queue}-surge"
  alarm_description = "[Review] Impact: ${each.value.queue} grew by 5 or more messages in 3 hours, ${each.value.impact} First action: ${each.value.action} Fix the cause before redriving. Dashboard: ${local.pipeline_dashboard_url}"

  metric_query {
    id          = "increase"
    expression  = "DIFF(FILL(visible, 0) + FILL(hidden, 0))"
    label       = "Increase over the previous 3 hours"
    return_data = true
  }

  dynamic "metric_query" {
    for_each = {
      visible = { metric = "ApproximateNumberOfMessagesVisible", stat = "Maximum" }
      hidden  = { metric = "ApproximateNumberOfMessagesNotVisible", stat = "Minimum" }
    }

    content {
      id = metric_query.key

      metric {
        namespace   = "AWS/SQS"
        metric_name = metric_query.value.metric
        period      = 10800
        stat        = metric_query.value.stat
        dimensions = {
          QueueName = each.value.queue
        }
      }
    }
  }

  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 5

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${each.value.queue}-surge"
  }
}

# Messages expire 14 days after they first entered the source queue, and an
# expired DLQ looks the same as a handled one. This alerts when a DLQ has not
# been empty for a whole hour in 7 days, which leaves about a week, less the
# time the message waited in the source queue (watched by the old-messages
# alarms after a day). ApproximateAgeOfOldestMessage cannot be used: it leaves
# out messages received three or more times and restarts when a message moves
# to the DLQ. Seven days is also the longest range an alarm can evaluate.
resource "aws_cloudwatch_metric_alarm" "dlq_expiring" {
  for_each = {
    news            = aws_sqs_queue.news_dlq.name
    news_summarized = aws_sqs_queue.news_summarized_dlq.name
  }

  alarm_name        = "${each.value}-expiring"
  alarm_description = "[Review] Impact: ${each.value} has not been empty for 7 days, so its oldest message may expire within a week and be lost. Messages expire 14 days after they first entered the source queue. First action: read SentTimestamp of each message, then redrive it, or note its URL and delete it. Dashboard: ${local.pipeline_dashboard_url}"

  metric_query {
    id          = "held"
    expression  = "FILL(visible, 0) + FILL(hidden, 0)"
    label       = "Messages in the DLQ"
    return_data = true
  }

  dynamic "metric_query" {
    for_each = {
      visible = "ApproximateNumberOfMessagesVisible"
      hidden  = "ApproximateNumberOfMessagesNotVisible"
    }

    content {
      id = metric_query.key

      metric {
        namespace   = "AWS/SQS"
        metric_name = metric_query.value
        period      = 3600
        stat        = "Maximum"
        dimensions = {
          QueueName = each.value
        }
      }
    }
  }

  evaluation_periods  = 168
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${each.value}-expiring"
  }
}

resource "aws_cloudwatch_metric_alarm" "news_summarized_dlq_not_empty" {
  alarm_name        = "${aws_sqs_queue.news_summarized_dlq.name}-not-empty"
  alarm_description = "[Review] Impact: summaries in ${aws_sqs_queue.news_summarized_dlq.name} failed to be stored 3 times and may be missing from the service. More arriving while this is in ALARM send no new alert. First action: check the news store logs, the card in the database and the S3 archive before redriving; the card may already be stored. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = "AWS/SQS"
  metric_name = "ApproximateNumberOfMessagesVisible"
  dimensions = {
    QueueName = aws_sqs_queue.news_summarized_dlq.name
  }

  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${aws_sqs_queue.news_summarized_dlq.name}-not-empty"
  }
}

# A message that nobody receives never reaches the DLQ; it is deleted silently
# when the retention period ends. That is the fate of every result while the
# news store's event source mapping is off, so warn once a result has waited
# a day, long before it expires.
resource "aws_cloudwatch_metric_alarm" "news_summarized_old" {
  alarm_name        = "${aws_sqs_queue.news_summarized.name}-old-messages"
  alarm_description = "[Review] Impact: a summary has waited over 1 day in ${aws_sqs_queue.news_summarized.name} to be stored, and expires 14 days after it was sent. First action: check whether the dev server was stopped on purpose, then whether the news store event source mapping is Enabled and its logs show failures. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = "AWS/SQS"
  metric_name = "ApproximateAgeOfOldestMessage"
  dimensions = {
    QueueName = aws_sqs_queue.news_summarized.name
  }

  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 86400 # 1 day, in seconds

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${aws_sqs_queue.news_summarized.name}-old-messages"
  }
}

# The same for crawled articles. The poller runs outside AWS and sends no
# metrics, and it stops receiving while vLLM is unhealthy, so a stopped host,
# a dead vLLM or a revoked access key all leave articles waiting here without
# reaching the DLQ. The crawler sends every hour, so an article a day old means
# the poller has not been receiving for that long. A day rather than hours,
# because the poller runs on a local GPU host that is not always on.
resource "aws_cloudwatch_metric_alarm" "news_old" {
  alarm_name        = "${aws_sqs_queue.news.name}-old-messages"
  alarm_description = "[Urgent] Impact: an article has waited over 1 day in ${aws_sqs_queue.news.name}, so summarizing has stopped or fallen behind; articles expire 14 days after they were sent. First action: check that the poller and its model server run on the GPU host, then the state of the fallback mapping. Dashboard: ${local.pipeline_dashboard_url}"

  namespace   = "AWS/SQS"
  metric_name = "ApproximateAgeOfOldestMessage"
  dimensions = {
    QueueName = aws_sqs_queue.news.name
  }

  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 86400 # 1 day, in seconds

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.incident_io.arn]
  ok_actions    = [aws_sns_topic.incident_io.arn]

  tags = {
    Name = "${aws_sqs_queue.news.name}-old-messages"
  }
}
