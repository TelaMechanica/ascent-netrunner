"""Standalone host document(): single compound observation read + version rows.

FIX 1 rewired ``NetrunnerHost.document()`` from ~8 sequential SSH round trips to
one compound ``netrunner_observation`` read. FIX 2 restored the version rows from
``widget_versions``. These tests pin both with a fake SSH transport double; no
hardware is involved.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host"))

import netrunner  # noqa: E402
import netrunner_host  # noqa: E402
import netrunner_observation as obs  # noqa: E402
import widget_versions  # noqa: E402

TARGET = {"device_name": "Ascent_VRX_max_WF", "firmware": "19.2.14", "platform": "MAX"}


def _observation_wire(sections=None, *, digest=None):
    sections = sections or {}
    lines = []
    for name in obs.commands(digest):
        lines += ["%s BEGIN %s" % (obs.PREFIX, name), sections.get(name, ""),
                  "%s END %s 0" % (obs.PREFIX, name)]
    lines.append("%s COMPLETE" % obs.PREFIX)
    return "\n".join(lines) + "\n"


class RecordingTransport:
    def __init__(self, responder):
        self.responder = responder
        self.commands = []

    def run(self, command, timeout=30):
        self.commands.append(command)
        return {"stdout": self.responder(command), "rc": 0}


def _host(responder):
    transport = RecordingTransport(responder)
    return netrunner_host.NetrunnerHost(TARGET, transport=transport), transport


def _well_formed(command):
    return _observation_wire() if obs.PREFIX in command else ""


def test_document_reads_the_whole_observation_in_one_round_trip():
    host, transport = _host(_well_formed)
    doc = host.document()
    assert doc["reachable"] is True
    # The entire MAX network observation is a single SSH command: no per-field
    # round trips, and that one command is the compound observation read.
    assert len(transport.commands) == 1
    assert obs.PREFIX in transport.commands[0]


def test_document_populates_version_rows_from_widget_versions():
    host, _ = _host(_well_formed)
    doc = host.document()
    assert doc["control_version"] == widget_versions.NETRUNNER_VERSION
    assert doc["bundled_tools_version"] == widget_versions.NETRUNNER_TOOLS_VERSION


def test_version_rows_populate_even_with_no_transport_configured():
    # RECEIVER_UNREACHABLE path: honest failure, but the build's version rows
    # are a property of this install and must still render.
    doc = netrunner_host.NetrunnerHost(TARGET).document()
    assert doc["reachable"] is False
    assert doc["reason"]
    assert doc["control_version"] == widget_versions.NETRUNNER_VERSION
    assert doc["bundled_tools_version"] == widget_versions.NETRUNNER_TOOLS_VERSION


def test_a_malformed_compound_read_fails_closed_cleanly():
    host, transport = _host(
        lambda c: "garbage not an observation" if obs.PREFIX in c else "")
    doc = host.document()
    # The compound read errored; the document fails closed with a sanitized
    # reason rather than crashing or inventing field values.
    assert doc["reachable"] is False
    assert doc["reason"]
    assert "\n" not in doc["reason"]
    assert doc["expected_target"]["device_name"] == "Ascent_VRX_max_WF"
    # Still only the one compound attempt; it did not fall back to per-field reads.
    assert len(transport.commands) == 1


def test_an_empty_compound_read_fails_closed():
    host, _ = _host(lambda c: "" if obs.PREFIX in c else "")
    doc = host.document()
    assert doc["reachable"] is False
    assert doc["reason"]


def test_tools_remove_leaves_boot_hook_alone_if_client_is_running():
    host, transport = _host(lambda _: "")
    original_run = transport.run

    def run(command, timeout=30):
        result = original_run(command, timeout)
        if command == netrunner.tools_remove_preflight():
            result["rc"] = 1
        return result

    transport.run = run
    result = host.tools_remove()
    assert not result["ok"]
    assert result["failed_step"] == "CHECK_NETWORK_STOPPED"
    assert transport.commands == [netrunner.tools_remove_preflight()]


def test_tools_remove_requires_the_removal_receipt(monkeypatch):
    monkeypatch.setattr(netrunner_host, "shipped_digests", lambda: {})
    host, transport = _host(lambda _: "")
    result = host.tools_remove()
    assert not result["ok"]
    assert result["failed_step"] == "TOOLS_REMOVE"
    assert len(transport.commands) == 3
    host, _ = _host(lambda command: f"{netrunner.OK_NR} removed=yes"
                    if command == netrunner.tools_remove_command() else "")
    assert host.tools_remove()["ok"]
