"""Unit tests for the dual-alarm hysteresis summarizer fallback toggle Lambda."""

import importlib.util
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError

from poller import fallback_toggle

MAPPING_UUID = "11111111-2222-3333-4444-555555555555"
ENABLE_ALARM_NAME = "scrolit-dev-summarizer-fallback-on"
DISABLE_ALARM_NAME = "scrolit-dev-summarizer-fallback-off"


class FakeLambdaClient:
    def __init__(self, initial_state="Disabled", update_error=None):
        self.state = initial_state
        self.update_error = update_error
        self.get_calls = []
        self.update_calls = []

    def get_event_source_mapping(self, *, UUID):
        self.get_calls.append(UUID)
        return {"UUID": UUID, "State": self.state}

    def update_event_source_mapping(self, *, UUID, Enabled):
        self.update_calls.append({"UUID": UUID, "Enabled": Enabled})
        if self.update_error is not None:
            raise self.update_error
        self.state = "Enabling" if Enabled else "Disabling"
        return {"UUID": UUID, "State": self.state}


def _alarm_event(alarm_name=ENABLE_ALARM_NAME, state_value="ALARM"):
    return {
        "source": "aws.cloudwatch",
        "detail-type": "CloudWatch Alarm State Change",
        "detail": {
            "alarmName": alarm_name,
            "state": {"value": state_value},
        },
    }


@pytest.fixture(autouse=True)
def _reset_lambda_client(monkeypatch):
    monkeypatch.setattr(fallback_toggle, "_lambda_client", None)


def test_enable_alarm_enables_disabled_mapping():
    client = FakeLambdaClient(initial_state="Disabled")

    res = fallback_toggle.toggle_fallback_mapping(
        _alarm_event(ENABLE_ALARM_NAME, "ALARM"),
        mapping_uuid=MAPPING_UUID,
        enable_alarm_name=ENABLE_ALARM_NAME,
        disable_alarm_name=DISABLE_ALARM_NAME,
        lambda_client=client,
    )

    assert res == {
        "action": "updated",
        "mapping_uuid": MAPPING_UUID,
        "desired_enabled": True,
        "previous_state": "Disabled",
        "new_state": "Enabling",
        "alarm_name": ENABLE_ALARM_NAME,
        "alarm_state": "ALARM",
    }
    assert client.get_calls == [MAPPING_UUID]
    assert client.update_calls == [{"UUID": MAPPING_UUID, "Enabled": True}]


def test_disable_alarm_disables_enabled_mapping():
    client = FakeLambdaClient(initial_state="Enabled")

    res = fallback_toggle.toggle_fallback_mapping(
        _alarm_event(DISABLE_ALARM_NAME, "ALARM"),
        mapping_uuid=MAPPING_UUID,
        enable_alarm_name=ENABLE_ALARM_NAME,
        disable_alarm_name=DISABLE_ALARM_NAME,
        lambda_client=client,
    )

    assert res == {
        "action": "updated",
        "mapping_uuid": MAPPING_UUID,
        "desired_enabled": False,
        "previous_state": "Enabled",
        "new_state": "Disabling",
        "alarm_name": DISABLE_ALARM_NAME,
        "alarm_state": "ALARM",
    }
    assert client.get_calls == [MAPPING_UUID]
    assert client.update_calls == [{"UUID": MAPPING_UUID, "Enabled": False}]


@pytest.mark.parametrize("current_state", ["Enabled", "Enabling"])
def test_enable_alarm_is_noop_when_already_enabled_or_enabling(current_state):
    client = FakeLambdaClient(initial_state=current_state)

    res = fallback_toggle.toggle_fallback_mapping(
        _alarm_event(ENABLE_ALARM_NAME, "ALARM"),
        mapping_uuid=MAPPING_UUID,
        enable_alarm_name=ENABLE_ALARM_NAME,
        disable_alarm_name=DISABLE_ALARM_NAME,
        lambda_client=client,
    )

    assert res == {
        "action": "noop",
        "mapping_uuid": MAPPING_UUID,
        "desired_enabled": True,
        "current_state": current_state,
        "alarm_name": ENABLE_ALARM_NAME,
        "alarm_state": "ALARM",
    }
    assert client.get_calls == [MAPPING_UUID]
    assert client.update_calls == []


@pytest.mark.parametrize("current_state", ["Disabled", "Disabling"])
def test_disable_alarm_is_noop_when_already_disabled_or_disabling(current_state):
    client = FakeLambdaClient(initial_state=current_state)

    res = fallback_toggle.toggle_fallback_mapping(
        _alarm_event(DISABLE_ALARM_NAME, "ALARM"),
        mapping_uuid=MAPPING_UUID,
        enable_alarm_name=ENABLE_ALARM_NAME,
        disable_alarm_name=DISABLE_ALARM_NAME,
        lambda_client=client,
    )

    assert res == {
        "action": "noop",
        "mapping_uuid": MAPPING_UUID,
        "desired_enabled": False,
        "current_state": current_state,
        "alarm_name": DISABLE_ALARM_NAME,
        "alarm_state": "ALARM",
    }
    assert client.get_calls == [MAPPING_UUID]
    assert client.update_calls == []


@pytest.mark.parametrize(
    ("alarm_name", "current_state", "expected_enabled"),
    [
        (ENABLE_ALARM_NAME, "Disabling", True),
        (DISABLE_ALARM_NAME, "Enabling", False),
    ],
)
def test_opposite_transition_attempts_update_and_propagates_resource_in_use(
    alarm_name,
    current_state,
    expected_enabled,
):
    err = ClientError(
        {"Error": {"Code": "ResourceInUseException", "Message": "Mapping is transitioning"}},
        "UpdateEventSourceMapping",
    )
    client = FakeLambdaClient(initial_state=current_state, update_error=err)

    with pytest.raises(ClientError) as exc_info:
        fallback_toggle.toggle_fallback_mapping(
            _alarm_event(alarm_name, "ALARM"),
            mapping_uuid=MAPPING_UUID,
            enable_alarm_name=ENABLE_ALARM_NAME,
            disable_alarm_name=DISABLE_ALARM_NAME,
            lambda_client=client,
        )

    assert exc_info.value.response["Error"]["Code"] == "ResourceInUseException"
    assert client.update_calls == [{"UUID": MAPPING_UUID, "Enabled": expected_enabled}]


@pytest.mark.parametrize(
    ("event", "expected_reason"),
    [
        (_alarm_event(ENABLE_ALARM_NAME, "OK"), "unsupported_state"),
        (_alarm_event(DISABLE_ALARM_NAME, "OK"), "unsupported_state"),
        (_alarm_event(ENABLE_ALARM_NAME, "INSUFFICIENT_DATA"), "unsupported_state"),
        (_alarm_event(ENABLE_ALARM_NAME, "UNKNOWN"), "unsupported_state"),
        ({"detail": {"alarmName": ENABLE_ALARM_NAME}}, "unsupported_state"),
        ({}, "missing_detail"),
        ({"detail": "not-a-dict"}, "missing_detail"),
    ],
)
def test_ignores_non_alarm_events_including_ok_without_aws_calls(event, expected_reason):
    client = FakeLambdaClient(initial_state="Disabled")

    res = fallback_toggle.toggle_fallback_mapping(
        event,
        mapping_uuid=MAPPING_UUID,
        enable_alarm_name=ENABLE_ALARM_NAME,
        disable_alarm_name=DISABLE_ALARM_NAME,
        lambda_client=client,
    )

    assert res["action"] == "ignored"
    assert res["reason"] == expected_reason
    assert client.get_calls == []
    assert client.update_calls == []


def test_unknown_alarm_name_is_ignored_without_aws_calls():
    client = FakeLambdaClient(initial_state="Disabled")

    res = fallback_toggle.toggle_fallback_mapping(
        _alarm_event("some-other-alarm", "ALARM"),
        mapping_uuid=MAPPING_UUID,
        enable_alarm_name=ENABLE_ALARM_NAME,
        disable_alarm_name=DISABLE_ALARM_NAME,
        lambda_client=client,
    )

    assert res == {
        "action": "ignored",
        "reason": "unknown_alarm_name",
        "alarm_name": "some-other-alarm",
    }
    assert client.get_calls == []
    assert client.update_calls == []


@pytest.mark.parametrize(
    ("mapping_uuid", "enable_name", "disable_name", "msg"),
    [
        ("", ENABLE_ALARM_NAME, DISABLE_ALARM_NAME, "MAPPING_UUID is required"),
        ("   ", ENABLE_ALARM_NAME, DISABLE_ALARM_NAME, "MAPPING_UUID is required"),
        (None, ENABLE_ALARM_NAME, DISABLE_ALARM_NAME, "MAPPING_UUID is required"),
        (MAPPING_UUID, "", DISABLE_ALARM_NAME, "ENABLE_ALARM_NAME is required"),
        (MAPPING_UUID, "  ", DISABLE_ALARM_NAME, "ENABLE_ALARM_NAME is required"),
        (MAPPING_UUID, ENABLE_ALARM_NAME, "", "DISABLE_ALARM_NAME is required"),
        (MAPPING_UUID, ENABLE_ALARM_NAME, None, "DISABLE_ALARM_NAME is required"),
        (MAPPING_UUID, "same-alarm", "same-alarm", "must differ"),
    ],
)
def test_invalid_config_raises_value_error(mapping_uuid, enable_name, disable_name, msg):
    with pytest.raises(ValueError, match=msg):
        fallback_toggle.toggle_fallback_mapping(
            _alarm_event(ENABLE_ALARM_NAME, "ALARM"),
            mapping_uuid=mapping_uuid,
            enable_alarm_name=enable_name,
            disable_alarm_name=disable_name,
        )


def test_handler_reads_env_vars_and_caches_boto3_client(monkeypatch):
    client = FakeLambdaClient(initial_state="Disabled")
    created = []

    def fake_boto3_client(service_name):
        created.append(service_name)
        return client

    monkeypatch.setattr(boto3, "client", fake_boto3_client)
    monkeypatch.setenv("MAPPING_UUID", MAPPING_UUID)
    monkeypatch.setenv("ENABLE_ALARM_NAME", ENABLE_ALARM_NAME)
    monkeypatch.setenv("DISABLE_ALARM_NAME", DISABLE_ALARM_NAME)

    on_res = fallback_toggle.handler(_alarm_event(ENABLE_ALARM_NAME, "ALARM"), None)
    off_res = fallback_toggle.handler(_alarm_event(DISABLE_ALARM_NAME, "ALARM"), None)
    repeat_off = fallback_toggle.handler(_alarm_event(DISABLE_ALARM_NAME, "ALARM"), None)

    assert created == ["lambda"]
    assert on_res["action"] == "updated"
    assert on_res["desired_enabled"] is True
    assert on_res["new_state"] == "Enabling"
    assert off_res["action"] == "updated"
    assert off_res["desired_enabled"] is False
    assert off_res["new_state"] == "Disabling"
    assert repeat_off["action"] == "noop"
    assert repeat_off["current_state"] == "Disabling"


def test_standalone_zip_root_module_load():
    module_path = Path(fallback_toggle.__file__).resolve()
    spec = importlib.util.spec_from_file_location("fallback_toggle", module_path)
    standalone = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(standalone)

    client = FakeLambdaClient(initial_state="Disabled")
    res = standalone.toggle_fallback_mapping(
        _alarm_event(ENABLE_ALARM_NAME, "ALARM"),
        mapping_uuid=MAPPING_UUID,
        enable_alarm_name=ENABLE_ALARM_NAME,
        disable_alarm_name=DISABLE_ALARM_NAME,
        lambda_client=client,
    )
    assert res["action"] == "updated"
    assert res["desired_enabled"] is True
