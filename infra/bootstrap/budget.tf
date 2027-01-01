# Daily cost budget for everything carrying this project's `project` tag.
#
# The tag filter only matches once `project` is active as a cost allocation tag
# (cost_allocation_tags.tf) and the activation has propagated, which can take
# up to a couple of days. Until then the budget sees no spend.
#
# This notifies only. Budgets refreshes up to three times a day and billing
# lags behind usage, so an alert can arrive hours after the limit is crossed.
# Daily budgets do not support forecasted notifications, so both are ACTUAL.
resource "aws_budgets_budget" "daily" {
  name         = "${var.project}-daily-cost"
  budget_type  = "COST"
  limit_amount = tostring(var.daily_budget_limit_usd)
  limit_unit   = "USD"
  time_unit    = "DAILY"

  # User-defined tag keys take the `user:` prefix and the value follows `$`.
  cost_filter {
    name   = "TagKeyValue"
    values = [format("user:project$%s", var.project)]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 50
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = var.budget_alert_emails
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = var.budget_alert_emails
  }

  depends_on = [aws_ce_cost_allocation_tag.project_tags]
}
