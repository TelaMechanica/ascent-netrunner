"""Host-local settings for the standalone Netrunner widget.

A focused, standalone subset of Ascent Control's settings store, carrying only
what this widget needs: the USB / Wi-Fi start-up DRAFT the operator edits on the
PC. Nothing here touches a device, and no value here ever reaches a vendor
payload. The draft is operator intent saved on the PC; the standard-VRX driver /
handoff executor remains unavailable, so an enabled draft never changes receiver
boot behaviour.

``config_root()`` is a fixed application-data root (``%LOCALAPPDATA%`` on Windows,
else a local ``localdata`` folder), never configurable -- a setting that records
where things live must itself live somewhere findable.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

SCHEMA = "ascent.netrunner_settings.v1"
SETTINGS_FILENAME = "settings.json"

_LOCK = threading.RLock()
_ROOT = Path(__file__).resolve().parent


class LocalSettingsError(ValueError):
    """A rejected settings change. ``code`` is stable and UI-facing."""

    def __init__(self, code: str, message: str, *, evidence: dict | None = None):
        super().__init__(message)
        self.code = code
        self.evidence = evidence or {}


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def config_root() -> Path:
    """Fixed application-data root. Not configurable, by design."""
    base = (os.environ.get("ASCENT_NETRUNNER_CONFIG")
            or os.environ.get("LOCALAPPDATA")
            or str(_ROOT / "localdata"))
    return Path(base) / "Ascent Netrunner"


def settings_path() -> Path:
    return config_root() / SETTINGS_FILENAME


def load() -> dict:
    """Read the settings document. A missing or unreadable file is not an error."""
    p = settings_path()
    with _LOCK:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema": SCHEMA}
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        # An unknown schema is treated as absent rather than guessed at.
        return {"schema": SCHEMA}
    return doc


def _write(doc: dict) -> None:
    p = settings_path()
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


# Saved operator intent only. The standard-VRX driver/handoff executor remains
# unavailable; a host-local enabled draft never changes receiver boot behaviour.
NETRUNNER_HANDOFF_KEY = "netrunner_usb_handoff_draft"


def netrunner_usb_handoff_document() -> dict:
    import netrunner_handoff as handoff
    doc = load()
    saved = NETRUNNER_HANDOFF_KEY in doc
    raw = doc.get(NETRUNNER_HANDOFF_KEY)
    try:
        if saved and not isinstance(raw, dict):
            raise handoff.HandoffConfigError("Saved USB handoff settings must be an object")
        config = handoff.validate(raw)
        valid = True
    except handoff.HandoffConfigError:
        config = handoff.defaults()
        valid = False
    return {"ok": True, "config": config,
            "saved_on_pc": saved, "saved_valid": valid,
            "read_error": None if valid else "INVALID_SAVED_DRAFT",
            "storage": "HOST_LOCAL_DRAFT", "receiver_applied": False,
            "deployment_available": False,
            "updated_at": doc.get(NETRUNNER_HANDOFF_KEY + "_updated_at")}


def netrunner_usb_handoff() -> dict:
    """The validated local draft; a damaged draft falls back to disabled."""
    return netrunner_usb_handoff_document()["config"]


def set_netrunner_usb_handoff(raw: object) -> dict:
    import netrunner_handoff as handoff
    if not isinstance(raw, dict):
        raise LocalSettingsError("NETRUNNER_HANDOFF_INVALID",
                                 "USB handoff settings must be an object")
    try:
        config = handoff.validate(raw)
    except handoff.HandoffConfigError as error:
        raise LocalSettingsError("NETRUNNER_HANDOFF_INVALID", str(error)) from None
    with _LOCK:
        doc = load()
        doc[NETRUNNER_HANDOFF_KEY] = config
        doc[NETRUNNER_HANDOFF_KEY + "_updated_at"] = _utc_now()
        doc["updated_at"] = _utc_now()
        _write(doc)
    return netrunner_usb_handoff_document()
