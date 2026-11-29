"""Draft USB-to-Wi-Fi policy configuration for the standard VRX.

Validation only: no executor, receiver IO, boot hook, or mode registration. The
receiver policy candidate is vrx/netrunner_runtime/netrunner_handoff.c. Existing
Netrunner AP/client settings retain their present validation and credential owner.
"""
from __future__ import annotations

SCHEMA = "ascent.netrunner.usb_handoff.v1"
DEVICE = "Ascent_VRX"
FIRMWARE = "Ascent_G_Gnd_19_2_14"
HARDWARE = "FPV-Ascent-Gnd-485-V1.1-1.0"
FIELDS = frozenset(("schema", "enabled", "usb_timeout_seconds", "wifi_mode"))


class HandoffConfigError(ValueError):
    pass


def defaults() -> dict:
    return {"schema": SCHEMA, "enabled": False,
            "usb_timeout_seconds": 60, "wifi_mode": "AP"}


def validate(value: dict | None) -> dict:
    """Normalize a local draft; validity is never deployment eligibility."""
    if value is None:
        return defaults()
    if not isinstance(value, dict):
        raise HandoffConfigError("USB handoff settings must be an object")
    if set(value) - FIELDS:
        raise HandoffConfigError("Unknown USB handoff setting")
    result = dict(defaults(), **value)
    if result["schema"] != SCHEMA:
        raise HandoffConfigError("Unknown USB handoff settings version")
    if type(result["enabled"]) is not bool:
        raise HandoffConfigError("Enabled must be true or false")
    timeout = result["usb_timeout_seconds"]
    if type(timeout) is not int or not 5 <= timeout <= 600:
        raise HandoffConfigError("USB connection timeout must be 5..600 whole seconds")
    if result["wifi_mode"] not in ("AP", "CLIENT"):
        raise HandoffConfigError("Wi-Fi mode must be AP or CLIENT")
    return result


def receiver_policy_config(value: dict | None) -> dict:
    """Values for the unconnected C policy API, not device commands."""
    config = validate(value)
    return {"enabled": config["enabled"], "mode": config["wifi_mode"],
            "usb_timeout_ms": config["usb_timeout_seconds"] * 1000,
            "handoff_timeout_ms": 60000, "restore_timeout_ms": 30000,
            "max_sample_age_ms": 1500}


def document(*, device_name=None, firmware=None, hardware=None,
             config=None) -> dict:
    exact = (device_name, firmware, hardware) == (DEVICE, FIRMWARE, HARDWARE)
    return {
        "schema": SCHEMA,
        "applicable_profile": exact,
        "configuration_state": "DRAFT_ONLY",
        "config": validate(config),
        "deployment_available": False,
        "executor_implemented": False,
        "blocked": "DRIVER_AND_HANDOFF_NOT_QUALIFIED" if exact else "PROFILE_NOT_ESTABLISHED",
        "requires": ["matching RTL8188FU kernel ABI and driver assets",
                     "qualified USB host-connection observation",
                     "receiver-side independent restoration before USB handoff",
                     "verified AP/client userspace and addressing",
                     "pinned receiver reconnection over Wi-Fi"],
        "ap_client_settings_owner": "existing Netrunner AP/client configuration",
        "hardware_qualification": "NOT_ESTABLISHED",
    }
