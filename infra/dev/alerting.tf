# Delivery path of every news pipeline alarm (GitHub issue #81):
#   CloudWatch alarm -> this topic -> incident.io -> Slack and the on-call person
#
# Every aws_cloudwatch_metric_alarm in this directory must send both
# alarm_actions and ok_actions here. incident.io opens an alert on ALARM and
# resolves it on OK, matching the two by AlarmName, so an alarm without
# ok_actions leaves its alert open forever. A new alarm also needs a severity
# tag at the start of its description, which the incident.io alert rules route
# by, and an entry in report/2026-12-19-postmortem/current-alarm-list.md. The
# incident.io settings are recorded in incident-io-guide.md next to it.
#
# The fallback toggle does not depend on this path. EventBridge reads the
# fallback alarms' state changes directly (summarizer.tf), so a broken
# subscription does not stop it.
locals {
  # Appended to the alarm descriptions. Built from the names rather than the
  # dashboard resources, because the pipeline dashboard refers to the alarms
  # and a reference back would be a cycle.
  dashboard_url_prefix   = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards/dashboard/${var.project}-${var.stage}"
  pipeline_dashboard_url = "${local.dashboard_url_prefix}-pipeline"
  crawler_dashboard_url  = "${local.dashboard_url_prefix}-crawler"
}

# Left unencrypted on purpose: CloudWatch cannot publish to a topic encrypted
# with the AWS managed key (alias/aws/sns), and the alarm would only record
# the failure in its history. Encrypting it takes a customer managed key whose
# policy allows cloudwatch.amazonaws.com.
resource "aws_sns_topic" "incident_io" {
  name = "${var.project}-${var.stage}-incident-io-alarms"

  tags = {
    Name = "${var.project}-${var.stage}-incident-io-alarms"
  }
}

# incident.io confirms the subscription by itself, so the apply waits for the
# confirmation and fails if it never comes. Raw delivery must stay off:
# incident.io reads the alarm from the SNS envelope.
#
# The endpoint carries a token. Terraform hides it in plans, but it is stored
# in plain text in the state, and SNS shows it to anyone who may list the
# topic's subscriptions.
resource "aws_sns_topic_subscription" "incident_io" {
  topic_arn              = aws_sns_topic.incident_io.arn
  protocol               = "https"
  endpoint               = var.incident_io_sns_endpoint
  endpoint_auto_confirms = true
  raw_message_delivery   = false
}
