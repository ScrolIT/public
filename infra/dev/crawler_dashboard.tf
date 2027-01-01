# These counts come from the crawler's EMF logs, not PutMetricData calls.
locals {
  # Metric graphs in a grid of three per row, ordered left to right, top to
  # bottom; the log tables go below the last row. FetchBlocked counts feed and
  # article page requests answered with 401, 403, 429 or 451. FeedErrors counts
  # feeds that could not be used at all in a run, whatever the cause (fetch
  # error, timeout, robots.txt, or no entries); a blocked feed counts in both.
  # The log lines "page blocked", "feed fetch failed" and "feed has no
  # entries" name the sites.
  crawler_metric_graphs = [
    { name = "ArticlesCollected", period = 3600, title = "Collected articles per hour" },
    { name = "ArticlesSent", period = 3600, title = "Articles sent per hour" },
    { name = "ArticlesSkippedSeen", period = 3600, title = "Duplicate articles skipped per hour" },
    { name = "ArticlesHeld", period = 3600, title = "New articles held per hour" },
    { name = "FetchBlocked", period = 3600, title = "Refused requests per hour (feeds and article pages, HTTP 401/403/429/451)" },
    { name = "FeedErrors", period = 3600, title = "Unreadable feeds per hour (fetch failed or no entries, any cause)" },
    { name = "ArticlesCollected", period = 86400, title = "Collected articles per day (UTC)" },
  ]
  crawler_log_tables_y = ceil(length(local.crawler_metric_graphs) / 3) * 6
}

resource "aws_cloudwatch_dashboard" "crawler" {
  dashboard_name = "${var.project}-${var.stage}-crawler"

  dashboard_body = jsonencode({
    start          = "-P7D"
    periodOverride = "inherit"
    widgets = concat([
      for index, metric in local.crawler_metric_graphs : {
        type   = "metric"
        x      = (index % 3) * 8
        y      = floor(index / 3) * 6
        width  = 8
        height = 6
        properties = {
          title   = metric.title
          region  = var.region
          view    = "timeSeries"
          stacked = false
          stat    = "Sum"
          period  = metric.period
          metrics = [
            ["ScrolIT/Crawler", metric.name, "FunctionName", aws_lambda_function.crawler.function_name]
          ]
          yAxis = { left = { min = 0 } }
        }
      }
      ], [
      # The one summary line each run logs in finish(), such as
      # "feeds=60 {'from_page': 11, 'sent_main': 12, ...}". The Lambda prefix
      # (level, time, request ID) is dropped since @timestamp shows the time.
      {
        type   = "log"
        x      = 0
        y      = local.crawler_log_tables_y
        width  = 24
        height = 8
        properties = {
          title  = "Run summaries"
          region = var.region
          view   = "table"
          query = join("\n", [
            "SOURCE '${aws_cloudwatch_log_group.crawler.name}'",
            "| filter @message like /feeds=\\d+ \\{/",
            "| parse @message /(?<summary>feeds=\\d+ \\{.*\\})/",
            "| sort @timestamp desc",
            "| display @timestamp, summary",
            "| limit 200",
          ])
        }
      },
      # What needs a look in one place: the run summaries and the articles
      # sent (both INFO, picked by their text) together with every WARNING
      # and ERROR line and Lambda timeouts. Other INFO lines, such as the
      # per-feed counts, and the EMF JSON are left out. Lines without the
      # "[LEVEL] time request-id" prefix, such as an unhandled exception,
      # show their raw @message with no level.
      {
        type   = "log"
        x      = 0
        y      = local.crawler_log_tables_y + 8
        width  = 24
        height = 12
        properties = {
          title  = "Run log: summaries, sent articles, warnings and errors"
          region = var.region
          view   = "table"
          query = join("\n", [
            "SOURCE '${aws_cloudwatch_log_group.crawler.name}'",
            "| filter @message like /feeds=\\d+ \\{/",
            "  or @message like /sent to (main|dlq): /",
            "  or @message like /^\\[(WARNING|ERROR)\\]/",
            # Lambda itself writes the timeout line, as "<time> <request id>
            # Task timed out after 600.00 seconds" with no [LEVEL] prefix, so
            # the filter above misses it. A timed-out run is stopped before
            # finish(), leaving no summary line or metrics; this line is its
            # only trace here.
            "  or @message like /Task timed out/",
            # A crash leaves no summary line either, only "Status: error" on the
            # REPORT line. Newer timeouts are logged there as "Status: timeout".
            "  or @message like /Status: (timeout|error)/",
            "| parse @message /^\\[(?<level>[A-Z]+)\\]\\s+\\d{4}-\\d\\d-\\d\\dT\\S+\\s+\\S+\\s+(?<msg>.*)/",
            "| fields coalesce(msg, @message) as message",
            "| sort @timestamp desc",
            "| display @timestamp, level, message",
            "| limit 500",
          ])
        }
      },
    ])
  })
}
