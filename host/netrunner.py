"""
NETRUNNER -- the VRX's network interfaces, and the Wi-Fi radio's mode.

### What it is for, in the operator's terms

Two jobs, and they are not variations of one another:

* **AP** -- the VRX becomes an access point so a phone or laptop can join it and
  use the LIVE functions wirelessly, with no cable.
* **CLIENT** -- the VRX joins somebody else's network, typically a MANET radio's
  access point, so that **CoT multicast reaches the VRX on a second NIC**. Many
  MANET radios carry an access point and multicast CoT onto it.

That second one has a consequence worth stating before any code: today CoT
arrives at the PC and this application forwards each report to the goggles over
USB, because the goggles are not on the network the reports arrive on. In client
mode they would be. So client mode does not merely add a NIC -- it adds a
**second possible source of the same players**, and `cot_source_policy()` below
exists so that turning it on cannot silently double every marker on the map.

### The three interfaces

`eth0`   physical RJ45. The Relay pseudowire terminates here, stock 192.168.1.100.
`usb0`   RNDIS to this PC, 192.168.3.102. How Ascent Control talks to the unit.
`wlan0`  the Wi-Fi radio. An AIC8800 AP stack with hostapd and udhcpd is present
         in firmware and is NOT started at normal boot.

### The two modes are NOT in the same state, and that is the main thing to know

The MAX VRX 19.2.14 root filesystem has since been opened, and it settles both
halves differently. `docs/NETRUNNER_WIFI_EVIDENCE_2026-10-07.md` has the detail.

**AP mode is fully specified and needs nothing added to the receiver.** The
vendor ships `/ar8030soc/wireless/start_wifi.sh` and comments it out of boot in
`S99ar8030`. It powers the radio on GPIO22, loads the two AIC8800 modules, puts
wlan0 at 192.168.0.1 and runs `hostapd` plus `udhcpd`, serving 192.168.0.20-254.
`hostapd`, `hostapd_cli`, `udhcpd`, `udhcpc` and `dhcpcd` are all present.

**Client mode is not in STOCK firmware -- so this application adds it.** The
stock image has no `wpa_supplicant`, `wpa_cli`, `wpa_passphrase`, `iw` or
`iwconfig`; `/etc/wpa_supplicant.conf` and its dhcpcd hook are leftovers pointing
at a binary the image does not contain. So joining a network meant **adding a
binary to the receiver**, cross-compiled for this platform and this kernel's
driver -- and that has been done: a `wpa_supplicant` 2.10 build is shipped by
this application and installed to `/usrdata` (writable storage, not a flash), and
client mode was proven on a MAX HF on 2026-10-10. The distinction the module
still keeps is runtime, not capability: client mode is OFFERED only once that
supplicant is actually installed on the receiver in front of the operator --
`client_mode_status()` reports exactly that, and `netrunner_client_connect`
enforces it.

### How the write path is gated

`MODE_COMMANDS` names the targets whose full cycle has been run on real hardware,
exactly like the Service Mode bootstrap registry. The MAX HF is in it: AP and
CLIENT were both proven on 2026-10-10. An unregistered receiver is still refused
by default -- an entry is earned on hardware, never by reading a filesystem.

Two things are deliberately NOT inherited or assumed: the shipped AP config
carries `ssid=test` with sample security, so this module BUILDS its own hostapd
config (in /tmp) and never edits the vendor file; and the AP's address and DHCP
pool are operator-settable but validated together (`validate_ap_network`) so a
bad subnet is refused rather than producing a server that leases nothing.

Everything here touches `wlan0` ONLY. usb0 (this PC's link) and eth0 (the video
pseudowire) are never reconfigured -- that rule is what keeps a Wi-Fi change from
cutting the operator off from the receiver.
"""
from __future__ import annotations

import re

SCHEMA = "ascent.netrunner.v1"

# --------------------------------------------------------------------------- #
# Modes
# --------------------------------------------------------------------------- #

MODE_OFF = "OFF"
MODE_AP = "AP"
MODE_CLIENT = "CLIENT"
MODE_UNKNOWN = "UNKNOWN"
MODES = (MODE_OFF, MODE_AP, MODE_CLIENT, MODE_UNKNOWN)

#: The two an operator can ask for. UNKNOWN is an observation, never a request.
REQUESTABLE = (MODE_OFF, MODE_AP, MODE_CLIENT)

MODE_PURPOSE = {
    MODE_AP: ("A phone or laptop joins the receiver directly and uses the LIVE "
              "functions over Wi-Fi."),
    MODE_CLIENT: ("The receiver joins an existing network -- a MANET radio's "
                  "access point, for instance -- so position reports multicast "
                  "on it arrive at the receiver directly."),
    MODE_OFF: "The Wi-Fi radio is down. This is the stock state at every boot.",
    MODE_UNKNOWN: "The radio's state has not been read from the receiver.",
}

# --------------------------------------------------------------------------- #
# Interfaces
# --------------------------------------------------------------------------- #

#: What each NIC is for. Descriptive only -- `observe()` reports what is actually
#: there, and an interface missing from this table is still reported.
INTERFACE_ROLES = {
    "eth0": {"role": "Wired RJ45. The Relay pseudowire terminates here.",
             "stock_address": "192.168.1.100", "managed_by_netrunner": False},
    "usb0": {"role": "USB connection to this computer. Ascent Control uses it.",
             "stock_address": "192.168.3.102", "managed_by_netrunner": False},
    "wlan0": {"role": "Wi-Fi radio. Access point or client.",
              "stock_address": None, "managed_by_netrunner": True},
}

#: NETRUNNER touches exactly one interface. eth0 carries the video pseudowire and
#: usb0 is the link this application is talking over -- reconfiguring either from
#: here would cut the operator off from the thing doing the reconfiguring.
MANAGED_INTERFACE = "wlan0"


#: What the 19.2.14 rootfs trace established, as data so the UI and any future
#: work share one source. AP and CLIENT are deliberately separate entries: they
#: are in genuinely different states and collapsing them would hide that.
STACK = {
    "ap": {
        "supported_by_stock_firmware": True,
        "needs_binary_added": False,
        "start_script": "/ar8030soc/wireless/start_wifi.sh",
        "commented_out_of_boot_in": "/etc/init.d/S99ar8030",
        "address": "192.168.0.1",
        "dhcp_pool": "192.168.0.20-192.168.0.254",
        "powers_radio_via_gpio": 22,
        "shipped_ssid_is_a_sample": True,
    },
    "client": {
        "supported_by_stock_firmware": False,
        "needs_binary_added": True,
        "missing": ("wpa_supplicant", "wpa_cli", "wpa_passphrase",
                    "iw", "iwconfig"),
        "note": ("/etc/wpa_supplicant.conf and the dhcpcd hook are leftovers "
                 "pointing at a binary the image does not contain."),
    },
    "evidence": "docs/NETRUNNER_WIFI_EVIDENCE_2026-10-07.md",
}


class NetrunnerError(RuntimeError):
    def __init__(self, code: str, message: str, evidence: dict | None = None):
        super().__init__(message)
        self.code, self.evidence = code, evidence or {}


# --------------------------------------------------------------------------- #
# Observation
# --------------------------------------------------------------------------- #

def observe(*, interfaces_text=None, wifi_text=None) -> dict:
    """What the receiver actually reports. Never what the firmware can do.

    Both inputs are raw output from Service Mode read operations -- there is no
    device contact in this module. `None` means that read did not happen, which
    is reported as UNKNOWN rather than filled in.

    The one thing this must never do is call Wi-Fi active because the firmware
    contains an access-point stack.
    """
    out = {
        "schema": SCHEMA,
        "interfaces": _parse_interfaces(interfaces_text),
        "mode": MODE_UNKNOWN,
        "mode_detail": MODE_PURPOSE[MODE_UNKNOWN],
        "wlan0_up": None,
        "observed": False,
        "managed_interface": MANAGED_INTERFACE,
    }
    if wifi_text is None:
        return out
    out["observed"] = True
    up, hostapd, supplicant = _parse_wifi(wifi_text)
    out["wlan0_up"] = up
    out["hostapd_running"] = hostapd
    out["supplicant_running"] = supplicant

    # Both daemons running is not a mode, it is a mess, and reporting either one
    # of them would be picking a side on no evidence.
    if hostapd and supplicant:
        out["mode"] = MODE_UNKNOWN
        out["mode_detail"] = ("Both an access point and a client are running on "
                              "the radio. That is not a state this application "
                              "put it in, and it will not guess which one wins.")
        return out
    if up is False:
        out["mode"], out["mode_detail"] = MODE_OFF, MODE_PURPOSE[MODE_OFF]
    elif hostapd:
        out["mode"], out["mode_detail"] = MODE_AP, MODE_PURPOSE[MODE_AP]
    elif supplicant:
        out["mode"], out["mode_detail"] = MODE_CLIENT, MODE_PURPOSE[MODE_CLIENT]
    elif up:
        # The interface is up with neither daemon. Something brought it up that
        # this application does not model; UNKNOWN is the honest answer.
        out["mode"] = MODE_UNKNOWN
        out["mode_detail"] = ("The radio is up but neither an access point nor a "
                              "client is running on it.")
    return out


def nic_read_command() -> str:
    """One read that serves the NIC readout on EVERY receiver.

    `ip -o link` has no addresses and `ip -o addr` has no reliable up flag for a
    down interface (it prints no line at all for one with no address), so both
    are read and merged. ifconfig is the fallback for an image with no iproute2.
    """
    # Dropbear non-login shells on Gnd485 omit /sbin from PATH even though
    # the vendor provides both tools there. Preserve the ordinary lookup,
    # then use fixed vendor/BusyBox paths before declaring the read empty.
    return ("echo __LINK__; (ip -o link show 2>/dev/null || "
            "/sbin/ip -o link show 2>/dev/null || ifconfig -a 2>/dev/null || "
            "/bin/busybox ifconfig -a 2>/dev/null); "
            "echo __ADDR__; (ip -o -4 addr show 2>/dev/null || "
            "/sbin/ip -o -4 addr show 2>/dev/null || ifconfig 2>/dev/null || "
            "/bin/busybox ifconfig 2>/dev/null); "
            "echo __LEASE__; (ls /var/lib/dhcp*/*.leases /tmp/*.leases "
            "/var/lib/misc/*.leases 2>/dev/null; pidof udhcpc dhcpcd 2>/dev/null); true")


def _addr_map(text) -> dict:
    """iface -> list of IPv4 CIDRs, from `ip -o -4 addr` or ifconfig."""
    out, current = {}, None
    for line in str(text or "").splitlines():
        parts = line.split()
        if not parts:
            continue
        # "2: eth0    inet 192.168.1.100/24 brd ..."  -- ip -o -4 addr
        if len(parts) >= 4 and parts[0].rstrip(":").isdigit() and "inet" in parts:
            i = parts.index("inet")
            if i + 1 < len(parts):
                out.setdefault(parts[1].split("@")[0], []).append(parts[i + 1])
            continue
        # ifconfig: the name heads its block, the address comes on a later line
        if line[:1].isalnum():
            current = parts[0].rstrip(":")
        if current and "inet addr:" in line:
            addr = line.split("inet addr:", 1)[1].split()[0]
            mask = line.split("Mask:", 1)[1].split()[0] if "Mask:" in line else None
            out.setdefault(current, []).append(
                addr + ("/" + mask if mask else ""))
        elif current and parts[0] == "inet" and len(parts) > 1:
            out.setdefault(current, []).append(parts[1])
    return out


def _parse_interfaces(text, addr_text=None, lease_text=None) -> list:
    """`ip -o link show` or `ifconfig -a`, whichever answered.

    Accepts the combined output of `nic_read_command` as a single string, which
    is what the harness passes. Splitting on the markers here rather than at the
    call site means every caller gets addresses without having to know the read.
    """
    if not text:
        return []
    raw = str(text)
    if "__LINK__" in raw:
        _, _, rest = raw.partition("__LINK__")
        link_part, _, tail = rest.partition("__ADDR__")
        addr_part, _, lease_part = tail.partition("__LEASE__")
        raw, addr_text, lease_text = link_part, addr_text or addr_part, \
            lease_text or lease_part

    addrs = _addr_map(addr_text)
    # A DHCP client running at all is what distinguishes "fixed" from "assigned".
    # Which interface it serves is not knowable from a pid, so this reports the
    # fact and does not attribute it -- "DHCP client running on this receiver"
    # is true; "eth0 is DHCP" would be a guess.
    dhcp_seen = bool(str(lease_text or "").strip())

    found, seen = [], set()
    for line in raw.splitlines():
        if line.startswith("__"):
            continue
        name = None
        # "2: eth0: <BROADCAST,...>"  -- the ip -o form
        if ":" in line:
            parts = line.split(":")
            if len(parts) >= 2 and parts[0].strip().isdigit():
                name = parts[1].strip().split("@")[0]
        # "eth0      Link encap:..."  -- the ifconfig form
        if name is None and line[:1].isalnum():
            name = line.split()[0].rstrip(":")
        if not name or name in seen:
            continue
        seen.add(name)
        role = INTERFACE_ROLES.get(name, {})
        got = addrs.get(name, [])
        stock = role.get("stock_address")
        found.append({
            "name": name,
            "role": role.get("role", "Not modelled by Ascent Control."),
            "managed": bool(role.get("managed_by_netrunner")),
            "up": " UP" in line or ",UP" in line or "<UP" in line,
            "addresses": got,
            "address": got[0] if got else None,
            # Said as evidence, not as a verdict: this receiver's addresses are
            # written by boot scripts, so "matches the address the vendor script
            # sets" is the strongest honest statement, not "static".
            "matches_stock_address": (
                None if not got or stock is None
                else any(a.split("/")[0] == stock for a in got)),
            "dhcp_client_running_on_receiver": dhcp_seen,
        })
    return found


def _parse_wifi(text):
    """The existing wifi_state read: ifconfig wlan0, then a daemon count."""
    s = str(text)
    head, _, tail = s.partition("---")
    up = None
    if head.strip():
        up = ("UP" in head) or ("RUNNING" in head)
    elif "wlan0" not in s:
        up = False
    hostapd = _count(tail) > 0
    # The stock read only counts hostapd. A supplicant count needs a richer read,
    # and until it exists this stays None rather than False -- "not looked for"
    # is not "not there".
    supplicant = None
    return up, hostapd, supplicant


def _count(text) -> int:
    for tok in str(text).split():
        if tok.strip().isdigit():
            return int(tok)
    return 0


# --------------------------------------------------------------------------- #
# Mode change -- described, refused
# --------------------------------------------------------------------------- #

#: (device_name, firmware_release) -> the modes PROVEN on that target.
#:
#: An entry is earned by running the full cycle on the hardware, not by reading
#: the rootfs. `("Ascent_VRX_max_HF", None)` was earned on 2026-10-10: the
#: disable steps tore the vendor AP down, `ap_enable_steps` brought it back up
#: under THIS application's own hostapd config -- hostapd reported AP-ENABLED on
#: SSID ASCENT-MAXHF-1001, udhcpd started, wlan0 carried 192.168.0.1.
#:
#: CLIENT is now listed for the MAX HF, earned the same way: on 2026-10-10 the
#: shipped wpa_supplicant 2.10 ran on the receiver, listed the nl80211 driver and
#: scanned real networks. It still carries a RUNTIME gate the registry does not
#: express -- the supplicant has to be INSTALLED to /usrdata first -- which
#: netrunner_client_connect enforces and client_mode_status reports. The registry
#: says "this model can do client mode"; the runtime says "and it is ready now".
#:
#: A `None` firmware is a device-wide entry: the AP stack is a property of the
#: /ar8030soc/wireless payload, which has been in the same place across the
#: images this project has examined. An exact (name, firmware) key wins over it,
#: so a target that turns out to differ can be pinned without touching this one.
MODE_COMMANDS: dict[tuple, dict] = {
    ("Ascent_VRX_pro", "Ascent_VRX_Pro_18_21_10"): {
        "modes": (MODE_AP, MODE_CLIENT, MODE_OFF),
        "proven_on": "2026-10-31",
        "proven_by": ("Pro1828 / Ascent-VRX-Pro-V3.0-1.0: candidate AP R4 "
                      "ASUS DHCP, association/reconnect, RTSP OPTIONS and full off; "
                      "client positive R2 DHCP and full off using the stock DHCP "
                      "deconfig hook, plus negative join/off. Integrated AC and "
                      "boot persistence qualification remain separate."),
    },
    ("Ascent_VRX_max_WF", "Ascent_VRX_Max_19_2_14"): {
        "modes": (MODE_AP, MODE_CLIENT, MODE_OFF),
        "proven_on": "2026-11-22",
        "proven_by": "Operator confirmed the previously working MAX WF AP and Client modes.",
    },
    ("Ascent_VRX_max_HF", None): {
        "modes": (MODE_AP, MODE_CLIENT, MODE_OFF),
        "proven_on": "2026-10-10",
        "proven_by": ("full ap_disable_steps -> ap_enable_steps cycle on serial "
                      "1001; shipped wpa_supplicant 2.10 ran, listed nl80211 and "
                      "scanned real networks (client mode)"),
    },
}


def mode_commands_for(device_name, firmware):
    """Exact target first, then the device-wide entry. No fuzzy matching.

    Returns None when the target is not in the registry, which is what keeps
    `plan_mode_change` refusing by default rather than refusing by accident.
    """
    if device_name is None:
        return None
    return (MODE_COMMANDS.get((device_name, firmware))
            or MODE_COMMANDS.get((device_name, None)))

BLOCKED_NO_TARGET = "NO_PROVEN_MODE_COMMANDS"
BLOCKED_WOULD_CUT_LINK = "WOULD_CUT_THE_ACTIVE_LINK"
BLOCKED_UNKNOWN_STATE = "CURRENT_MODE_UNKNOWN"
BLOCKED_BAD_MODE = "MODE_NOT_REQUESTABLE"
BLOCKED_NO_CREDENTIALS = "CLIENT_NEEDS_A_NETWORK"
BLOCKED_ALREADY = "ALREADY_IN_THAT_MODE"

#: Why one specific mode is refused on a receiver we DO otherwise drive -- i.e.
#: a registered target whose `modes` does not list this one. Client mode is
#: proven on the MAX HF, so this fires only on some OTHER registered model that
#: has not had the client cycle run on it; the wording is about that model, not
#: a claim that the firmware can never do it.
MODE_NOT_PROVEN = {
    MODE_CLIENT: (
        "Client mode has not been proven on this receiver model yet. Access "
        "point mode is offered. Joining a network needs the client cycle run on "
        "this model first (the wpa_supplicant this application ships is installed "
        "to the receiver, not flashed)."),
}

UNAVAILABLE_BANNER = "WI-FI MODE CHANGES UNAVAILABLE — NOT YET PROVEN ON THIS RECEIVER"
UNAVAILABLE_BODY = (
    "Ascent Control can read the receiver's network interfaces but cannot yet "
    "change the Wi-Fi mode on it. Reading is safe; changing it is not, until the "
    "exact steps for this model are established.")


def plan_mode_change(*, requested, observed, device_name=None, firmware=None,
                     network=None, live_transport=None) -> dict:
    """What would happen, and why it will not.

    Pure. Describes the change in full so the UI can show it honestly, and
    returns `allowed: False` for every input in this build.

    `live_transport` names the interface the operator's LIVE session is arriving
    on, if any. Reconfiguring the radio out from under a LIVE session being
    served over that same radio would drop the operator mid-flight, and they
    would have no obvious way to understand why -- so it is refused, by name,
    rather than left to be discovered.
    """
    if requested not in REQUESTABLE:
        return _blocked(BLOCKED_BAD_MODE,
                        f"{requested!r} is not a mode that can be asked for.")

    current = (observed or {}).get("mode", MODE_UNKNOWN)

    if current == MODE_UNKNOWN:
        return _blocked(BLOCKED_UNKNOWN_STATE,
                        "The radio's current mode could not be read, so nothing "
                        "will be changed.")
    if current == requested:
        return _blocked(BLOCKED_ALREADY, f"The radio is already in {requested}.")
    if requested == MODE_CLIENT and not (network or {}).get("ssid"):
        return _blocked(BLOCKED_NO_CREDENTIALS,
                        "Client mode needs the name of the network to join.")
    if live_transport == MANAGED_INTERFACE:
        return _blocked(BLOCKED_WOULD_CUT_LINK,
                        "A LIVE session is being served over the Wi-Fi radio. "
                        "Changing its mode would end that session. Connect over "
                        "USB first.")

    commands = mode_commands_for(device_name, firmware)
    if not commands:
        return _blocked(BLOCKED_NO_TARGET, UNAVAILABLE_BODY,
                        {"device_name": device_name, "firmware": firmware})
    if requested not in commands.get("modes", ()):
        # The target is known and this particular mode is not. Said separately
        # from "unknown target" because the fix is different: CLIENT needs a
        # binary put on the receiver, not a registry entry.
        return _blocked(BLOCKED_NO_TARGET, MODE_NOT_PROVEN.get(
            requested, UNAVAILABLE_BODY),
            {"device_name": device_name, "firmware": firmware,
             "proven_modes": list(commands.get("modes", ()))})

    return {"allowed": True, "from": current, "to": requested,
            "effects": _effects(requested), "blocked": None, "message": None}


def _blocked(code, message, evidence=None) -> dict:
    return {"allowed": False, "blocked": code, "message": message,
            "evidence": evidence or {}, "effects": None}


def _effects(mode) -> list:
    """Said in advance, because two of these surprise people."""
    if mode == MODE_AP:
        return [
            "The receiver starts its own Wi-Fi network.",
            "A phone or laptop can join it and use the LIVE functions.",
            "It will not be on any other network while it is an access point.",
        ]
    if mode == MODE_CLIENT:
        return [
            "The receiver joins the named network.",
            "Position reports multicast on that network can reach the receiver "
            "directly.",
            "It stops being an access point, so anything connected to it is "
            "disconnected.",
        ]
    return ["The Wi-Fi radio goes down.",
            "Anything connected to the receiver over Wi-Fi is disconnected."]


# --------------------------------------------------------------------------- #
# Two sources of the same players
# --------------------------------------------------------------------------- #

FORWARD_FROM_PC = "FORWARD_FROM_PC"
RECEIVE_ON_VRX = "RECEIVE_ON_VRX"
BOTH_REFUSED = "REFUSED_WOULD_DUPLICATE"  # historical diagnostic code; no current refusal


BOTH_ACTIVE = "DIRECT_AND_PC_FORWARD"
NO_COT_SOURCE = "NO_ACTIVE_COT_SOURCE"


def cot_source_policy(*, vrx_mode, vrx_joins_multicast, pc_forwarding) -> dict:
    """Describe independently observed paths; radio mode is not a CoT gate.

    The receiver can hear CoT over its AP, a client network or wired interfaces.
    Direct and PC reports share UID-based refresh semantics in the object store.
    This helper does not enable a listener or establish hardware qualification.
    """
    if vrx_joins_multicast and pc_forwarding:
        return {"source": BOTH_ACTIVE, "message": "Receiver reception and PC forwarding are active; repeated UIDs refresh the same contact."}
    if vrx_joins_multicast:
        return {"source": RECEIVE_ON_VRX, "message": "The receiver receives directly; no PC forwarding is required."}
    if pc_forwarding:
        return {"source": FORWARD_FROM_PC, "message": "This PC forwards received reports to the receiver."}
    return {"source": NO_COT_SOURCE, "message": "No active CoT path was reported."}


CLIENT_NO_RADIO = ("No usable Wi-Fi interface was observed on this receiver, so "
                   "joining a network is unavailable. Physical radio presence "
                   "has not been established by this check.")
CLIENT_NO_SUPPLICANT = (
    "Client mode needs the Wi-Fi client software (wpa_supplicant), which stock "
    "firmware does not carry. Install it first -- it is added to the receiver's "
    "writable storage, not flashed, and can be removed again.")
CLIENT_NOT_READ = "Whether this receiver can join a network has not been read yet."


def client_mode_status(*, wifi_present=None, tools_installed=None) -> dict:
    """Is joining a network available on THIS receiver right now?

    Client mode IS implemented and was proven on hardware 2026-10-10. What gates
    it is runtime fact, not policy: the box needs the radio AND the supplicant
    this application ships has to be installed on it (to /usrdata, not flashed).
    Unknown inputs -- nothing read from the receiver yet -- report unavailable
    with a 'not read' reason, never a false 'this cannot work'.
    """
    missing = list(STACK["client"]["missing"])
    if wifi_present is False:
        return {"available": False, "reason": CLIENT_NO_RADIO, "missing": missing}
    if tools_installed is True:
        return {"available": True, "reason": None, "missing": []}
    if tools_installed is False:
        return {"available": False, "reason": CLIENT_NO_SUPPLICANT,
                "missing": missing}
    return {"available": False, "reason": CLIENT_NOT_READ, "missing": missing}


def document(*, observed=None, device_name=None, firmware=None,
             wifi_present=None, tools_installed=None) -> dict:
    """Everything the page needs, with the refusal stated rather than implied.

    `wifi_present`/`tools_installed` are the receiver's runtime facts, supplied
    by the caller once they are read; left None (nothing read yet) client mode
    reports 'not read', never a false 'unsupported'.
    """
    obs = observed or observe()
    available = bool(mode_commands_for(device_name, firmware))
    return {
        "schema": SCHEMA,
        "observed": obs,
        "modes": [{"value": m, "purpose": MODE_PURPOSE[m]} for m in REQUESTABLE],
        "managed_interface": MANAGED_INTERFACE,
        "mode_change_available": available,
        "banner": None if available else UNAVAILABLE_BANNER,
        "banner_detail": None if available else UNAVAILABLE_BODY,
        # The blocker is no longer a missing artefact. The AP path is proven on
        # the MAX HF; what stops another receiver is that the cycle has not been
        # run on IT, which is a different sentence and a different remedy.
        "blocker": None if available else {
            "code": BLOCKED_NO_TARGET,
            "reason": ("AP and client mode changes are unavailable for this receiver "
                       "profile. Network and installed-tool status remain readable."),
            "proven_targets": sorted({n for (n, _f) in MODE_COMMANDS}),
        },
        # The AP network an operator gets by default, so the UI prefills the
        # address / DHCP-range fields from one source instead of hardcoding them.
        "ap_net": default_ap_net(),
        # AP is a radio; CLIENT is a radio PLUS a supplicant this app installs to
        # the receiver's writable storage. Reported from the receiver's own
        # runtime facts when the caller has read them; 'not read' until then.
        "client_mode": client_mode_status(wifi_present=wifi_present,
                                           tools_installed=tools_installed),
    }


# --------------------------------------------------------------------------- #
# AP MODE
#
# Built on the rootfs trace in docs/NETRUNNER_WIFI_EVIDENCE_2026-10-07.md, which
# found the whole bring-up already present and merely commented out of boot.
# Everything below composes those same steps; nothing new is put on the device.
#
# OUR CONFIG GOES IN /tmp, AND THE VENDOR FILE IS NEVER TOUCHED. Three reasons,
# and the first is enough on its own:
#
#   * the shipped /ar8030soc/wireless/hostapd.conf has `ssid=test` with the
#     security lines at sample defaults. Editing it in place would make the
#     operator's SSID and passphrase persist on the receiver with no obvious way
#     back, and would destroy the vendor's file to do it;
#   * /tmp is tmpfs, so a power cycle undoes everything this feature did --
#     which is the honest rollback story for a radio;
#   * hostapd takes the config path as an argument, so using our own costs
#     nothing.
#
# WHAT THIS DOES NOT DO: client/station mode. The image has no wpa_supplicant,
# wpa_cli, wpa_passphrase, iw or iwconfig, so there is no tool on the unit that
# can join a network -- and the leftover /etc/wpa_supplicant.conf points at a
# binary that is not there. Offering a selector that cannot work is the thing
# this module refuses to do.
# --------------------------------------------------------------------------- #

AP_CONF = "/tmp/ascent_hostapd.conf"
AP_LEASES = "/tmp/udhcpd.leases"
AP_ADDRESS = "192.168.0.1"
AP_NETMASK = "255.255.255.0"
#: The lease pool the AP serves. Defaults match the vendor script's own pool, so
#: an operator who sets nothing gets exactly what AP mode always gave. Both ends
#: are operator-settable (validate_ap_network checks them against the subnet).
AP_DHCP_START = "192.168.0.20"
AP_DHCP_END = "192.168.0.254"
AP_RADIO_GPIO = 22

#: 2.4 GHz only. The trace shows no evidence of what the AIC8800 does on 5 GHz
#: in this configuration, and a channel the radio refuses is indistinguishable
#: from a bring-up that failed.
AP_CHANNELS = (1, 6, 11)  # Legacy fallback only; live offerings come from nl80211.
AP_DEFAULT_CHANNEL = 6

# MAX 19.2.14 vendor hostapd.conf enables HT. Omitting ieee80211n
# silently replaced that profile with legacy operation. Keep a 20 MHz profile
# here; channel-width selection and sustained streaming require bench evidence.
AP_PERFORMANCE_DIRECTIVES = (
    'ctrl_interface=/tmp/var/run/hostapd',
    'ieee80211n=1',
    'wmm_enabled=1',
    'beacon_int=100',
    'max_num_sta=8',
    'wpa_group_rekey=86400',
    'ht_capab=[SHORT-GI-20][SHORT-GI-40][HT40+]',
)


def ap_performance_directives(channel):
    """Keep the stock MAX channel-6 HT profile; other channels start at HT20."""
    return tuple('ht_capab=[SHORT-GI-20]' if line.startswith('ht_capab=') and channel!=6 else line
                 for line in AP_PERFORMANCE_DIRECTIVES)

SSID_MAX = 32
PSK_MIN, PSK_MAX = 8, 63


def validate_ssid(ssid) -> str:
    """1..32 bytes, printable, no newline.

    It becomes a line in a config file, so a newline would let an operator add
    arbitrary hostapd directives by typing them into the SSID box. Checked here
    rather than escaped at the point of use.
    """
    if not isinstance(ssid, str) or not ssid:
        raise NetrunnerError("SSID_REQUIRED", "an SSID is required")
    try:
        raw = ssid.encode("utf-8")
    except UnicodeEncodeError:
        raise NetrunnerError("SSID_INVALID", "An SSID must be valid UTF-8.") from None
    if len(raw) > SSID_MAX:
        raise NetrunnerError("SSID_TOO_LONG",
                             f"an SSID is at most {SSID_MAX} bytes; this is {len(raw)}")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in ssid):
        raise NetrunnerError("SSID_INVALID",
                             "an SSID cannot contain control characters")
    if ssid.strip() != ssid:
        raise NetrunnerError("SSID_INVALID",
                             "an SSID cannot begin or end with a space")
    return ssid


def validate_passphrase(psk) -> str:
    """WPA2-PSK: 8..63 printable ASCII, which is the standard's own range."""
    if not isinstance(psk, str) or not psk:
        raise NetrunnerError("PASSPHRASE_REQUIRED", "a passphrase is required")
    if not (PSK_MIN <= len(psk) <= PSK_MAX):
        raise NetrunnerError(
            "PASSPHRASE_LENGTH",
            f"a WPA2 passphrase is {PSK_MIN} to {PSK_MAX} characters; "
            f"this is {len(psk)}")
    if any(ord(c) < 0x20 or ord(c) > 0x7E for c in psk):
        raise NetrunnerError("PASSPHRASE_INVALID",
                             "a WPA2 passphrase must be printable ASCII")
    return psk


def validate_channel(channel) -> int:
    if channel is None:
        return AP_DEFAULT_CHANNEL
    if isinstance(channel, bool) or not isinstance(channel, int) \
            or channel not in (tuple(range(1,14))+tuple(range(36,145,4))+(149,153,157,161,165)):
        raise NetrunnerError(
            "CHANNEL_UNSUPPORTED",
            "Choose a valid 2.4 or 5 GHz Wi-Fi channel; the receiver must also report it available for AP hosting.")
    return channel


def build_hostapd_conf(*, ssid: str, passphrase: str, channel=None,
                       hidden: bool = False) -> str:
    """The config this application runs hostapd with. WPA2 only.

    No open mode and no WEP: an access point this application turns on is
    carrying the operator's link, and offering a mode that protects nothing
    would be offering a trap. The shipped sample's security lines are not
    inherited -- every field here is set deliberately.
    """
    s = validate_ssid(ssid)
    p = validate_passphrase(passphrase)
    c = validate_channel(channel)
    return "\n".join([
        f"interface={MANAGED_INTERFACE}",
        "driver=nl80211",
        f"ssid={s}",
        f"hw_mode={'g' if c<=13 else 'a'}",
        *ap_performance_directives(c),
        f"channel={c}",
        f"ignore_broadcast_ssid={1 if hidden else 0}",
        "auth_algs=1",                 # open system only; shared key is broken
        "wpa=2",                       # WPA2 only, never 1
        f"wpa_passphrase={p}",
        "wpa_key_mgmt=WPA-PSK",
        "rsn_pairwise=CCMP",           # no TKIP
        "macaddr_acl=0",
        "",
    ])


def default_ap_net() -> dict:
    """The AP network an operator gets if they set nothing. Exposed in the
    document so the UI can prefill the fields with the real defaults rather than
    hardcoding them a second time."""
    return {"address": AP_ADDRESS, "netmask": AP_NETMASK,
            "dhcp_start": AP_DHCP_START, "dhcp_end": AP_DHCP_END}


def validate_ap_network(*, address=AP_ADDRESS, netmask=AP_NETMASK,
                        dhcp_start=AP_DHCP_START, dhcp_end=AP_DHCP_END) -> dict:
    """The AP's own address and its DHCP pool, checked before they become
    config lines or an ifconfig argument.

    LIFELINE NOTE: this only ever describes wlan0. It cannot address usb0 or
    eth0, and nothing here reconfigures anything but the Wi-Fi radio.

    The rules are the ones that make a working pool, stated so a bad entry is
    refused with a reason rather than producing a udhcpd that silently serves
    nothing:
      * every value is a valid IPv4 address / netmask;
      * the AP address and both pool ends live in the same subnet;
      * start <= end (a non-empty pool);
      * the AP's own address is NOT inside the pool -- the router handing out
        leases must not also be leasable, or two clients fight over it.
    """
    import ipaddress
    try:
        ip = ipaddress.IPv4Address(str(address))
    except ValueError:
        raise NetrunnerError("AP_ADDRESS_INVALID",
                             f"{address!r} is not an IPv4 address") from None
    try:
        net = ipaddress.IPv4Network(f"{ip}/{netmask}", strict=False)
    except (ValueError, ipaddress.NetmaskValueError):
        raise NetrunnerError("AP_NETMASK_INVALID",
                             f"{netmask!r} is not a valid netmask") from None
    try:
        start = ipaddress.IPv4Address(str(dhcp_start))
        end = ipaddress.IPv4Address(str(dhcp_end))
    except ValueError:
        raise NetrunnerError(
            "DHCP_RANGE_INVALID",
            f"the DHCP range {dhcp_start!r}..{dhcp_end!r} is not a pair of "
            f"IPv4 addresses") from None
    for label, a in (("start of the DHCP range", start),
                     ("end of the DHCP range", end)):
        if a not in net:
            raise NetrunnerError(
                "DHCP_RANGE_OUT_OF_SUBNET",
                f"the {label} ({a}) is not in the {net} subnet the access "
                f"point serves")
    if int(start) > int(end):
        raise NetrunnerError(
            "DHCP_RANGE_EMPTY",
            f"the DHCP range start ({start}) is after its end ({end})")
    if int(start) <= int(ip) <= int(end):
        raise NetrunnerError(
            "AP_ADDRESS_IN_POOL",
            f"the access point's own address ({ip}) is inside its DHCP pool "
            f"({start}..{end}); it must sit outside the pool")
    return {"address": str(ip), "netmask": str(net.netmask),
            "dhcp_start": str(start), "dhcp_end": str(end)}


def reject_management_subnet_overlap(network, management_addresses):
    """An AP subnet must not replace the route carrying this management link."""
    import ipaddress
    subnet=ipaddress.IPv4Network(network['address']+'/'+network['netmask'],strict=False)
    for address in management_addresses:
        if not address:continue
        try:overlaps=ipaddress.IPv4Address(address) in subnet
        except ipaddress.AddressValueError:continue
        if overlaps:
            raise NetrunnerError('AP_MANAGEMENT_SUBNET_OVERLAP',
                'The Wi-Fi subnet overlaps this receiver’s USB management link. Choose a different Wi-Fi subnet before applying.')


def build_udhcpd_conf(*, address=AP_ADDRESS, netmask=AP_NETMASK,
                      dhcp_start=AP_DHCP_START, dhcp_end=AP_DHCP_END) -> str:
    """The DHCP pool config, written where we can own it. Defaults serve the
    same pool the vendor script does; a caller may set a different subnet."""
    net = validate_ap_network(address=address, netmask=netmask,
                              dhcp_start=dhcp_start, dhcp_end=dhcp_end)
    return "\n".join([
        f"interface {MANAGED_INTERFACE}",
        f"start {net['dhcp_start']}",
        f"end {net['dhcp_end']}",
        f"option subnet {net['netmask']}",
        f"opt router {net['address']}",
        "option lease 864000",
        "option domain local",
        f"lease_file {AP_LEASES}",
        "",
    ])


def wifi_stop_command(processes):
    """Stop only daemons whose argv explicitly names wlan0 or its AP config."""
    allowed={'udhcpc','udhcpd','hostapd','wpa_supplicant'}
    if not processes or not set(processes)<=allowed:
        raise ValueError('Only Wi-Fi daemon names are accepted')
    return r"""for nr_pid in $(pidof __NAMES__ 2>/dev/null); do
case $nr_pid in ''|*[!0-9]*) continue;; esac
if tr '\000' '\n' < /proc/$nr_pid/cmdline 2>/dev/null | awk '
BEGIN {owned=0; prev=""}
{if ((prev=="-i" && $0=="wlan0") || $0=="-iwlan0" || $0=="/tmp/ascent_hostapd.conf" || $0=="/tmp/ascent_udhcpd.conf" || $0=="/ar8030soc/wireless/hostapd.conf" || $0=="/ar8030soc/wireless/udhcpd.conf") owned=1; prev=$0}
END {exit !owned}'; then kill "$nr_pid" 2>/dev/null; fi
done; true""".replace('__NAMES__',' '.join(processes))


def _pro_radio_profile(device_name=None,firmware=None):
    if device_name is not None and str(device_name).lower()=='ascent_vrx_pro':
        import netrunner_pro
        if not netrunner_pro.matches(device_name,firmware):
            raise NetrunnerError('RADIO_PROFILE_UNKNOWN','The Pro radio profile requires its exact supported firmware identity.')
        return netrunner_pro
    return None


def client_stop_command(*,device_name=None,firmware=None):
    """Stop wlan0-owned client daemons and release Pro DHCP state together."""
    command=wifi_stop_command(('wpa_supplicant','udhcpc'))
    profile=_pro_radio_profile(device_name,firmware)
    return command+('; '+profile.client_deconfigure_command() if profile else '')


def radio_gpio(*,device_name=None,firmware=None):
    profile=_pro_radio_profile(device_name,firmware)
    return profile.GPIO if profile else AP_RADIO_GPIO


def radio_prepare_steps(*,device_name=None,firmware=None):
    """MAX power-on is idempotent; never pulse an already-running radio low."""
    profile=_pro_radio_profile(device_name,firmware)
    if profile:return profile.radio_prepare_steps()
    gpio=f'/sys/class/gpio/gpio{AP_RADIO_GPIO}'
    return [
        {'step':'POWER_RADIO','describe':'Power the Wi-Fi radio if it is off',
         'command':f'[ -d {gpio} ] || echo {AP_RADIO_GPIO} > /sys/class/gpio/export; '
                   f'if [ "$(cat {gpio}/value 2>/dev/null)" != 1 ] || '
                   f'[ "$(cat {gpio}/direction 2>/dev/null)" != out ]; then '
                   f'echo high > {gpio}/direction || exit 1; sleep 1; fi'},
        {'step':'LOAD_DRIVER','describe':'Load the radio driver and wait for wlan0',
         'command':'if ! lsmod | grep -q aic8800_fdrv; then '
                   'if ! lsmod | grep -q aic_load_fw; then insmod /ar8030soc/wireless/aic_load_fw.ko || exit 1; sleep 1; fi; '
                   'insmod /ar8030soc/wireless/aic8800_fdrv.ko aicwf_dbg_level=0x1 || exit 1; sleep 1; fi; '
                   'nr_radio_wait=0; while [ ! -d /sys/class/net/wlan0 ] && [ "$nr_radio_wait" -lt 10 ]; do '
                   'sleep 1; nr_radio_wait=$((nr_radio_wait+1)); done; test -d /sys/class/net/wlan0'},
    ]


def ap_enable_steps(*, ssid: str, passphrase: str, channel=None,
                    hidden: bool = False, ap_address=None, netmask=None,
                    dhcp_start=None, dhcp_end=None, device_name=None, firmware=None) -> list:
    """The bring-up, as named steps rather than one opaque blob.

    Named because a radio that does not come up needs to say WHICH step failed:
    "the module did not load" and "hostapd refused the config" are different
    problems with different fixes, and a single command string cannot tell them
    apart.

    The AP address and DHCP pool default to the vendor pool; a caller may set a
    different subnet, validated together by validate_ap_network. Only wlan0 is
    ever addressed -- usb0/eth0 are untouched.
    """
    net = validate_ap_network(
        address=ap_address or AP_ADDRESS, netmask=netmask or AP_NETMASK,
        dhcp_start=dhcp_start or AP_DHCP_START, dhcp_end=dhcp_end or AP_DHCP_END)
    conf = build_hostapd_conf(ssid=ssid, passphrase=passphrase,
                              channel=channel, hidden=hidden)
    profile=_pro_radio_profile(device_name,firmware)
    if profile:conf=profile.ap_configuration(conf)
    dhcp = build_udhcpd_conf(**net)
    prepare=radio_prepare_steps(device_name=device_name,firmware=firmware)
    verify=prepare[:1] if profile else []
    if profile:prepare=prepare[1:]
    return [
        *verify,
        {"step": "STOP_CLIENT",
         "describe": "Stop any client connection (one radio cannot do both)",
         # SYMMETRY WITH client_connect_steps, WHICH THIS DID NOT HAVE.
         # Joining a network stops the access point, but starting an access
         # point did not stop the supplicant -- so switching CLIENT -> AP left
         # wpa_supplicant running and fighting hostapd for wlan0, with the
         # loser being whichever one the driver answered last.
         "command": (client_stop_command(device_name=device_name,firmware=firmware)+"; sleep 1; "
                     f"rm -f {CLIENT_CONF}; rm -rf {CLIENT_CTRL}; true")},
        {"step":"STOP_AP", "describe":"Stop the previous access point before replacing it",
         "command":wifi_stop_command(('udhcpd','hostapd'))+'; sleep 1'},
        *prepare,
        {"step": "INTERFACE_UP",
         "describe": f"Bring {MANAGED_INTERFACE} up on {net['address']}",
         "command": (f"mkdir -p /tmp/var/run; "
                     f"ifconfig {MANAGED_INTERFACE} up; "
                     f"ifconfig {MANAGED_INTERFACE} {net['address']} "
                     f"netmask {net['netmask']}")},
        {"step": "WRITE_CONFIG",
         "describe": "Write this application's own hostapd and DHCP configs",
         "stdin": conf, "target": AP_CONF,
         "command": f"cat > {AP_CONF}"},
        {"step": "WRITE_DHCP_CONFIG",
         "describe": "Write the DHCP pool configuration",
         "stdin": dhcp, "target": "/tmp/ascent_udhcpd.conf",
         "command": "cat > /tmp/ascent_udhcpd.conf"},
        {"step": "START_HOSTAPD",
         "describe": "Start the access point",
         "command": (f"hostapd -B {AP_CONF} && echo {OK_AP} hostapd=started")},
        {"step": "START_DHCP",
         "describe": "Start the DHCP server",
         "command": (f"touch {AP_LEASES}; "
                     f"udhcpd /tmp/ascent_udhcpd.conf && echo {OK_AP} dhcp=started")},
        *ap_verify_steps(),
    ]


def ap_verify_steps():
    """Require a running AP and its own DHCP server, with bounded observation."""
    return [
        {"step":"VERIFY_AP", "describe":"Verify the access point reached ENABLED",
         "command":r'''nr_wait=0; while [ "$nr_wait" -lt 10 ]; do hostapd_cli -p /tmp/var/run/hostapd -i wlan0 status 2>/dev/null | grep -q '^state=ENABLED$' && break; nr_wait=$((nr_wait+1)); sleep 1; done; [ "$nr_wait" -lt 10 ]'''},
        {"step":"VERIFY_DHCP", "describe":"Verify the Wi-Fi DHCP server stayed running",
         "command":r'''nr_dhcp_ok=0; for nr_pid in $(pidof udhcpd 2>/dev/null); do tr '\000' '\n' < /proc/$nr_pid/cmdline 2>/dev/null | grep -Fxq /tmp/ascent_udhcpd.conf && nr_dhcp_ok=1; done; [ "$nr_dhcp_ok" = 1 ]'''},
    ]


def radio_unload_command(*,device_name=None,firmware=None):
    """Do not remove radio power while a still-loaded driver owns it."""
    profile=_pro_radio_profile(device_name,firmware)
    if profile:return profile.radio_unload_command()
    return r"""for nr_module in aic8800_fdrv aic_load_fw; do
nr_modules=$(lsmod) || exit 1
if printf '%s\n' "$nr_modules" | awk -v name="$nr_module" '$1==name {found=1} END {exit !found}'; then
rmmod "$nr_module" || exit 1
nr_modules=$(lsmod) || exit 1
printf '%s\n' "$nr_modules" | awk -v name="$nr_module" '$1==name {found=1} END {exit found}' || exit 1
fi
done"""


def ap_disable_steps(*,device_name=None,firmware=None) -> list:
    """Take it down, in the reverse order, and power the radio off.

    Killing hostapd is not disabling Wi-Fi: the driver was loaded by insmod at
    enable time and the radio is energised by a GPIO, so a disable that stops at
    the daemons leaves the part that draws current still drawing it.
    """
    gpio=radio_gpio(device_name=device_name,firmware=firmware)
    profile=_pro_radio_profile(device_name,firmware)
    return [
        *(profile.radio_prepare_steps()[:1] if profile else []),
        {"step": "STOP_DHCP", "describe": "Stop the DHCP server",
         "command": wifi_stop_command(("udhcpd",))},
        {"step": "STOP_HOSTAPD", "describe": "Stop the access point",
         "command": wifi_stop_command(("hostapd",))},
        {"step": "INTERFACE_DOWN", "describe": f"Bring {MANAGED_INTERFACE} down",
         "command": f"ifconfig {MANAGED_INTERFACE} down 2>/dev/null; true"},
        {"step": "UNLOAD_DRIVER", "describe": "Unload the Wi-Fi driver",
         "command": radio_unload_command(device_name=device_name,firmware=firmware)},
        {"step": "POWER_DOWN_RADIO", "describe": "De-energise the radio",
         "command": (f"[ -d /sys/class/gpio/gpio{gpio} ] && "
                     f"echo 0 > /sys/class/gpio/gpio{gpio}/value; true")},
        {"step": "CLEAN_CONFIG",
         "describe": "Remove this application's config and leases",
         "command": (f"rm -f {AP_CONF} /tmp/ascent_udhcpd.conf {AP_LEASES}; "
                     f"echo {OK_AP} disabled=yes")},
    ]


OK_AP = "ASCENT_AP_OK"


def ap_status_command(*,device_name=None,firmware=None) -> str:
    """Read-only: is it up, on what SSID, and who is associated.

    `pidof`, not `pgrep`: this BusyBox has no pgrep, and a missing command
    inside `$(...)` yields an empty string, which read back as "not running".
    On 2026-10-10 that made a demonstrably running AP -- hostapd reporting
    AP-ENABLED, wlan0 up on 192.168.0.1 -- report mode OFF. A status probe that
    cannot tell "no" from "I could not ask" is worse than no probe.

    `clients` is the same trap: hostapd_cli may be absent, and counting the
    lines of a command that does not exist gives 0, which is a lie that looks
    like a fact. It is reported as unknown unless hostapd_cli actually ran.
    """
    profile=_pro_radio_profile(device_name,firmware)
    driver_test="grep -q '^RTL8189FU '" if profile else "grep -q aic8800_fdrv"
    return (f"echo {OK_AP} hostapd=$(pidof hostapd >/dev/null 2>&1 && echo yes || echo no); "
            f"echo {OK_AP} dhcp=$(pidof udhcpd >/dev/null 2>&1 && echo yes || echo no); "
            f"echo {OK_AP} driver=$(lsmod | {driver_test} && echo yes || echo no); "
            f"echo {OK_AP} addr=$(ip -4 -o addr show {MANAGED_INTERFACE} "
            f"2>/dev/null | awk '/inet/{{print $4}}' | cut -d/ -f1 | head -1); "
            f"if [ -f {AP_CONF} ]; then "
            f"  echo {OK_AP} ssid=$(grep '^ssid=' {AP_CONF} | cut -d= -f2-); "
            f"  echo {OK_AP} channel=$(grep '^channel=' {AP_CONF} | cut -d= -f2); "
            f"fi; "
            f"if command -v hostapd_cli >/dev/null 2>&1; then "
            f"ap_status=$(hostapd_cli -p /tmp/var/run/hostapd -i {MANAGED_INTERFACE} status 2>/dev/null); "
            f"printf '%s\\n' \"$ap_status\" | awk -F= '"
            f"$1==\"state\"{{print \"{OK_AP} ap_state=\"$2}} "
            f"$1==\"secondary_channel\"{{print \"{OK_AP} secondary_channel=\"$2}} "
            f"$1==\"channel\"{{print \"{OK_AP} channel=\"$2}} "
            f"$1==\"ssid[0]\"{{sub(/^[^=]*=/,\"\");print \"{OK_AP} ssid=\"$0}}'; fi; "
            f"if command -v hostapd_cli >/dev/null 2>&1 && "
            f"stations=$(hostapd_cli -p /tmp/var/run/hostapd -i {MANAGED_INTERFACE} all_sta 2>/dev/null); then "
            f"case \"$stations\" in *FAIL*|*'Unknown command'*|*'UNKNOWN COMMAND'*) echo {OK_AP} clients=unknown;; "
            f"*) echo {OK_AP} clients=$(printf '%s\\n' \"$stations\" | grep -c '^[0-9a-fA-F][0-9a-fA-F]:');; esac; "
            f"else echo {OK_AP} clients=unknown; fi; "
            f"echo {OK_AP} end=1")


def parse_ap_status(stdout: str) -> dict:
    """What the device said. Absent fields stay absent rather than defaulting.

    The passphrase is deliberately NOT read back. It is on the device because
    the operator put it there; reading it into this host's memory and then into
    a status document would spread it for no operational benefit.
    """
    fields = {}
    for line in (stdout or "").splitlines():
        if OK_AP not in line:
            continue
        rest = line.split(OK_AP, 1)[1].strip()
        if "=" not in rest:
            continue
        k, _, v = rest.partition("=")
        fields[k.strip()] = v.strip()
    running = fields.get("hostapd") == "yes"
    try:
        clients = int(fields.get("clients", ""))
    except ValueError:
        clients = None
    observed=fields.get('end')=='1'
    ap_state=fields.get('ap_state')or None
    secondary=fields.get('secondary_channel')
    width=(40 if secondary in ('1','-1') else 20 if secondary=='0' else None) if ap_state=='ENABLED' else None
    mode=(MODE_AP if ap_state=='ENABLED' else MODE_OFF if fields.get('hostapd')=='no' else MODE_UNKNOWN)if observed else MODE_UNKNOWN
    return {
        "observed":observed,"ap_state":ap_state,"width_mhz":width,
        "mode": mode,
        "hostapd_running": running,
        "dhcp_running": fields.get("dhcp") == "yes",
        "driver_loaded": fields.get("driver") == "yes",
        "ssid": fields.get("ssid") or None,
        "channel": int(fields["channel"]) if fields.get("channel", "").isdigit() else None,
        "clients": clients,
        "address": fields.get("addr") or None,
    }


def ap_warnings() -> list:
    """Said BEFORE enabling, not after. Each one is a real consequence."""
    return [
        "Powering the Wi-Fi radio on draws current.",
        "The default AP network is 192.168.0.0/24; choose a different subnet if it collides with another link.",
        "Successful setup also saves Wi-Fi settings for the next power cycle. Vendor configuration files remain unchanged.",
    ]


# --------------------------------------------------------------------------- #
# GETTING POSITION REPORTS OFF THE PHONE AND INTO MAPSTER
#
# The goal is an ATAK phone on the receiver's access point whose position
# reports reach MAPSTER. There are two ways that can happen and only one of
# them works on this hardware today.
#
# MULTICAST, RECEIVED ON THE RECEIVER -- BLOCKED, and not for a policy reason.
# ATAK's default is a multicast group (239.2.3.1:6969). Something on the
# receiver would have to join that group on wlan0 and pass what it hears to
# this computer. Measured on the MAX HF on 2026-10-10: there is no socat, no
# python, no perl, no nc -- BusyBox on this image carries ip, tftp and udhcpd
# and no nc applet -- and no tcpdump. /proc/net/igmp shows only 224.0.0.1, the
# group the kernel joins by itself, on every interface. So there is nothing on
# the receiver that can join a group, and this needs a binary cross-compiled
# onto it. That is the same class of work as CLIENT mode, and it is named the
# same way rather than being offered as a setting.
#
# UNICAST, FORWARDED THROUGH THE RECEIVER -- the near-term route. udhcpd hands
# the phone 192.168.0.1 as its default gateway, so the receiver is already in
# the phone's path. With ip_forward on, a phone addressing this computer
# directly reaches it, and the CoT listener that already runs here receives it
# with nothing new on the receiver at all. ip_forward is a runtime sysctl that
# a power cycle resets.
# --------------------------------------------------------------------------- #

COT_MULTICAST_GROUP = "239.2.3.1"
COT_MULTICAST_PORT = 6969

COT_PATH_UNICAST_VIA_RECEIVER = "UNICAST_FORWARDED_BY_RECEIVER"
COT_PATH_MULTICAST_ON_RECEIVER = "MULTICAST_RECEIVED_ON_RECEIVER"

#: What the receiver would need before it could take the multicast path. Each
#: one was looked for on the hardware, not inferred from a package list.
COT_MULTICAST_MISSING = ("socat", "python", "python3", "perl", "nc", "tcpdump")


def ip_forward_read_command() -> str:
    return "cat /proc/sys/net/ipv4/ip_forward 2>/dev/null"


def ip_forward_enable_command() -> str:
    """Runtime only. Nothing is written to a boot script or to persistent
    storage, so a power cycle puts it back to the receiver's own default."""
    return ("echo 1 > /proc/sys/net/ipv4/ip_forward; "
            "echo ASCENT_FWD=$(cat /proc/sys/net/ipv4/ip_forward)")


def ip_forward_disable_command() -> str:
    return ("echo 0 > /proc/sys/net/ipv4/ip_forward; "
            "echo ASCENT_FWD=$(cat /proc/sys/net/ipv4/ip_forward)")


def parse_ip_forward(stdout) -> bool | None:
    """None when it could not be read -- which is not the same as off."""
    for line in reversed(str(stdout or "").splitlines()):
        tok = line.split("ASCENT_FWD=")[-1].strip() if "ASCENT_FWD=" in line \
            else line.strip()
        if tok in ("0", "1"):
            return tok == "1"
    return None


def cot_path_options(*, wifi_mode, ip_forward=None, pc_address=None) -> dict:
    """Which routes into MAPSTER are open, each with what it still needs.

    Both are described whatever the answer. An operator who can only be told
    "multicast does not work" cannot tell whether that is this receiver, this
    build, or something they typed -- so the reason travels with the refusal,
    and so does the one that does work.
    """
    ap_up = wifi_mode == MODE_AP
    unicast_ready = bool(ap_up) and ip_forward is True and bool(pc_address)
    needs = []
    if not ap_up:
        needs.append("the access point to be on")
    if ip_forward is not True:
        needs.append("forwarding to be enabled on the receiver")
    if not pc_address:
        needs.append("this computer's address on the receiver network")
    return {
        "recommended": COT_PATH_UNICAST_VIA_RECEIVER,
        "options": [
            {"path": COT_PATH_UNICAST_VIA_RECEIVER,
             "available": unicast_ready,
             "needs": needs,
             "describe": (
                 "The phone sends position reports straight to this computer. "
                 "The receiver is already the phone's gateway, so it only has "
                 "to pass them along."),
             "configure_atak": (
                 "In ATAK, add an outbound unicast destination of "
                 f"{pc_address or '<this computer>'}:{COT_MULTICAST_PORT}."),
             "persistent": False,
             "note": ("Forwarding is a runtime setting. A power cycle turns it "
                      "back off and nothing on the receiver is modified.")},
            {"path": COT_PATH_MULTICAST_ON_RECEIVER,
             "available": False,
             "needs": ["a program added to the receiver that can join a "
                       "multicast group"],
             "describe": (
                 f"The phone multicasts to {COT_MULTICAST_GROUP}:"
                 f"{COT_MULTICAST_PORT} and the receiver listens for it. This "
                 f"is ATAK's default, and this receiver cannot do it."),
             "why_not": (
                 "The receiver has no program that can join a multicast group. "
                 "Measured on the hardware: no socat, python, perl, nc or "
                 "tcpdump, and BusyBox on this image has no nc applet. Adding "
                 "one is a firmware change, not a setting."),
             "missing": list(COT_MULTICAST_MISSING)},
        ],
    }


# --------------------------------------------------------------------------- #
# CLIENT MODE
#
# The receiver had no supplicant, so nothing on it could set a network name on
# the radio. The driver was never the problem: it is a full cfg80211/nl80211
# driver and exports cfg80211_connect_result. Only userspace was missing.
#
# wpa_supplicant 2.10 is cross-compiled for this target and shipped with the
# application. Everything it links against was already on the receiver --
# libnl-3.so.200, libnl-genl-3.so.200, libssl.so.1.1, libcrypto.so.1.1 and
# glibc -- so nothing else is installed beside it.
#
# PROVEN ON HARDWARE 2026-10-10: the binary ran on a MAX HF, reported v2.10,
# listed nl80211, and completed a scan that returned real networks.
# --------------------------------------------------------------------------- #

#: Everything this application adds lives under one directory, so removing it
#: is removing one directory. No vendor path is written to.
TOOLS_DIR = "/usrdata/ascent/netrunner"
SUPPLICANT = TOOLS_DIR + "/wpa_supplicant"
WPA_CLI = TOOLS_DIR + "/wpa_cli"
CLIENT_CONF = TOOLS_DIR + "/wpa.conf"
CLIENT_CTRL = "/tmp/ascent_wpa_ctrl"
CLIENT_LOG = "/tmp/ascent_wpa.log"

#: `/usrdata` on a MAX is a DIRECTORY ON THE READ-WRITE ROOTFS, not the separate
#: writable volume it is on the Industrial, whose rootfs is squashfs. It
#: persists either way, but it is rootfs space here -- 36.1 MB free as measured
#: -- so do not carry the Industrial's assumption across.
TOOLS_ARE_ON_ROOTFS = True

SHIPPED_TOOLS = ("wpa_supplicant", "wpa_cli", "ascent_wifi_channels")

OK_NR = "ASCENT_NR_OK"


def tools_probe_command() -> str:
    """Is the supplicant installed, and is it the build we ship?

    The digest is what answers that. A file of the right name proves nothing:
    an interrupted install leaves one, and so does an older version.
    """
    return (f"echo {OK_NR} dir=$([ -d {TOOLS_DIR} ] && echo yes || echo no); "
            f"for f in {' '.join(SHIPPED_TOOLS)}; do "
            f"  if [ -x {TOOLS_DIR}/$f ]; then "
            f"    echo {OK_NR} $f=$(sha256sum {TOOLS_DIR}/$f | cut -d' ' -f1); "
            f"  else echo {OK_NR} $f=absent; fi; done; "
            f"echo {OK_NR} version=$({SUPPLICANT} -v 2>/dev/null | "
            f"head -1 | sed 's/wpa_supplicant //'); "
            f"echo {OK_NR} end=1")


def parse_tools_probe(stdout, expected: dict | None = None) -> dict:
    """What is installed, and whether it matches what we ship.

    `expected` maps filename -> sha256. A file whose digest does not match is
    reported as MISMATCH, never as installed: running an unknown binary because
    it had the right name is how a half-finished install becomes a mystery.
    """
    fields = {}
    for line in (stdout or "").splitlines():
        if OK_NR not in line:
            continue
        rest = line.split(OK_NR, 1)[1].strip()
        if "=" in rest:
            k, _, v = rest.partition("=")
            fields[k.strip()] = v.strip()
    out = {"installed": False, "version": fields.get("version") or None,
           "files": {}, "mismatched": []}
    want = expected or {}
    present = 0
    core_present = 0
    for f in SHIPPED_TOOLS:
        got = fields.get(f)
        if not got or got == "absent":
            out["files"][f] = None
            continue
        out["files"][f] = got
        if f in want and got != want[f]:
            out["mismatched"].append(f)
        else:
            present += 1
            if f in ("wpa_supplicant","wpa_cli") and want.get(f)==got:core_present += 1
    out["installed"] = core_present == 2
    out['version_state'] = ('CURRENT' if present==len(SHIPPED_TOOLS) and not out['mismatched'] else
                            'UPDATE_REQUIRED' if any(out['files'].values()) else 'NOT_INSTALLED')
    if fields.get('end') != '1' or not all(want.get(f) for f in SHIPPED_TOOLS):
        out['version_state'] = 'UNKNOWN'
    return out


def tools_install_prepare_command() -> str:
    """Make the directory. The binaries themselves are streamed by the host."""
    return f"mkdir -p {TOOLS_DIR} && echo {OK_NR} dir=ready"


def tools_replace_command(staged: dict[str, str]) -> str:
    """Replace a verified set and restore it if a rename fails."""
    import re
    from shlex import quote

    if staged.keys() != set(SHIPPED_TOOLS):
        raise ValueError("Expected the complete NetRunner tool set")
    root = quote(TOOLS_DIR)
    for name in SHIPPED_TOOLS:
        if not re.fullmatch(re.escape(f"{TOOLS_DIR}/.{name}.new-") + r"[0-9a-f]{16}", staged[name]):
            raise ValueError("Unexpected NetRunner staging path")
    names = " ".join(SHIPPED_TOOLS)
    replaces = " && ".join(
        f'mv -f {quote(staged[name])} "$root/{name}"' for name in SHIPPED_TOOLS
    )
    return f"""set -e
root={root}
backup="$root/.replace-backup"
mkdir "$backup"
replacing=no
cleanup() {{
    result=$?
    trap - EXIT
    if [ "$result" -ne 0 ] && [ "$replacing" = yes ]; then
        for name in {names}; do
            if [ -f "$backup/$name" ]; then
                mv -f "$backup/$name" "$root/$name" || exit 1
            else
                rm -f "$root/$name" || exit 1
            fi
        done
    fi
    rm -rf "$backup"
    exit "$result"
}}
trap cleanup EXIT
for name in {names}; do
    if [ -f "$root/$name" ] && [ ! -L "$root/$name" ]; then
        cp -p "$root/$name" "$backup/$name"
    elif [ -e "$root/$name" ] || [ -L "$root/$name" ]; then
        exit 1
    fi
done
replacing=yes
if {replaces}; then
    echo NETRUNNER_FILE_REPLACED
else
    exit 1
fi"""


def tools_remove_preflight() -> str:
    parent = TOOLS_DIR.rsplit("/", 1)[0]
    return (f"command -v pidof >/dev/null && test ! -L {TOOLS_DIR} && "
            f'{{ [ ! -e {parent} ] || [ "$(readlink -f {parent})" = {parent} ]; }} && '
            f'{{ [ ! -e {TOOLS_DIR} ] || [ -d {TOOLS_DIR} ]; }} && '
            '{ nr_pids=$(pidof wpa_supplicant hostapd udhcpd) || test "$?" -eq 1 || exit 1; '
            'for nr_pid in $nr_pids; do '
            'case "$nr_pid" in *[!0-9]*) exit 1;; esac; '
            'nr_exe=$(readlink "/proc/$nr_pid/exe") || '
            '{ [ ! -d "/proc/$nr_pid" ] && continue; exit 1; }; '
            f"case \"$nr_exe\" in {SUPPLICANT}|'{SUPPLICANT} (deleted)') exit 1;; esac; "
            'case "$nr_exe" in */hostapd|*/udhcpd) '
            'if [ ! -r "/proc/$nr_pid/cmdline" ]; then '
            '[ ! -d "/proc/$nr_pid" ] && continue; exit 1; fi; '
            f'if tr "\\000" "\\n" < "/proc/$nr_pid/cmdline" | '
            f'grep -Fxq -e {AP_CONF} -e /tmp/ascent_udhcpd.conf; then exit 1; fi;; esac; '
            'done; }')


def tools_remove_command() -> str:
    """Uninstall executable tools while retaining saved network configuration."""
    paths = [f"{TOOLS_DIR}/{name}" for name in SHIPPED_TOOLS]
    checks = " && ".join(f"test ! -e {path} && test ! -L {path}" for path in paths)
    return (f"{tools_remove_preflight()} && "
            f"rm -f {' '.join(paths)} && {checks} && sync && echo {OK_NR} removed=yes")


def derive_psk(ssid: str, passphrase: str) -> str:
    """The WPA2 pre-shared key, computed HERE.

    Two reasons, and the second is the one that matters for safety:

    1. The plaintext passphrase never reaches the receiver. What is written
       there is the derived key, which is what the protocol uses anyway.
    2. `psk=<64 hex>` is unquoted and cannot contain a quote, a newline or a
       `#`. A WPA2 passphrase is allowed to contain `"`, so writing
       `psk="<passphrase>"` would let a legal passphrase terminate the string
       and append arbitrary wpa_supplicant directives. Deriving removes that
       whole class rather than escaping it.

    This is exactly what `wpa_passphrase` does: PBKDF2-HMAC-SHA1, 4096
    iterations, the SSID as salt, 32 bytes out.
    """
    import hashlib
    s = validate_ssid(ssid)
    p = validate_passphrase(passphrase)
    return hashlib.pbkdf2_hmac("sha1", p.encode("utf-8"),
                               s.encode("utf-8"), 4096, 32).hex()


def build_client_conf(*, ssid: str, passphrase=None, psk=None,
                      hidden: bool = False) -> str:
    """wpa_supplicant.conf for one network.

    An open network is accepted -- it is a real thing operators meet -- but it
    is spelled out as key_mgmt=NONE rather than arrived at by leaving the
    passphrase blank, so nobody reads a missing field as a mistake.
    """
    s = validate_ssid(ssid)
    lines = [f"ctrl_interface={CLIENT_CTRL}", "update_config=0", "",
             "network={", f'\tssid={s.encode("utf-8").hex()}']
    if hidden:
        lines.append("\tscan_ssid=1")
    if passphrase is None and psk is None:
        lines.append("\tkey_mgmt=NONE")
    else:
        lines.append("\tkey_mgmt=WPA-PSK")
        if psk is None:
            psk = derive_psk(s, passphrase)
        elif not isinstance(psk, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", psk):
            raise NetrunnerError("PSK_INVALID", "A derived WPA2 key must be 64 hexadecimal digits.")
        lines.append("\tpsk=" + psk)
    lines += ["}", ""]
    return "\n".join(lines)


ADDRESS_DHCP = "DHCP"
ADDRESS_STATIC = "STATIC"


def validate_static(address, netmask="255.255.255.0", gateway=None) -> dict:
    """A static address, checked before it becomes a command argument."""
    import ipaddress
    try:
        ip = ipaddress.IPv4Address(str(address))
    except ValueError:
        raise NetrunnerError("ADDRESS_INVALID",
                             f"{address!r} is not an IPv4 address") from None
    try:
        nm = ipaddress.IPv4Address(str(netmask))
    except ValueError:
        raise NetrunnerError("NETMASK_INVALID",
                             f"{netmask!r} is not a netmask") from None
    gw = None
    if gateway:
        try:
            gw = ipaddress.IPv4Address(str(gateway))
        except ValueError:
            raise NetrunnerError("GATEWAY_INVALID",
                                 f"{gateway!r} is not an IPv4 address") from None
    return {"address": str(ip), "netmask": str(nm),
            "gateway": str(gw) if gw else None}


def client_connect_steps(*, ssid, passphrase=None, hidden=False,
                         addressing=ADDRESS_DHCP, static=None, device_name=None, firmware=None) -> list:
    """Join a network, as named steps.

    The access point is stopped first and said so: one radio cannot serve a
    network and join one at the same time, and an operator who was using the
    access point is about to lose it.
    """
    conf = build_client_conf(ssid=ssid, passphrase=passphrase, hidden=hidden)
    profile=_pro_radio_profile(device_name,firmware)
    prepare=radio_prepare_steps(device_name=device_name,firmware=firmware)
    verify=prepare[:1] if profile else []
    if profile:prepare=prepare[1:]
    steps = [
        *verify,
        *([{"step":"STOP_CLIENT", "describe":"Release the previous Pro client connection",
            "command":client_stop_command(device_name=device_name,firmware=firmware)}] if profile else []),
        {"step": "STOP_AP",
         "describe": "Stop the access point (one radio cannot do both)",
         "command": (wifi_stop_command(("udhcpd","hostapd"))+"; sleep 1; "
                     f"rm -f {AP_CONF} /tmp/ascent_udhcpd.conf; true")},
        *prepare,
        {"step": "INTERFACE_UP",
         "describe": f"Bring {MANAGED_INTERFACE} up with no address",
         "command": (f"ifconfig {MANAGED_INTERFACE} 0.0.0.0 down 2>/dev/null; "
                     f"sleep 1; ifconfig {MANAGED_INTERFACE} up")},
        {"step": "WRITE_CONFIG",
         "describe": "Write the network configuration",
         "stdin": conf, "target": CLIENT_CONF,
         "command": f"cat > {CLIENT_CONF}"},
        {"step": "START_SUPPLICANT",
         "describe": "Start the supplicant and associate",
         "command": (wifi_stop_command(("wpa_supplicant",))+"; sleep 1; "
                     f"rm -rf {CLIENT_CTRL}; "
                     f"{SUPPLICANT} -B -i {MANAGED_INTERFACE} -D nl80211 "
                     f"-c {CLIENT_CONF} -f {CLIENT_LOG} && "
                     f"echo {OK_NR} supplicant=started")},
        {"step": "WAIT_ASSOCIATED",
         "describe": "Wait for the network to accept us",
         # Polled rather than slept: a wrong passphrase shows as 4-WAY_HANDSHAKE
         # repeating, and waiting a fixed 15s for that tells the operator less
         # than failing at 15s with the state named.
         "command": (f"for i in $(seq 1 30); do "
                     f"  st=$({WPA_CLI} -p {CLIENT_CTRL} -i {MANAGED_INTERFACE} "
                     f"status 2>/dev/null | sed -n 's/^wpa_state=//p'); "
                     f"  [ \"$st\" = COMPLETED ] && break; sleep 1; done; "
                     f"echo {OK_NR} wpa_state=${{st:-UNKNOWN}}")},
    ]
    if addressing == ADDRESS_STATIC:
        st = validate_static(**(static or {}))
        cmd = (f"ifconfig {MANAGED_INTERFACE} {st['address']} "
               f"netmask {st['netmask']}")
        if st["gateway"]:
            cmd += f"; route add default gw {st['gateway']} {MANAGED_INTERFACE} 2>/dev/null"
        steps.append({"step": "ADDRESS_STATIC",
                      "describe": f"Set {st['address']} on {MANAGED_INTERFACE}",
                      "command": cmd + f"; echo {OK_NR} addressing=static"})
    else:
        steps.append({
            "step": "ADDRESS_DHCP",
            "describe": "Ask the network for an address",
            # udhcpc is BusyBox's and is present; dhcpcd is the vendor's and is
            # also present. -n fails when no lease is obtained. Without -q,
            # udhcpc backgrounds after acquisition and keeps renewing the lease.
            "command": (wifi_stop_command(("udhcpc",))+"; "
                        f"udhcpc -i {MANAGED_INTERFACE} -n -t 8 -T 2 "
                        f">/dev/null 2>&1 && echo {OK_NR} addressing=dhcp")})
    return steps


def client_disconnect_steps(*,device_name=None,firmware=None) -> list:
    """Leave the network and put the radio back to how the receiver boots."""
    gpio=radio_gpio(device_name=device_name,firmware=firmware)
    profile=_pro_radio_profile(device_name,firmware)
    return [
        *(profile.radio_prepare_steps()[:1] if profile else []),
        {"step": "STOP_SUPPLICANT", "describe": "Stop the supplicant",
         "command": client_stop_command(device_name=device_name,firmware=firmware)},
        {"step": "INTERFACE_DOWN", "describe": f"Bring {MANAGED_INTERFACE} down",
         "command": (f"ifconfig {MANAGED_INTERFACE} 0.0.0.0 down 2>/dev/null; "
                     f"true")},
        {"step": "UNLOAD_DRIVER", "describe": "Unload the Wi-Fi driver",
         "command": radio_unload_command(device_name=device_name,firmware=firmware)},
        {"step": "POWER_DOWN_RADIO", "describe": "De-energise the radio",
         "command": (f"[ -d /sys/class/gpio/gpio{gpio} ] && "
                     f"echo 0 > /sys/class/gpio/gpio{gpio}/value; true")},
        {"step": "CLEAN", "describe": "Remove the network configuration",
         # The derived key lives in this file. It is removed on disconnect so a
         # receiver that is no longer on the network is not still carrying the
         # credential for it.
         "command": (f"rm -f {CLIENT_CONF} {CLIENT_LOG}; rm -rf {CLIENT_CTRL}; "
                     f"echo {OK_NR} disconnected=yes")},
    ]


def client_status_command() -> str:
    return (f"echo {OK_NR} supplicant=$(pidof wpa_supplicant >/dev/null 2>&1 "
            f"&& echo yes || echo no); "
            f"if [ -S {CLIENT_CTRL}/{MANAGED_INTERFACE} ] || [ -d {CLIENT_CTRL} ]; then "
            f"  {WPA_CLI} -p {CLIENT_CTRL} -i {MANAGED_INTERFACE} status 2>/dev/null | "
            f"  sed -n 's/^\\(wpa_state\\|ssid\\|bssid\\|freq\\|ip_address\\)=/{OK_NR} \\1=/p'; "
            f"fi; "
            f"echo {OK_NR} addr=$(ip -4 -o addr show {MANAGED_INTERFACE} 2>/dev/null | "
            f"awk '/inet/{{print $4}}' | cut -d/ -f1 | head -1); "
            f"echo {OK_NR} end=1")


def parse_client_status(stdout) -> dict:
    fields = {}
    for line in (stdout or "").splitlines():
        if OK_NR not in line:
            continue
        rest = line.split(OK_NR, 1)[1].strip()
        if "=" in rest:
            k, _, v = rest.partition("=")
            fields[k.strip()] = v.strip()
    running = fields.get("supplicant") == "yes"
    st = fields.get("wpa_state")
    return {
        "mode": MODE_CLIENT if (running and st == "COMPLETED") else (
            MODE_UNKNOWN if running else MODE_OFF),
        "supplicant_running": running,
        "wpa_state": st,
        "ssid": fields.get("ssid") or None,
        "bssid": fields.get("bssid") or None,
        "address": fields.get("ip_address") or fields.get("addr") or None,
        # Said plainly, because this is the one an operator hits: the radio
        # associated but the key was wrong, which is not "no network found".
        "note": (None if st == "COMPLETED" else
                 ("The network did not accept the passphrase."
                  if st in ("4WAY_HANDSHAKE", "WPA_HANDSHAKE") else
                  "Looking for the network." if st == "SCANNING" else None)),
    }


def scan_command() -> str:
    """Ask the radio what it can hear. Needs the supplicant running."""
    return (f"{WPA_CLI} -p {CLIENT_CTRL} -i {MANAGED_INTERFACE} scan "
            f">/dev/null 2>&1; sleep 4; "
            f"{WPA_CLI} -p {CLIENT_CTRL} -i {MANAGED_INTERFACE} scan_results 2>/dev/null")


def parse_scan(stdout) -> list:
    """wpa_cli scan_results, newest first by signal.

    A network with no SSID is a hidden one; it is kept and labelled rather than
    dropped, because an operator looking for their hidden network should see
    that something is there.
    """
    rows, seen = [], set()
    for line in (stdout or "").splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        bssid, freq, sig, flags = parts[0], parts[1], parts[2], parts[3]
        ssid = parts[4] if len(parts) > 4 else ""
        if not bssid.count(":") == 5:
            continue
        key = ssid or bssid
        if key in seen:
            continue
        seen.add(key)
        try:
            signal = int(sig)
        except ValueError:
            signal = None
        rows.append({
            "bssid": bssid, "ssid": ssid or None, "hidden": not ssid,
            "frequency": int(freq) if freq.isdigit() else None,
            "signal": signal,
            "secured": "WPA" in flags or "WEP" in flags,
            "flags": flags,
        })
    rows.sort(key=lambda r: (r["signal"] is None, -(r["signal"] or 0)))
    return rows


# --------------------------------------------------------------------------- #
# IS THERE A RADIO IN THIS BOX AT ALL?
#
# Family priors describe the known software stack, never physical chip absence.
# The operator identified RTL8188FTV on a standard-VRX board on 2026-10-23;
# absent wlan0 and missing MAX driver paths cannot rule out a powered-off part.
# The readout and exact mode qualification guards remain separate.
# --------------------------------------------------------------------------- #

WIFI_PRESENT = "PRESENT"
WIFI_ABSENT = "ABSENT"
WIFI_UNKNOWN = "UNKNOWN"

#: Substring, matched case-insensitively against the raw command-60 identity.
#: A prior, not a verdict -- the receiver's own filesystem outranks it below.
WIFI_BY_FAMILY = (
    ("max", WIFI_PRESENT),
    ("gnd", WIFI_UNKNOWN),
    ("vrx_pro", WIFI_PRESENT),
)

WIFI_DRIVER_DIR = "/ar8030soc/wireless"
WIFI_REALTEK_SYSTEM_PATH = "/lib/modules/RTL8189FU.ko"


def wifi_hardware_probe_command() -> str:
    """Observe known driver paths and wlan0, not physical chip presence.

    These paths describe the existing MAX/Pro software profiles. A powered-off
    standard-VRX RTL8188FTV need not enumerate or carry either driver here.
    """
    return (f"echo {OK_NR} driver_dir=$([ -d {WIFI_DRIVER_DIR} ] && echo yes || echo no); "
            f"echo {OK_NR} driver_ko=$([ -f {WIFI_DRIVER_DIR}/aic8800_fdrv.ko ] "
            f"&& echo yes || echo no); "
            f"echo {OK_NR} driver_realtek=$([ -f {WIFI_DRIVER_DIR}/RTL8189FU.ko ] "
            f"&& echo yes || echo no); "
            f"echo {OK_NR} driver_realtek_system=$([ -f {WIFI_REALTEK_SYSTEM_PATH} ] && echo yes || echo no); "
            f"echo {OK_NR} wlan0=$([ -e /sys/class/net/wlan0 ] && echo yes || echo no); "
            f"echo {OK_NR} end=1")


def parse_wifi_hardware(stdout, device_name=None) -> dict:
    """Known software stack PRESENT / ABSENT / UNKNOWN, with its evidence.

    ABSENT refers to the inspected driver/interface, never an absent chip.
    Driver files and family names cannot establish physical radio presence.
    """
    fields = {}
    for line in (stdout or "").splitlines():
        if OK_NR not in line:
            continue
        rest = line.split(OK_NR, 1)[1].strip()
        if "=" in rest:
            k, _, v = rest.partition("=")
            fields[k.strip()] = v.strip()

    prior = WIFI_UNKNOWN
    if device_name:
        low = str(device_name).lower()
        for frag, verdict in WIFI_BY_FAMILY:
            if frag in low:
                prior = verdict
                break

    if not fields:
        # Nothing was read. The prior is all there is, and it is labelled as a
        # prior rather than promoted to a reading.
        return {"wifi": prior, "evidence": "device family" if prior != WIFI_UNKNOWN
                else "nothing was read", "read_from_receiver": False,
                "driver_present": None, "interface_present": None,
                "physical_radio_present": None}

    ko = (fields.get("driver_ko") == "yes" or fields.get("driver_realtek") == "yes"
          or fields.get("driver_realtek_system") == "yes")
    wlan = fields.get("wlan0") == "yes"
    if wlan or ko:
        state, why = WIFI_PRESENT, ("the interface exists" if wlan
                                    else "the receiver carries the Wi-Fi driver")
    elif (fields.get("driver_ko")=="no" and fields.get("wlan0")=="no"
          and (fields.get("driver_realtek")=="no" or (device_name and "vrx_pro" not in str(device_name).lower()))
          and (fields.get("driver_realtek_system")=="no" or (device_name and "vrx_pro" not in str(device_name).lower()))):
        state, why = WIFI_ABSENT, "no Wi-Fi driver or wlan0 was observed by this probe"
    else:
        state, why = WIFI_UNKNOWN, "the driver/interface observation is incomplete"
    return {"wifi": state, "evidence": why, "read_from_receiver": True,
            "driver_present": ko, "interface_present": wlan,
            "family_prior": prior, "physical_radio_present": None}


NO_RADIO_MESSAGE = (
    "No supported Wi-Fi driver or wlan0 was observed on this receiver. "
    "The network readout remains available; physical radio presence is unverified.")
