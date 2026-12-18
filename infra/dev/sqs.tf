# Queue between the crawler and the poller. The message body format is
# defined in summary-pipeline/common/news-crawled-message.schema.json.
locals {
  news_queue_name = "${var.project}-${var.stage}-news-crawled"
}

# Holds three kinds of messages:
# - crawled articles from the news queue that the poller failed to process
#   maxReceiveCount times;
# - summary results from the news_summarized queue that its consumer failed to
#   store in the database maxReceiveCount times. The consumer will be a
#   Lambda, which is not built yet, so none arrive this way for now;
# - articles over the length limit, which the crawler sends here directly
#   because they most likely come from a crawler bug.
# Any of them means something needs a look, hence the alarm below. Messages
# moved by SQS carry the DeadLetterQueueSourceArn attribute; crawler ones do
# not.
resource "aws_sqs_queue" "news_dlq" {
  name                      = "${local.news_queue_name}-dlq"
  message_retention_seconds = 1209600 # 14 days, the maximum
  sqs_managed_sse_enabled   = true

  tags = {
    Name = "${local.news_queue_name}-dlq"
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

# Holds crawled articles moved out of the news queue by hand, so the poller
# on the news queue keeps up with new articles while a backlog (a burst of
# thousands in one crawl, or days of a stopped poller) waits here for a
# separate, temporary summarizer that reads this queue through
# NEWS_QUEUE_NAME. summary-pipeline/poller/move_to_backlog.py moves them.
# A moved message is a new message here, so its 14 days start again; the
# expiring alarm below warns before they run out.
resource "aws_sqs_queue" "news_backlog" {
  name                    = "${local.news_queue_name}-backlog"
  sqs_managed_sse_enabled = true

  message_retention_seconds  = 1209600 # 14 days, the maximum
  receive_wait_time_seconds  = 20
  visibility_timeout_seconds = 1800 # the news queue's value, for the same poller

  tags = {
    Name = "${local.news_queue_name}-backlog"
  }
}

# Set apart from the queue for the same ordering reason as the summarized
# queue's redrive policy below.
resource "aws_sqs_queue_redrive_policy" "news_backlog" {
  queue_url = aws_sqs_queue.news_backlog.id

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.news_dlq.arn
    maxReceiveCount     = 3
  })

  depends_on = [aws_sqs_queue_redrive_allow_policy.news_dlq]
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
    deadLetterTargetArn = aws_sqs_queue.news_dlq.arn
    maxReceiveCount     = 3
  })

  depends_on = [aws_sqs_queue_redrive_allow_policy.news_dlq]
}

# Only these queues may use the DLQ as their dead-letter queue. This does not
# limit SendMessage, so the crawler can still send to it directly.
resource "aws_sqs_queue_redrive_allow_policy" "news_dlq" {
  queue_url = aws_sqs_queue.news_dlq.id

  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.news.arn, aws_sqs_queue.news_backlog.arn, aws_sqs_queue.news_summarized.arn]
  })
}

resource "aws_sns_topic" "news_dlq_alarm" {
  name = "${local.news_queue_name}-dlq-alarm"

  tags = {
    Name = "${local.news_queue_name}-dlq-alarm"
  }
}

# Each address receives a confirmation email and gets no alarms until the
# link in it is clicked.
resource "aws_sns_topic_subscription" "news_dlq_alarm" {
  for_each = toset(var.alarm_emails)

  topic_arn = aws_sns_topic.news_dlq_alarm.arn
  protocol  = "email"
  endpoint  = each.value
}

# Fires as soon as a single message is in the DLQ.
resource "aws_cloudwatch_metric_alarm" "news_dlq_not_empty" {
  alarm_name        = "${local.news_queue_name}-dlq-not-empty"
  alarm_description = "Messages are waiting in ${aws_sqs_queue.news_dlq.name}: failed summaries (invalid message, too long for the model context, or vLLM error), results from ${aws_sqs_queue.news_summarized.name} that failed to be stored in the database, or over-length articles."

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

  alarm_actions = [aws_sns_topic.news_dlq_alarm.arn]
  ok_actions    = [aws_sns_topic.news_dlq_alarm.arn]

  tags = {
    Name = "${local.news_queue_name}-dlq-not-empty"
  }
}

# A message that nobody receives never reaches the DLQ; it is deleted silently
# when the retention period ends. That is the fate of every result while the
# news store's event source mapping is off, so warn once a result has waited
# a day, long before it expires. The alarm reuses the DLQ alarm topic so the same
# addresses get it.
resource "aws_cloudwatch_metric_alarm" "news_summarized_old" {
  alarm_name        = "${aws_sqs_queue.news_summarized.name}-old-messages"
  alarm_description = "The oldest message in ${aws_sqs_queue.news_summarized.name} is over 1 day old and expires at 14 days."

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

  alarm_actions = [aws_sns_topic.news_dlq_alarm.arn]
  ok_actions    = [aws_sns_topic.news_dlq_alarm.arn]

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
  alarm_description = "The oldest message in ${aws_sqs_queue.news.name} is over 1 day old and expires at 14 days: the poller or vLLM is not running."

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

  alarm_actions = [aws_sns_topic.news_dlq_alarm.arn]
  ok_actions    = [aws_sns_topic.news_dlq_alarm.arn]

  tags = {
    Name = "${aws_sqs_queue.news.name}-old-messages"
  }
}

# The backlog waits on purpose, so its age alone means nothing; what matters
# is that nothing in it expires unsummarized. Warn two days before the oldest
# message reaches the 14-day retention, leaving time to start a summarizer on
# it.
resource "aws_cloudwatch_metric_alarm" "news_backlog_expiring" {
  alarm_name        = "${aws_sqs_queue.news_backlog.name}-expiring"
  alarm_description = "The oldest message in ${aws_sqs_queue.news_backlog.name} is over 12 days old and expires at 14 days: start a summarizer on the backlog."

  namespace   = "AWS/SQS"
  metric_name = "ApproximateAgeOfOldestMessage"
  dimensions = {
    QueueName = aws_sqs_queue.news_backlog.name
  }

  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1036800 # 12 days, in seconds

  treat_missing_data = "notBreaching"

  alarm_actions = [aws_sns_topic.news_dlq_alarm.arn]
  ok_actions    = [aws_sns_topic.news_dlq_alarm.arn]

  tags = {
    Name = "${aws_sqs_queue.news_backlog.name}-expiring"
  }
}
