"""Standalone host for the Netrunner widget.

This is the AC+ ``dev_harness`` Netrunner handlers, lifted into a self-contained
host so the widget runs on its own (exactly as Tracker's ``widget_server`` runs
without the full application). It owns a single receiver -- identified once, over
one transport -- instead of AC+'s service-mode selection, widget-manager release
payloads and shared device lock. Everything that decides WHAT to send and HOW to
read it back is the vendored engine (``netrunner`` and friends); this module only
supplies the transport, runs the engine's command lists, and shapes the same
JSON documents the widget already consumes.

What is intentionally NOT reproduced here, because it belongs to the integrated
application and not to a standalone widget:

* service-mode receiver selection / access epochs (one receiver is configured);
* widget-manager receiver release payloads (the receiver Wi-Fi bundle is
  hash-pinned and installed from ``receiver/``; tools/install and startup/update
  are gated on that bundle being present, and say so when it is not);
* the private RTSP encoder and standard-VRX controllers (separate subsystems,
  not part of the public Netrunner engine) -- their routes answer with a typed
  "unavailable in the standalone widget" document.

No credential is stored by this module, and no value here reaches a vendor
payload. The USB/Wi-Fi start-up DRAFT is saved host-side by ``local_settings``.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
from pathlib import Path

import netrunner
import netrunner_channels
import netrunner_observation
import netrunner_persist
import widget_versions
import local_settings

# The receiver Wi-Fi bundle (hash-pinned, produced by receiver/build-max.sh).
# Not committed; present only once an operator has installed it beside the host.
TOOLS_BUNDLE_DIR = Path(__file__).resolve().parent / "device_tools" / "aarch64"
BUNDLE_MANIFEST = TOOLS_BUNDLE_DIR / "SHA256SUMS"

_RESTORE_TARGET_FIELDS = ("device_id", "device_name", "firmware", "serial_number")


class HostError(Exception):
    """A transport or operation failure, reported to the caller as JSON."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _sanitize(message: str) -> str:
    # Keep operator-facing text free of transport noise (paths, tracebacks).
    text = " ".join(str(message).split())
    return text[:300]


def shipped_digests() -> dict:
    """filename -> sha256 from the bundle manifest, or {} when not installed."""
    out = {}
    try:
        with BUNDLE_MANIFEST.open("r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) == 2:
                    out[parts[1].lstrip("*")] = parts[0]
    except OSError:
        return {}
    return out


class Session:
    """A thin owner of one transport, matching the engine's expectation."""

    def __init__(self, transport):
        self.transport = transport


class NetrunnerHost:
    def __init__(self, target: dict, transport=None):
        self.target = dict(target or {})
        self.session = Session(transport) if transport is not None else None

    # -- helpers ----------------------------------------------------------- #
    @property
    def is_max(self) -> bool:
        return str(self.target.get("platform", "MAX")).upper() == "MAX"

    def _radio_args(self) -> dict:
        """Pro-only radio profile args; empty for every other receiver."""
        name = str(self.target.get("device_name") or "").lower()
        if name == netrunner.__dict__.get("_PRO_DEVICE", "ascent_vrx_pro"):
            pass
        if name == "ascent_vrx_pro":
            import netrunner_pro
            if (self.target.get("hardware") != netrunner_pro.HARDWARE
                    or not netrunner_pro.matches(self.target.get("device_name"),
                                                 self.target.get("firmware"))):
                raise HostError("PRO_RADIO_PROFILE_UNSUPPORTED",
                                "This Pro board revision/firmware is not a proven radio profile.")
            return {"device_name": self.target.get("device_name"),
                    "firmware": self.target.get("firmware")}
        return {}

    def _expected_tools(self):
        digests = shipped_digests()
        return (digests, None) if digests else ({}, None)

    def _startup_args(self, tools=None):
        if tools is None:
            tools, _ = self._expected_tools()
        return {**self._radio_args(),
                "channel_digest": tools.get(netrunner_channels.NAME)}

    def _require_session(self):
        if self.session is None:
            raise HostError("RECEIVER_UNREACHABLE",
                            "No transport to the receiver is configured.")
        return self.session

    # -- read -------------------------------------------------------------- #
    def document(self, _body: dict | None = None) -> dict:
        """What this receiver's network looks like, read from the receiver."""
        name = self.target.get("device_name")
        fw = self.target.get("firmware")
        doc = netrunner.document(device_name=name, firmware=fw)
        doc["expected_target"] = {k: self.target.get(k) for k in _RESTORE_TARGET_FIELDS}
        # Version rows are a property of this build, not of the receiver: set them
        # before any early return so the UI reports them even when unreachable.
        doc["control_version"] = widget_versions.NETRUNNER_VERSION
        doc["bundled_tools_version"] = widget_versions.NETRUNNER_TOOLS_VERSION
        doc["device_name"] = name
        try:
            doc["usb_handoff"] = self.usb_handoff_document()
        except HostError:
            doc["usb_handoff"] = {"ok": False}
        if self.session is None:
            doc.update(reachable=False,
                       reason="No transport to the receiver is configured.")
            return doc
        if str(name or "").lower() == "ascent_vrx_pro":
            try:
                self._radio_args()
            except HostError as exc:
                doc.update(reachable=False, mode_change_available=False,
                           reason=str(exc),
                           blocker={"code": exc.code, "reason": str(exc)})
                return doc
        doc["ap_warnings"] = netrunner.ap_warnings()
        session = self.session
        try:
            observation = None
            expected_tools, release_version = self._expected_tools()
            if release_version:
                doc["bundled_tools_version"] = release_version
            doc["reachable"] = True
            doc["reason"] = None
            if self.is_max:
                # One compound SSH read for the whole MAX network observation
                # instead of a round trip per field, mirroring the full build's
                # netrunner_document. A single configured receiver means the
                # baseline's receiver-swap/access-epoch guard is not needed; a
                # malformed/failed read still fails closed via the except below.
                digest = expected_tools.get(netrunner_channels.NAME)
                radio_args = self._radio_args()
                command = netrunner_observation.command(digest, **radio_args)
                raw = session.transport.run(command, timeout=35)
                observation = netrunner_observation.parse(
                    raw.get("stdout", ""), digest, **radio_args)

            def read(command, timeout):
                return (observation[command] if observation is not None
                        else session.transport.run(command, timeout=timeout))

            nics = read(netrunner.nic_read_command(), 40)
            doc["observed"] = netrunner.observe(interfaces_text=nics.get("stdout", ""))
            st = read(netrunner.ap_status_command(**self._radio_args()), 40)
            doc["wifi"] = netrunner.parse_ap_status(st.get("stdout", ""))
            if self.is_max:
                doc["ap_channels"] = netrunner_channels.parse(
                    read(netrunner_channels.command(expected_tools.get(netrunner_channels.NAME)),
                         12).get("stdout", ""))
            doc["observed"]["mode"] = doc["wifi"]["mode"]
            doc["observed"]["mode_detail"] = netrunner.MODE_PURPOSE.get(
                doc["wifi"]["mode"], doc["observed"].get("mode_detail"))
            try:
                fwd = read(netrunner.ip_forward_read_command(), 20)
                doc["ip_forward"] = netrunner.parse_ip_forward(fwd.get("stdout", ""))
            except OSError:
                doc["ip_forward"] = None
            doc["cot_paths"] = netrunner.cot_path_options(
                wifi_mode=(doc.get("wifi") or {}).get("mode"),
                ip_forward=doc.get("ip_forward"),
                pc_address=(self.target.get("source_ip") or None))
            hw = read(netrunner.wifi_hardware_probe_command(), 40)
            doc["hardware"] = netrunner.parse_wifi_hardware(hw.get("stdout", ""), device_name=name)
            if doc["hardware"]["wifi"] == netrunner.WIFI_ABSENT:
                doc["mode_change_available"] = False
                doc["blocker"] = {"code": "NO_WIFI_HARDWARE",
                                  "reason": netrunner.NO_RADIO_MESSAGE}
                doc["client_mode"] = netrunner.client_mode_status(wifi_present=False)
                return doc
            tools = read(netrunner.tools_probe_command(), 40)
            doc["tools"] = netrunner.parse_tools_probe(tools.get("stdout", ""), expected=expected_tools)
            doc["client_mode"] = netrunner.client_mode_status(
                wifi_present=True, tools_installed=bool(doc["tools"].get("installed")))
            if doc["wifi"]["mode"] != netrunner.MODE_AP:
                cl = read(netrunner.client_status_command(), 40)
                client = netrunner.parse_client_status(cl.get("stdout", ""))
                if client["supplicant_running"]:
                    doc["wifi"] = client
                    doc["observed"]["mode"] = client["mode"]
            pr = read(netrunner_persist.probe_command(), 40)
            doc["persistence"] = netrunner_persist.parse_probe(
                pr.get("stdout", ""), **self._startup_args(tools=expected_tools))
        except (netrunner.NetrunnerError, OSError, ValueError) as exc:
            doc["reachable"] = False
            doc["reason"] = _sanitize(str(exc))
        return doc

    # -- step runner (dev_harness._netrunner_apply) ------------------------ #
    def apply_steps(self, steps, label) -> dict:
        session = self._require_session()
        done = []
        for st in steps:
            if st.get("stdin") is not None:
                blob = base64.b64encode(st["stdin"].encode("utf-8")).decode("ascii")
                cmd = "echo %s | base64 -d > %s" % (blob, st["target"])
            else:
                cmd = st["command"]
            try:
                r = session.transport.run(cmd, timeout=90)
            except OSError as e:
                done.append({"step": st["step"], "describe": st["describe"],
                             "ok": False, "detail": _sanitize(str(e))})
                return {"ok": False, "error": "%s_FAILED" % label,
                        "failed_step": st["step"], "steps": done}
            output = (r.get("stdout") or "").strip()
            verified = r.get("rc") == 0 and (
                "expected_output" not in st or output == st["expected_output"])
            done.append({"step": st["step"], "describe": st["describe"],
                         "ok": verified, "detail": output[:200]})
            if not verified:
                return {"ok": False, "error": "%s_FAILED" % label,
                        "failed_step": st["step"], "steps": done}
        return {"ok": True, "steps": done}

    # -- actions ----------------------------------------------------------- #
    def radio_prepare(self, _body=None) -> dict:
        plan = netrunner.plan_mode_change(
            requested=netrunner.MODE_AP, observed={"mode": netrunner.MODE_OFF},
            device_name=self.target.get("device_name"), firmware=self.target.get("firmware"))
        if not plan["allowed"] and plan["blocked"] != netrunner.BLOCKED_ALREADY:
            return {"ok": False, "error": plan["blocked"], "message": plan["message"]}
        session = self._require_session()
        want = self._expected_tools()[0].get(netrunner_channels.NAME)
        got = session.transport.run(
            "sha256sum %s 2>/dev/null; true" % netrunner_channels.PATH, timeout=10
        ).get("stdout", "").split()
        if not want or not got or got[0] != want:
            return {"ok": False, "error": "CHANNEL_HELPER_MISSING",
                    "message": "Install the receiver Wi-Fi software first."}
        out = self.apply_steps(netrunner.radio_prepare_steps(**self._radio_args()), "RADIO_PREPARE")
        if out.get("ok"):
            out["ap_channels"] = netrunner_channels.parse(
                session.transport.run(netrunner_channels.command(want), timeout=12).get("stdout", ""))
        return out

    def ap_enable(self, body: dict | None = None) -> dict:
        b = body or {}
        try:
            network = netrunner.validate_ap_network(
                address=b.get("ap_address") or netrunner.AP_ADDRESS,
                netmask=b.get("netmask") or netrunner.AP_NETMASK,
                dhcp_start=b.get("dhcp_start") or netrunner.AP_DHCP_START,
                dhcp_end=b.get("dhcp_end") or netrunner.AP_DHCP_END)
            netrunner.reject_management_subnet_overlap(
                network, [self.target.get("host"), self.target.get("source_ip")])
            netrunner.validate_channel(b.get("channel"))
            steps = netrunner.ap_enable_steps(
                ssid=b.get("ssid"), passphrase=b.get("passphrase"), channel=b.get("channel"),
                ap_address=b.get("ap_address"), netmask=b.get("netmask"),
                dhcp_start=b.get("dhcp_start"), dhcp_end=b.get("dhcp_end"), **self._radio_args())
        except netrunner.NetrunnerError as e:
            return {"ok": False, "error": "AP_REJECTED", "message": _sanitize(str(e))}
        out = self.apply_steps(steps, "AP_ENABLE")
        if out.get("ok"):
            out["wifi"] = self.document().get("wifi")
        return out

    @staticmethod
    def embedded_ap_parameters(body):
        if set(body) != {"ssid", "passphrase", "channel"} or type(body["channel"]) is not int:
            raise HostError("AP_REJECTED", "Enter a network name, WPA2 passphrase and channel.")
        try:
            ssid = netrunner.validate_ssid(body["ssid"])
            psk = netrunner.derive_psk(ssid, body["passphrase"])
            channel = netrunner.validate_channel(body["channel"])
        except netrunner.NetrunnerError as error:
            raise HostError("AP_REJECTED", str(error)) from None
        return {"ssid_hex": ssid.encode("utf-8").hex(), "psk": psk, "channel": channel}

    def ap_disable(self, _body=None) -> dict:
        return self.apply_steps(netrunner.ap_disable_steps(**self._radio_args()), "AP_DISABLE")

    def client_connect(self, body: dict | None = None) -> dict:
        b = body or {}
        try:
            steps = netrunner.client_connect_steps(
                ssid=b.get("ssid"), passphrase=b.get("passphrase"),
                addressing=b.get("addressing") or netrunner.ADDRESS_DHCP,
                static=b.get("static"), **self._radio_args())
        except netrunner.NetrunnerError as e:
            return {"ok": False, "error": "CLIENT_REJECTED", "message": _sanitize(str(e))}
        return self.apply_steps(steps, "CLIENT_CONNECT")

    @staticmethod
    def client_join_parameters(body):
        """Validate the embedded client request before it crosses the host boundary."""
        if set(body) != {"ssid", "security", "passphrase", "hidden"} or type(body["hidden"]) is not bool:
            raise HostError("CLIENT_REJECTED", "Enter a network name and choose its security type.")
        try:
            ssid = netrunner.validate_ssid(body["ssid"])
            if body["security"] == "wpa2":
                psk = netrunner.derive_psk(ssid, body["passphrase"])
            elif body["security"] == "open" and body["passphrase"] == "":
                psk = None
            else:
                raise HostError("CLIENT_REJECTED", "Choose Open or WPA2 Personal for this network.")
        except netrunner.NetrunnerError as error:
            raise HostError("CLIENT_REJECTED", str(error)) from None
        return {"ssid_hex": ssid.encode("utf-8").hex(), "psk": psk, "hidden": body["hidden"]}

    def startup_policy_parameters(self, body):
        if set(body) != {"mode", "ssid", "passphrase", "channel"}:
            raise HostError("STARTUP_REJECTED", "Check the startup mode and Wi-Fi settings.")
        mode = body["mode"]
        if mode == "OFF" and body["ssid"] == body["passphrase"] == "" and body["channel"] is None:
            return {"mode": mode, "ssid_hex": None, "psk": None, "hidden": False, "channel": None}
        if mode == "AP":
            params = self.embedded_ap_parameters({key: body[key] for key in ("ssid", "passphrase", "channel")})
            return {"mode": mode, "hidden": False, **params}
        if mode == "CLIENT" and body["channel"] is None:
            params = self.client_join_parameters({
                "ssid": body["ssid"], "passphrase": body["passphrase"], "hidden": False,
                "security": "open" if body["passphrase"] == "" else "wpa2",
            })
            return {"mode": mode, "channel": None, **params}
        raise HostError("STARTUP_REJECTED", "Check the startup mode and Wi-Fi settings.")

    def client_disconnect(self, _body=None) -> dict:
        return self.apply_steps(netrunner.client_disconnect_steps(**self._radio_args()),
                                "CLIENT_DISCONNECT")

    def scan(self, _body=None) -> dict:
        session = self._require_session()
        try:
            r = session.transport.run(netrunner.scan_command(), timeout=90)
        except OSError as e:
            return {"ok": False, "error": "SCAN_FAILED", "message": _sanitize(str(e))}
        rows = netrunner.parse_scan(r.get("stdout", ""))
        return {"ok": True, "networks": rows,
                "note": None if rows else "Nothing was heard."}

    def persist_set(self, body: dict | None = None) -> dict:
        b = body or {}
        mode = b.get("mode") or netrunner.MODE_AP
        try:
            if mode == netrunner.MODE_AP:
                netrunner.validate_channel(b.get("channel"))
            psk = (netrunner.derive_psk(b.get("ssid"), b.get("passphrase"))
                   if b.get("passphrase") else None)
            conf = netrunner_persist.build_boot_conf(
                mode=mode, ssid=b.get("ssid"), psk=psk, channel=b.get("channel"),
                hidden=bool(b.get("hidden")),
                addressing=b.get("addressing") or netrunner.ADDRESS_DHCP,
                static=b.get("static"),
                ap_address=b.get("ap_address"), netmask=b.get("netmask"),
                dhcp_start=b.get("dhcp_start"), dhcp_end=b.get("dhcp_end"), **self._radio_args())
        except netrunner.NetrunnerError as e:
            return {"ok": False, "error": "PERSIST_REJECTED", "message": _sanitize(str(e))}
        return self.apply_steps(netrunner_persist.install_steps(conf, **self._startup_args()), "PERSIST")

    def persist_clear(self, _body=None) -> dict:
        return self.apply_steps(netrunner_persist.remove_steps(), "PERSIST_CLEAR")

    def ip_forward(self, enable: bool) -> dict:
        session = self._require_session()
        cmd = (netrunner.ip_forward_enable_command() if enable
               else netrunner.ip_forward_disable_command())
        try:
            r = session.transport.run(cmd, timeout=30)
        except OSError as e:
            return {"ok": False, "error": "IP_FORWARD_FAILED", "message": _sanitize(str(e))}
        now = netrunner.parse_ip_forward(r.get("stdout", ""))
        return {"ok": now is enable, "ip_forward": now,
                "message": None if now is enable else
                           "The receiver did not report the value that was set.",
                "note": ("Routing is a runtime setting. A power cycle clears it "
                         "and nothing on the receiver was changed permanently.")}

    def tools_install(self, _body=None) -> dict:
        want = shipped_digests()
        if not want or not all((TOOLS_BUNDLE_DIR / n).is_file() for n in netrunner.SHIPPED_TOOLS):
            return {"ok": False, "error": "RECEIVER_BUNDLE_NOT_INSTALLED",
                    "message": ("The receiver Wi-Fi bundle is not installed beside the host. "
                                "Build it with receiver/build-max.sh and place it in "
                                "host/device_tools/aarch64/.")}
        session = self._require_session()
        staged_tools = {}
        session.transport.run(netrunner.tools_install_prepare_command(), timeout=60)
        for name in netrunner.SHIPPED_TOOLS:
            blob = (TOOLS_BUNDLE_DIR / name).read_bytes()
            staged = netrunner.TOOLS_DIR + "/." + name + ".new-" + secrets.token_hex(8)
            payload = base64.b64encode(blob).decode("ascii")
            session.transport.run("echo %s | base64 -d > %s && chmod 0755 %s"
                                  % (payload, staged, staged), timeout=120)
            staged_tools[name] = staged
        session.transport.run(netrunner.tools_replace_command(staged_tools), timeout=60)
        probe = session.transport.run(netrunner.tools_probe_command(), timeout=40)
        observed = netrunner.parse_tools_probe(probe.get("stdout", ""), expected=want)
        return {"ok": bool(observed.get("installed")), "tools": observed}

    def tools_remove(self, _body=None) -> dict:
        startup_args = self._startup_args()
        startup_digest = ''
        if startup_args['channel_digest']:
            startup = netrunner_persist.build_boot_script(**startup_args)
            startup_digest = hashlib.sha256(startup.encode()).hexdigest()
        return self.apply_steps([
            {"step": "CHECK_NETWORK_STOPPED", "describe": "Check NetRunner Wi-Fi is stopped",
             "command": netrunner.tools_remove_preflight()},
            *netrunner_persist.remove_steps(retain_settings=True, expected_script_digest=startup_digest),
            {"step": "TOOLS_REMOVE", "describe": "Remove NetRunner client software",
             "command": netrunner.tools_remove_command(),
             "expected_output": f"{netrunner.OK_NR} removed=yes"},
        ], "TOOLS_REMOVE")

    def startup_update(self, body: dict | None = None) -> dict:
        want = shipped_digests()
        digest = want.get(netrunner_channels.NAME)
        if not digest:
            return {"ok": False, "error": "RECEIVER_BUNDLE_NOT_INSTALLED",
                    "message": "The receiver Wi-Fi bundle is not installed beside the host."}
        session = self._require_session()
        args = self._startup_args()
        before = netrunner_persist.parse_probe(
            session.transport.run(netrunner_persist.probe_command(), timeout=20).get("stdout", ""), **args)
        ready = session.transport.run(
            "test \"$(sha256sum %s 2>/dev/null | cut -d' ' -f1)\" = %s && echo CHANNEL_HELPER_READY"
            % (netrunner_channels.PATH, digest), timeout=12)
        if "CHANNEL_HELPER_READY" not in ready.get("stdout", ""):
            return {"ok": False, "error": "CHANNEL_HELPER_MISSING",
                    "message": "Install the receiver Wi-Fi software before updating startup."}
        command, _payload = netrunner_persist.startup_update_command(**args)
        session.transport.run(command, timeout=30)
        after = netrunner_persist.parse_probe(
            session.transport.run(netrunner_persist.probe_command(), timeout=20).get("stdout", ""), **args)
        ok = bool(after.get("startup_matches_shipped"))
        return {"ok": ok, "before": before, "after": after,
                "message": ("Netrunner startup updated; saved network settings retained."
                            if ok else "Startup update could not be verified.")}

    # -- host-local draft -------------------------------------------------- #
    def usb_handoff_document(self, body=None) -> dict:
        import netrunner_handoff
        stored = (local_settings.netrunner_usb_handoff_document() if body is None
                  else local_settings.set_netrunner_usb_handoff(body))
        return {**netrunner_handoff.document(
                    device_name=self.target.get("device_name"),
                    firmware=self.target.get("firmware"),
                    hardware=self.target.get("hardware"),
                    config=stored["config"]), **stored}
