"""A valid policy draft must not advertise an executable standard-VRX radio."""
import pathlib
import sys
import os
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))
import netrunner as nr
import netrunner_handoff as handoff
import local_settings as settings


def test_defaults_do_not_automatically_remove_usb():
    assert handoff.defaults()["enabled"] is False
    assert handoff.defaults()["usb_timeout_seconds"] == 60


@pytest.mark.parametrize("bad", [True, False, 0, -1, 4, 601, 1.5, "30", None])
def test_timeout_cannot_be_misinterpreted_or_wrap_when_converted(bad):
    with pytest.raises(handoff.HandoffConfigError):
        handoff.validate({"usb_timeout_seconds": bad})


@pytest.mark.parametrize("timeout", [5, 30, 600])
def test_timeout_serialization_matches_receiver_millisecond_contract(timeout):
    result = handoff.receiver_policy_config({"enabled": True,
                                             "usb_timeout_seconds": timeout,
                                             "wifi_mode": "CLIENT"})
    assert result["usb_timeout_ms"] == timeout * 1000
    assert result["mode"] == "CLIENT"
    assert result["handoff_timeout_ms"] == 60000
    assert result["restore_timeout_ms"] == 30000


@pytest.mark.parametrize("bad", [0, 1, "true", None])
def test_enabled_is_a_boolean_not_a_truthy_setting(bad):
    with pytest.raises(handoff.HandoffConfigError):
        handoff.validate({"enabled": bad})


@pytest.mark.parametrize("bad", ["OFF", "UNKNOWN", "ap", None, "AP; reboot"])
def test_mode_uses_existing_named_ap_client_values(bad):
    with pytest.raises(handoff.HandoffConfigError):
        handoff.validate({"wifi_mode": bad})


def test_credentials_and_arbitrary_commands_have_no_second_owner():
    for name in ["passphrase", "password", "ssid", "command", "gpio"]:
        with pytest.raises(handoff.HandoffConfigError):
            handoff.validate({name: "value"})


def test_exact_target_valid_draft_is_still_unavailable_for_deployment():
    result = handoff.document(device_name=handoff.DEVICE,
                              firmware=handoff.FIRMWARE,
                              hardware=handoff.HARDWARE,
                              config={"enabled": True})
    assert result["applicable_profile"] is True
    assert result["configuration_state"] == "DRAFT_ONLY"
    assert result["deployment_available"] is False
    assert result["executor_implemented"] is False
    assert result["hardware_qualification"] == "NOT_ESTABLISHED"
    assert nr.mode_commands_for(handoff.DEVICE, handoff.FIRMWARE) is None


def test_max_does_not_inherit_a_standard_vrx_usb_mux_policy():
    result = handoff.document(device_name="Ascent_VRX_max_HF",
                              firmware="Ascent_VRX_Max_19_2_14",
                              hardware=handoff.HARDWARE)
    assert result["applicable_profile"] is False
    assert result["blocked"] == "PROFILE_NOT_ESTABLISHED"


@pytest.fixture
def local_root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "config_root", lambda: tmp_path)
    return tmp_path


def test_saved_policy_draft_preserves_other_settings_and_does_not_apply(local_root):
    original = {"schema": settings.SCHEMA, "save_directory": "/chosen/path",
                "auto_connect": True, "unrelated": {"value": "keep"}}
    settings._write(original)
    result = settings.set_netrunner_usb_handoff({"enabled": True,
                                                "usb_timeout_seconds": 45,
                                                "wifi_mode": "CLIENT"})
    assert result["saved_on_pc"] is True
    assert result["saved_valid"] is True
    assert result["receiver_applied"] is False
    assert result["deployment_available"] is False
    assert result["storage"] == "HOST_LOCAL_DRAFT"
    assert settings.netrunner_usb_handoff()["usb_timeout_seconds"] == 45
    readback = settings.load()
    for name, value in original.items():
        assert readback[name] == value


def test_invalid_draft_does_not_write_settings(local_root):
    settings._write({"schema": settings.SCHEMA, "unrelated": 9})
    before = settings.settings_path().read_bytes()
    with pytest.raises(settings.LocalSettingsError) as error:
        settings.set_netrunner_usb_handoff({"usb_timeout_seconds": 0})
    assert error.value.code == "NETRUNNER_HANDOFF_INVALID"
    assert settings.settings_path().read_bytes() == before


def test_corrupt_saved_draft_is_reported_and_not_silently_rewritten(local_root):
    settings._write({"schema": settings.SCHEMA,
                     settings.NETRUNNER_HANDOFF_KEY: {"enabled": "yes"}})
    before = settings.settings_path().read_bytes()
    result = settings.netrunner_usb_handoff_document()
    assert result["saved_valid"] is False
    assert result["read_error"] == "INVALID_SAVED_DRAFT"
    assert result["config"]["enabled"] is False
    assert settings.settings_path().read_bytes() == before


@pytest.mark.parametrize("bad", [None, "enabled", True, []])
def test_malformed_saved_draft_is_not_mistaken_for_an_absent_draft(local_root, bad):
    settings._write({"schema": settings.SCHEMA, settings.NETRUNNER_HANDOFF_KEY: bad})
    result = settings.netrunner_usb_handoff_document()
    assert result["saved_on_pc"] is True
    assert result["saved_valid"] is False
    assert result["config"]["enabled"] is False


def test_missing_draft_is_disabled_and_read_does_not_create_settings(local_root):
    result = settings.netrunner_usb_handoff_document()
    assert result["config"] == handoff.defaults()
    assert result["saved_on_pc"] is False
    assert not settings.settings_path().exists()


def test_receiver_policy_deadlines_and_recovery_under_sanitizers(tmp_path):
    result = subprocess.run(["sh", str(ROOT / "vrx/netrunner_runtime/RUN_TESTS.sh")],
                            cwd=ROOT, env=dict(os.environ, OUT=str(tmp_path)),
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "checks passed; no hardware executor" in result.stdout
