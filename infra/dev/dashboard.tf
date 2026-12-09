# Dashboard over the container log group (logs.tf): Logs Insights tables for
# Spring, Spring errors and Postgres, stacked top to bottom. It is shared from
# the console so people without access to this account can read the logs;
# sharing has no API, so it is not managed here.
#
# Stream names are "<container name>/<container id>" (the awslogs tag in
# docker-compose.dev.yml), and the container names come from container_name in
# docker-compose.yml. Renaming a container empties its widgets.
#
# Each line is parsed to drop the timestamp it starts with, which @timestamp
# already shows, and to move the level (and the Spring application name) into
# columns of their own; the rest of the line is the message. Lines in another
# format (the Spring banner, Postgres init notices) fall back to the raw
# @message. In Logs Insights regexes `.` also matches newlines, so `(?<msg>.*)`
# keeps the whole of a multiline event, such as a stack trace that the
# awslogs-datetime-format grouping put into one event.
locals {
  # 2026-10-28T13:59:58.130Z  INFO 1 --- [scrollhaejo-backend] [nio-8080-exec-1] o.s.w.s.DispatcherServlet : ...
  # -> level INFO, app scrollhaejo-backend, message "[nio-8080-exec-1] o.s.w.s.DispatcherServlet : ..."
  spring_log_parse = trimspace(<<-EOT
    /^\S+\s+(?<level>[A-Z]+)\s+\d+\s+---\s+\[(?<app>[^\]]*)\]\s+(?<msg>.*)/
  EOT
  )

  # 2026-10-28 13:59:37.364 UTC [1] LOG:  database system is ready to accept connections
  # -> level LOG, message "database system is ready to accept connections"
  postgres_log_parse = trimspace(<<-EOT
    /^\S+ \S+ \S+ \[\d+\] (?<level>[A-Z]+):\s+(?<msg>.*)/
  EOT
  )

  # Widgets from top to bottom. A widget's height is in grid rows; the full
  # Spring log gets twice the rows of the other two.
  app_log_dashboard_widgets = [
    {
      title     = "Spring (scrollhaejo-backend)"
      container = "scrollhaejo-backend"
      parse     = local.spring_log_parse
      filter    = ""
      columns   = "@timestamp, level, app, message"
      height    = 12
    },
    {
      title     = "Spring errors (scrollhaejo-backend)"
      container = "scrollhaejo-backend"
      parse     = local.spring_log_parse
      filter    = "| filter level = 'ERROR'"
      columns   = "@timestamp, level, app, message"
      height    = 6
    },
    {
      title     = "Postgres (scrollhaejo-db)"
      container = "scrollhaejo-db"
      parse     = local.postgres_log_parse
      filter    = ""
      columns   = "@timestamp, level, message"
      height    = 6
    },
  ]
}

resource "aws_cloudwatch_dashboard" "app_logs" {
  dashboard_name = "${var.project}-${var.stage}-app-logs"

  dashboard_body = jsonencode({
    widgets = [
      for i, widget in local.app_log_dashboard_widgets : {
        type = "log"
        x    = 0
        # Each widget starts where the ones above it end.
        y      = sum(concat([0], [for above in slice(local.app_log_dashboard_widgets, 0, i) : above.height]))
        width  = 24
        height = widget.height
        properties = {
          title  = widget.title
          region = var.region
          view   = "table"
          query = join("\n", compact([
            "SOURCE '${aws_cloudwatch_log_group.app.name}'",
            "| filter @logStream like '${widget.container}/'",
            "| parse @message ${widget.parse}",
            widget.filter,
            "| fields coalesce(msg, @message) as message",
            "| sort @timestamp desc",
            "| display ${widget.columns}",
            "| limit 1000",
          ]))
        }
      }
    ]
  })
}

# Sharing a dashboard makes the console create an IAM role that the viewers'
# browsers assume through Cognito. Its policy covers the dashboard and metrics
# but no CloudWatch Logs actions, so Logs Insights widgets fail until the role
# can query the log group. Only StartQuery and FilterLogEvents take a log
# group as a resource; the rest act on a query ID or record pointer.
data "aws_iam_policy_document" "app_log_dashboard_sharing" {
  statement {
    effect = "Allow"
    actions = [
      "logs:StartQuery",
      "logs:FilterLogEvents",
    ]
    resources = ["${aws_cloudwatch_log_group.app.arn}:*"]
  }

  statement {
    effect = "Allow"
    actions = [
      "logs:GetQueryResults",
      "logs:StopQuery",
      "logs:GetLogRecord",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "app_log_dashboard_sharing" {
  count = var.app_log_dashboard_sharing_role_name == null ? 0 : 1

  name   = "${var.project}-${var.stage}-app-log-dashboard-sharing"
  role   = var.app_log_dashboard_sharing_role_name
  policy = data.aws_iam_policy_document.app_log_dashboard_sharing.json
}
