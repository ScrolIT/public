#!/usr/bin/env bash
# Publishes one alarm to the incident.io SNS topic (alerting.tf) by hand, in
# the format CloudWatch itself uses. CloudWatch notifies only on a state
# change, so an alarm that was already in ALARM before the switch to
# incident.io never reaches it. Without a state argument the alert opened here
# has the same AlarmName as the real ones, so CloudWatch's own OK resolves it
# later.
#
# With a made-up state the AlarmName starts with "[TEST] ". incident.io matches
# alerts by AlarmName, so a test never merges with, or resolves, the alert of a
# real alarm, and the alert rules can tell the two apart. Only a made-up OK for
# the same alarm resolves the test.
#
# It publishes to SNS only. The alarm's state does not change and no
# EventBridge event is sent, so the fallback toggle never reacts to it.
# Run with admin credentials after the topic is applied.
#
#   ./send-alarm-to-incident-io.sh <alarm-name>             # current state
#   ./send-alarm-to-incident-io.sh <alarm-name> ALARM|OK    # made-up state, for tests
#   ./send-alarm-to-incident-io.sh --dry-run <alarm-name>   # print, do not send
#
# --dry-run prints the AWS account ID. Mask it before sharing the output.
set -euo pipefail

region=ap-northeast-2
region_label="Asia Pacific (Seoul)"
usage="usage: $0 [--dry-run] <alarm-name> [ALARM|OK]"

dry_run=false
if [ "${1:-}" = --dry-run ]; then
  dry_run=true
  shift
fi

alarm_name="${1:-}"
forced_state="${2:-}"
if [ -z "$alarm_name" ] || [ "$#" -gt 2 ]; then
  echo "$usage" >&2
  exit 2
fi
case "$forced_state" in
  "" | ALARM | OK) ;;
  *)
    echo "$usage" >&2
    exit 2
    ;;
esac

cd "$(dirname "$0")"

message=$(
  aws cloudwatch describe-alarms --region "$region" --alarm-names "$alarm_name" --output json |
    jq -ce --arg forced "$forced_state" --arg region "$region_label" '
      # CloudWatch writes 2026-01-01T00:00:00.000+0000; the CLI prints
      # microseconds and +00:00.
      def cwtime: sub("(\\.(?<ms>[0-9]{3})[0-9]*)?(\\+00:00|Z)$"; ".\(.ms // "000")+0000");
      .MetricAlarms[0] // error("alarm not found")
      | (if $forced == "" then .StateValue else $forced end) as $state
      | {
          AlarmName: (if $forced == "" then .AlarmName else "[TEST] " + .AlarmName end),
          AlarmDescription,
          AWSAccountId: (.AlarmArn | split(":")[4]),
          AlarmConfigurationUpdatedTimestamp: (.AlarmConfigurationUpdatedTimestamp | cwtime),
          NewStateValue: $state,
          NewStateReason: (if $forced == "" then .StateReason
            else "TEST: sent by hand, not a real state change" end),
          StateChangeTime: (if $forced == ""
            then ((.StateTransitionedTimestamp // .StateUpdatedTimestamp) | cwtime)
            else (now | strftime("%Y-%m-%dT%H:%M:%S.000+0000")) end),
          Region: $region,
          AlarmArn,
          OldStateValue: (if $state == "ALARM" then "OK" else "ALARM" end),
          OKActions,
          AlarmActions,
          InsufficientDataActions,
          Trigger: {
            MetricName,
            Namespace,
            StatisticType: "Statistic",
            Statistic: (.Statistic | ascii_upcase),
            Unit: null,
            Dimensions: [.Dimensions[] | {value: .Value, name: .Name}],
            Period,
            EvaluationPeriods,
            DatapointsToAlarm: (.DatapointsToAlarm // .EvaluationPeriods),
            ComparisonOperator,
            Threshold,
            TreatMissingData,
            EvaluateLowSampleCountPercentile: ""
          }
        }'
)
state=$(jq -r .NewStateValue <<<"$message")
sent_name=$(jq -r .AlarmName <<<"$message")

if [ "$dry_run" = true ]; then
  jq . <<<"$message"
  exit 0
fi

if [ "$state" != ALARM ] && [ "$state" != OK ]; then
  echo "error: ${alarm_name} is in ${state}, which incident.io ignores." >&2
  exit 1
fi

topic_arn=$(terraform output -raw incident_io_sns_topic_arn)
aws sns publish --region "$region" --topic-arn "$topic_arn" \
  --subject "${state}: \"${sent_name}\" in ${region_label}" \
  --message "$message" --query MessageId --output text >/dev/null

echo "Sent ${state} for ${sent_name}." >&2
