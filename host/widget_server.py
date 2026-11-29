"""Serve the standalone Netrunner widget on local loopback.

Modeled on Tracker's ``widget_server``: a loopback ``ThreadingHTTPServer`` with
Host/Origin guards, a single-flight lock around every mutation, a strict CSP on
every response, and a printed local URL. It serves the widget assets, a read-only
``GET /status`` (the Netrunner document), and the ``/api/netrunner/*`` action
routes, dispatching each to :class:`netrunner_host.NetrunnerHost` -- the same
engine-driven handlers AC+ exposes, here owning one configured receiver over one
transport instead of the application's service-mode selection.

The receiver is reached over SSH (the managed Service Mode key). With no receiver
configured, the page still loads and reports the network as unread rather than
inventing a reading of zero.
"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_settings
import netrunner_host

ASSET_ROOT = Path(__file__).resolve().parents[1] / "widget"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/netrunner.css": ("netrunner.css", "text/css"),
    "/netrunner.js": ("netrunner.js", "text/javascript"),
}

# Read-only GET documents and the POST actions, each -> a NetrunnerHost method.
POST_ROUTES = {
    "ap/enable": "ap_enable",
    "ap/disable": "ap_disable",
    "radio/prepare": "radio_prepare",
    "client/connect": "client_connect",
    "client/disconnect": "client_disconnect",
    "scan": "scan",
    "persist": "persist_set",
    "persist/clear": "persist_clear",
    "startup/update": "startup_update",
    "tools/install": "tools_install",
    "tools/remove": "tools_remove",
    "ip-forward/enable": ("ip_forward", True),
    "ip-forward/disable": ("ip_forward", False),
    "usb-handoff": "set_usb_handoff",
}

# Routes that belong to separate (private) subsystems in AC+ and are not part of
# the public Netrunner engine. Answered with a typed, honest "unavailable" doc so
# the widget degrades cleanly rather than 404-ing.
UNAVAILABLE_ROUTES = {
    "rtsp-encoding/apply", "rtsp-encoding/default",
    "standard/install", "standard/restart", "standard/prepare", "standard/launch",
    "standard/automatic-install", "standard/automatic-disable",
}

MAX_BODY_BYTES = 64 * 1024


class SSHTransport:
    """Run a shell command on the receiver over SSH; return its stdout.

    The engine's command lists are self-terminating (they end in markers and
    ``; true``), so a non-zero SSH exit means the transport failed to reach the
    receiver, which is raised as ``OSError`` for the handlers to report.
    """

    def __init__(self, host, *, user="root", port=22, key=None, ssh="ssh",
                 connect_timeout=8):
        self.host = host
        self.user = user
        self.port = port
        self.key = key
        self.ssh = ssh
        self.connect_timeout = connect_timeout

    def run(self, command, timeout=30):
        argv = [self.ssh, "-T",
                "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ConnectTimeout=%d" % self.connect_timeout,
                "-p", str(self.port)]
        if self.key:
            argv += ["-i", self.key, "-o", "IdentitiesOnly=yes"]
        argv += ["%s@%s" % (self.user, self.host), command]
        try:
            proc = subprocess.run(argv, input=b"", stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise OSError("Receiver transport failed: %s" % exc) from exc
        # 255 is ssh's own connection failure; the payload commands never use it.
        if proc.returncode == 255:
            raise OSError("Receiver is not reachable over SSH")
        return {"stdout": proc.stdout.decode("utf-8", "replace"),
                "stderr": proc.stderr.decode("utf-8", "replace"),
                "rc": proc.returncode}


class NetrunnerHandler(BaseHTTPRequestHandler):
    server_version = "AscentNetrunner/0.1"

    def _authority(self):
        return "127.0.0.1:%d" % self.server.server_port

    def _guard_host(self):
        if self.headers.get("Host") != self._authority():
            self.send_error(400)
            return False
        return True

    def _guard_origin(self):
        authority = self._authority()
        if (self.headers.get("Host") != authority
                or self.headers.get("Origin") != "http://%s" % authority):
            self.send_error(403)
            return False
        return True

    def _send_json(self, payload, status=200):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self._common_headers()
        self.end_headers()
        self.wfile.write(data)

    def _common_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; frame-ancestors 'none'")

    def _read_body(self):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 <= size <= MAX_BODY_BYTES:
            raise ValueError("Invalid request size")
        if size == 0:
            return {}
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Expected application/json")
        self.connection.settimeout(10)
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object")
        return value

    # -- GET --------------------------------------------------------------- #
    def do_GET(self):
        if not self._guard_host():
            return
        if self.path == "/status":
            self._send_json(self.server.host.document())
            return
        if self.path == "/api/netrunner/usb-handoff":
            try:
                self._send_json(self.server.host.usb_handoff_document())
            except netrunner_host.HostError as exc:
                self._send_json({"ok": False, "error": exc.code, "message": str(exc)}, 400)
            return
        if self.path in ASSETS:
            name, content_type = ASSETS[self.path]
            data = (ASSET_ROOT / name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._common_headers()
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_error(404)

    # -- POST -------------------------------------------------------------- #
    def do_POST(self):
        if not self._guard_origin():
            return
        if not self.path.startswith("/api/netrunner/"):
            self.send_error(404)
            return
        verb = self.path[len("/api/netrunner/"):]
        if verb in UNAVAILABLE_ROUTES:
            self._send_json({"ok": False, "error": "UNAVAILABLE_IN_STANDALONE_WIDGET",
                             "message": "This control is part of the integrated application, "
                                        "not the standalone Netrunner widget.",
                             "effects": "NONE"}, 409)
            return
        route = POST_ROUTES.get(verb)
        if route is None:
            self._send_json({"ok": False, "error": "UNKNOWN_NETRUNNER_ROUTE"}, 404)
            return
        try:
            body = self._read_body()
        except (ValueError, OSError):
            self._send_json({"ok": False, "error": "INVALID_NETWORK_REQUEST"}, 400)
            return
        if not self.server.lock.acquire(blocking=False):
            self._send_json({"ok": False, "error": "DEVICE_BUSY",
                             "message": "Another device operation is in progress."}, 409)
            return
        try:
            host = self.server.host
            if verb == "usb-handoff":
                result = host.usb_handoff_document(body)
            elif isinstance(route, tuple):
                result = getattr(host, route[0])(route[1])
            elif verb in ("scan", "ap/disable", "client/disconnect", "radio/prepare",
                          "persist/clear", "tools/install", "tools/remove"):
                result = getattr(host, route)()
            else:
                result = getattr(host, route)(body)
        except netrunner_host.HostError as exc:
            self._send_json({"ok": False, "error": exc.code, "message": str(exc)}, 409)
            return
        except Exception:
            self._send_json({"ok": False, "error": "NETWORK_OPERATION_FAILED",
                             "message": "The operation failed. Check the local output."}, 500)
            return
        finally:
            self.server.lock.release()
        self._send_json(result)

    def log_message(self, _format, *_args):
        pass


def build_host(args):
    target = {
        "device_name": args.device_name,
        "firmware": args.firmware,
        "hardware": args.hardware,
        "serial_number": args.serial,
        "device_id": args.device_id,
        "platform": args.platform,
        "source_ip": args.pc_address,
        "host": args.receiver,
    }
    transport = None
    if args.receiver:
        transport = SSHTransport(args.receiver, user=args.ssh_user, port=args.ssh_port,
                                 key=args.ssh_key, ssh=args.ssh)
    return netrunner_host.NetrunnerHost(target, transport=transport)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--parent-pipe", action="store_true",
                        help="Stop serving when the parent closes stdin")
    parser.add_argument("--receiver", help="Receiver IP/host reached over SSH (Service Mode)")
    parser.add_argument("--ssh-user", default="root")
    parser.add_argument("--ssh-port", type=int, default=22)
    parser.add_argument("--ssh-key", help="Managed Ed25519 private key for Service Mode")
    parser.add_argument("--ssh", default="ssh")
    parser.add_argument("--pc-address", help="This PC's address on the receiver network")
    parser.add_argument("--device-name", default="Ascent_VRX_max_WF")
    parser.add_argument("--firmware", default=None)
    parser.add_argument("--hardware", default=None)
    parser.add_argument("--serial", default=None)
    parser.add_argument("--device-id", default=None)
    parser.add_argument("--platform", default="MAX", choices=("MAX", "PRO", "STANDARD"))
    args = parser.parse_args()

    host = build_host(args)
    with ThreadingHTTPServer(("127.0.0.1", args.port), NetrunnerHandler) as server:
        server.host = host
        server.lock = Lock()
        server.daemon_threads = True
        if args.parent_pipe:
            def watch_parent():
                while sys.stdin.buffer.read(1):
                    pass
                server.shutdown()

            Thread(target=watch_parent, daemon=True).start()
        print("http://127.0.0.1:%d/" % server.server_port, flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
