"""Exercise the standalone loopback server's guards, CSP and single-flight lock.

Modeled on the AC+ Netrunner HTTP mutation-guard tests, retargeted at this
widget's own ``widget_server``: it must reject cross-origin POSTs and foreign
Host headers, serve a strict CSP, dispatch actions to the configured host, keep
one mutation in flight at a time, and degrade private-subsystem routes to a typed
"unavailable" document.
"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))

import netrunner_host  # noqa: E402
import netrunner_observation as _obs  # noqa: E402
import widget_server  # noqa: E402


def _observation_wire(digest=None):
    """A well-formed (empty-section) compound observation, as the receiver's
    shell would emit it for the single-round-trip document read."""
    lines = []
    for name in _obs.commands(digest):
        lines += ["%s BEGIN %s" % (_obs.PREFIX, name), "",
                  "%s END %s 0" % (_obs.PREFIX, name)]
    lines.append("%s COMPLETE" % _obs.PREFIX)
    return "\n".join(lines) + "\n"


class FakeTransport:
    def __init__(self, barrier=None):
        self.barrier = barrier

    def run(self, command, timeout=30):
        if self.barrier is not None:
            self.barrier()
        if _obs.PREFIX in command:
            return {"stdout": _observation_wire(), "rc": 0}
        return {"stdout": "", "rc": 0}


@pytest.fixture
def server():
    host = netrunner_host.NetrunnerHost(
        {"device_name": "Ascent_VRX_max_WF", "firmware": "19.2.14", "platform": "MAX"},
        transport=FakeTransport())
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), widget_server.NetrunnerHandler)
    httpd.host = host
    httpd.lock = threading.Lock()
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    thread.join(2)


def _authority(httpd):
    return "127.0.0.1:%d" % httpd.server_address[1]


def _request(httpd, path, *, method="GET", body=None, headers=None):
    url = "http://%s%s" % (_authority(httpd), path)
    data = None if body is None else json.dumps(body).encode()
    hdr = {"Host": _authority(httpd)}
    hdr.update(headers or {})
    if data is not None:
        hdr.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdr, method=method)

    def _decode(raw):
        try:
            return json.loads(raw)
        except ValueError:
            return raw

    try:
        with urllib.request.urlopen(req, timeout=4) as response:
            return response.status, dict(response.headers), _decode(response.read())
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), _decode(error.read())


def _post(httpd, route, body=None, *, origin=True):
    headers = {"Origin": "http://%s" % _authority(httpd)} if origin else {}
    return _request(httpd, "/api/netrunner/" + route, method="POST",
                    body=body or {}, headers=headers)


def test_status_returns_the_document_with_a_strict_csp(server):
    status, headers, body = _request(server, "/status")
    assert status == 200
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert body["reachable"] is True
    assert body["expected_target"]["device_name"] == "Ascent_VRX_max_WF"


def test_assets_are_served_with_csp(server):
    status, headers, _ = _request(server, "/netrunner.js")
    assert status == 200
    assert headers["Content-Type"].startswith("text/javascript")
    assert "script-src 'self'" in headers["Content-Security-Policy"]


def test_a_foreign_host_header_is_rejected(server):
    status, _, _ = _request(server, "/status", headers={"Host": "evil.example"})
    assert status == 400


def test_a_post_without_a_loopback_origin_is_rejected(server):
    status, _, _ = _post(server, "ap/disable", origin=False)
    assert status == 403


def test_a_known_action_dispatches_to_the_host(server):
    status, _, body = _post(server, "ap/disable")
    assert status == 200 and body["ok"] is True


def test_an_unknown_route_is_a_404(server):
    status, _, body = _post(server, "does/not/exist")
    assert status == 404 and body["error"] == "UNKNOWN_NETRUNNER_ROUTE"


def test_private_subsystem_routes_degrade_cleanly(server):
    status, _, body = _post(server, "rtsp-encoding/apply")
    assert status == 409
    assert body["error"] == "UNAVAILABLE_IN_STANDALONE_WIDGET"


def test_only_one_mutation_runs_at_a_time(server):
    release = threading.Event()
    entered = threading.Event()

    def gate():
        entered.set()
        release.wait(3)

    server.host.session.transport = FakeTransport(barrier=gate)
    results = {}

    def slow():
        results["slow"] = _post(server, "ap/disable")

    worker = threading.Thread(target=slow)
    worker.start()
    assert entered.wait(3), "the first mutation never reached the device"
    # A second mutation while the first holds the lock is refused as busy.
    status, _, body = _post(server, "ap/disable")
    assert status == 409 and body["error"] == "DEVICE_BUSY"
    release.set()
    worker.join(4)
    assert results["slow"][0] == 200


def test_usb_handoff_round_trips_a_host_local_draft(server, tmp_path, monkeypatch):
    import local_settings
    monkeypatch.setattr(local_settings, "config_root", lambda: tmp_path)
    status, _, body = _post(server, "usb-handoff",
                            {"enabled": True, "usb_timeout_seconds": 45, "wifi_mode": "AP"})
    assert status == 200 and body["ok"] is True
    assert body["config"]["usb_timeout_seconds"] == 45
    # The receiver was never written: this is a host-local draft only.
    assert body["receiver_applied"] is False
    time.sleep(0)
