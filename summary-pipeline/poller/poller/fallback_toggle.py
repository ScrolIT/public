"""EventBridge-triggered Lambda to toggle the summarizer fallback mapping.

Uses two hysteresis CloudWatch alarms on scrolit-dev-news-crawled:
- Enable alarm enters ALARM  -> Enabled=True
- Disable alarm enters ALARM -> Enabled=False

Transitions to OK or INSUFFICIENT_DATA on either alarm are ignored.
Packaged as a standalone ZIP containing this single file at the archive root,
using only Python stdlib and the Lambda runtime's boto3.
"""

import logging
import os

import boto3

log = logging.getLogger(__name__)
if not log.handlers:
    logging.basicConfig(level=logging.INFO)

_ALREADY_ENABLED_STATES = {"Enabled", "Enabling"}
_ALREADY_DISABLED_STATES = {"Disabled", "Disabling"}

_lambda_client = None


def _get_lambda_client():
    global _lambda_client
    if _lambda_client is None:
        _lambda_client = boto3.client("lambda")
    return _lambda_client


def toggle_fallback_mapping(
    event,
    *,
    mapping_uuid,
    enable_alarm_name,
    disable_alarm_name,
    lambda_client=None,
):
    """Toggle the SQS event source mapping on enable/disable ALARM events."""
    uuid = (mapping_uuid or "").strip()
    if not uuid:
        raise ValueError("MAPPING_UUID is required")

    enable_name = (enable_alarm_name or "").strip()
    if not enable_name:
        raise ValueError("ENABLE_ALARM_NAME is required")

    disable_name = (disable_alarm_name or "").strip()
    if not disable_name:
        raise ValueError("DISABLE_ALARM_NAME is required")

    if enable_name == disable_name:
        raise ValueError("ENABLE_ALARM_NAME and DISABLE_ALARM_NAME must differ")

    detail = (event or {}).get("detail")
    if not isinstance(detail, dict):
        log.info("Ignoring event without detail dict")
        return {"action": "ignored", "reason": "missing_detail"}

    alarm_name = detail.get("alarmName")
    state_obj = detail.get("state")
    alarm_state = state_obj.get("value") if isinstance(state_obj, dict) else None
    if alarm_state != "ALARM":
        log.info(
            "Ignoring non-ALARM state %r for alarm %r",
            alarm_state,
            alarm_name,
        )
        return {
            "action": "ignored",
            "reason": "unsupported_state",
            "alarm_name": alarm_name,
            "alarm_state": alarm_state,
        }

    if alarm_name == enable_name:
        desired_enabled = True
    elif alarm_name == disable_name:
        desired_enabled = False
    else:
        log.warning(
            "Ignoring unknown alarm %r (expected %r or %r)",
            alarm_name,
            enable_name,
            disable_name,
        )
        return {
            "action": "ignored",
            "reason": "unknown_alarm_name",
            "alarm_name": alarm_name,
        }

    client = lambda_client if lambda_client is not None else _get_lambda_client()

    current = client.get_event_source_mapping(UUID=uuid)
    current_state = current.get("State", "")
    noop_states = _ALREADY_ENABLED_STATES if desired_enabled else _ALREADY_DISABLED_STATES
    if current_state in noop_states:
        log.info(
            "Mapping %s already %s for alarm %s",
            uuid,
            current_state,
            alarm_name,
        )
        return {
            "action": "noop",
            "mapping_uuid": uuid,
            "desired_enabled": desired_enabled,
            "current_state": current_state,
            "alarm_name": alarm_name,
            "alarm_state": alarm_state,
        }

    updated = client.update_event_source_mapping(UUID=uuid, Enabled=desired_enabled)
    new_state = updated.get("State")
    log.info(
        "Updated mapping %s: %s -> %s (Enabled=%s, alarm=%s)",
        uuid,
        current_state,
        new_state,
        desired_enabled,
        alarm_name,
    )
    return {
        "action": "updated",
        "mapping_uuid": uuid,
        "desired_enabled": desired_enabled,
        "previous_state": current_state,
        "new_state": new_state,
        "alarm_name": alarm_name,
        "alarm_state": alarm_state,
    }


def handler(event, context):
    """AWS Lambda entrypoint for EventBridge CloudWatch Alarm State Change."""
    mapping_uuid = os.environ.get("MAPPING_UUID", "").strip()
    enable_alarm_name = os.environ.get("ENABLE_ALARM_NAME", "").strip()
    disable_alarm_name = os.environ.get("DISABLE_ALARM_NAME", "").strip()
    return toggle_fallback_mapping(
        event or {},
        mapping_uuid=mapping_uuid,
        enable_alarm_name=enable_alarm_name,
        disable_alarm_name=disable_alarm_name,
    )
