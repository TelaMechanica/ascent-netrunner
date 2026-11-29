"""NETRUNNER -- the VRX's NICs and the Wi-Fi radio's mode.

Two jobs: an access point so a phone or laptop can use LIVE wirelessly, and a
client mode so the receiver joins a MANET radio's access point and takes CoT
multicast on a second NIC.

Reading is real. Changing the mode is refused, for a named and specific reason:
no MAX VRX root filesystem is held, so no start script, configuration path or
supplicant invocation can be named, and guessing on a unit with no UART and no
recovery console is how a receiver stops coming back.
"""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))

import netrunner as N      # noqa: E402


IFACES = """1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536
2: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500
3: usb0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500
4: wlan0: <BROADCAST,MULTICAST> mtu 1500
"""


def wifi(up=False, hostapd=0):
    head = ("wlan0  Link encap:Ethernet\n          UP BROADCAST RUNNING MULTICAST\n"
            if up else "")
    return f"{head}---\n{hostapd}\n"


# --------------------------------------------------------------------------- #
# Observation never invents a state
# --------------------------------------------------------------------------- #

def test_an_unread_radio_is_unknown_not_off():
    """Firmware containing an access-point stack is not evidence that Wi-Fi is
    running, and a read that did not happen is not a reading of 'down'."""
    o = N.observe()
    assert o["mode"] == N.MODE_UNKNOWN
    assert o["observed"] is False
    assert o["wlan0_up"] is None


def test_a_down_radio_reads_off():
    o = N.observe(interfaces_text=IFACES, wifi_text=wifi(up=False))
    assert o["mode"] == N.MODE_OFF
    assert o["observed"] is True


def test_hostapd_running_reads_as_an_access_point():
    o = N.observe(interfaces_text=IFACES, wifi_text=wifi(up=True, hostapd=1))
    assert o["mode"] == N.MODE_AP


def test_a_radio_up_with_no_daemon_is_unknown_not_a_mode():
    """Something brought it up that this application does not model. Picking a
    mode there would be inventing one."""
    o = N.observe(interfaces_text=IFACES, wifi_text=wifi(up=True, hostapd=0))
    assert o["mode"] == N.MODE_UNKNOWN


def test_the_interfaces_are_named_and_their_roles_explained():
    o = N.observe(interfaces_text=IFACES, wifi_text=wifi())
    names = [i["name"] for i in o["interfaces"]]
    assert {"eth0", "usb0", "wlan0"} <= set(names)
    managed = [i["name"] for i in o["interfaces"] if i["managed"]]
    assert managed == ["wlan0"], "NETRUNNER must manage the radio and nothing else"


def test_it_never_manages_the_link_it_is_talking_over():
    """eth0 carries the video pseudowire and usb0 is this application's own link.
    Reconfiguring either from here would cut the operator off from the thing
    doing the reconfiguring."""
    assert N.MANAGED_INTERFACE == "wlan0"
    for name in ("eth0", "usb0"):
        assert N.INTERFACE_ROLES[name]["managed_by_netrunner"] is False


# --------------------------------------------------------------------------- #
# The write path is closed, and says why
# --------------------------------------------------------------------------- #

def test_the_registry_only_holds_targets_proven_on_hardware():
    """Named targets only. An unnamed device gets no controls."""
    for (name, _fw) in N.MODE_COMMANDS:
        assert isinstance(name, str) and name, "a key names a cmd-60 identity"
    d = N.document()
    assert d["mode_change_available"] is False


def test_every_mode_change_is_refused_today():
    obs = N.observe(interfaces_text=IFACES, wifi_text=wifi(up=False))
    for mode in N.REQUESTABLE:
        p = N.plan_mode_change(requested=mode, observed=obs,
                               network={"ssid": "MESH-1"},
                               device_name="Ascent_VRX_max_WF", firmware="19.2.14")
        assert p["allowed"] is False
        assert p["blocked"] in (N.BLOCKED_NO_TARGET, N.BLOCKED_ALREADY)


def test_an_unknown_current_mode_blocks_the_change():
    p = N.plan_mode_change(requested=N.MODE_AP, observed={"mode": N.MODE_UNKNOWN})
    assert p["blocked"] == N.BLOCKED_UNKNOWN_STATE


def test_client_mode_needs_a_network_to_join():
    obs = {"mode": N.MODE_OFF}
    p = N.plan_mode_change(requested=N.MODE_CLIENT, observed=obs, network=None)
    assert p["blocked"] == N.BLOCKED_NO_CREDENTIALS


def test_it_refuses_to_cut_the_live_session_it_is_running_over():
    """Dropping the operator mid-flight with no obvious explanation is worse than
    refusing, so it is refused by name."""
    obs = {"mode": N.MODE_AP}
    p = N.plan_mode_change(requested=N.MODE_OFF, observed=obs,
                           live_transport="wlan0")
    assert p["blocked"] == N.BLOCKED_WOULD_CUT_LINK
    # over USB the same change is not blocked for that reason
    p2 = N.plan_mode_change(requested=N.MODE_OFF, observed=obs, live_transport="usb0")
    assert p2["blocked"] != N.BLOCKED_WOULD_CUT_LINK


def test_unknown_is_an_observation_and_never_a_request():
    assert N.MODE_UNKNOWN not in N.REQUESTABLE
    p = N.plan_mode_change(requested=N.MODE_UNKNOWN, observed={"mode": N.MODE_OFF})
    assert p["blocked"] == N.BLOCKED_BAD_MODE


def test_registering_a_target_is_what_would_open_it(monkeypatch):
    """MUTATION CONTROL: the refusal is the registry, not a hardcoded no."""
    monkeypatch.setattr(N, "MODE_COMMANDS",
                        {("Ascent_VRX_max_WF", "19.2.14"):
                         {"modes": (N.MODE_AP, N.MODE_OFF)}})
    obs = {"mode": N.MODE_OFF}
    p = N.plan_mode_change(requested=N.MODE_AP, observed=obs,
                           device_name="Ascent_VRX_max_WF", firmware="19.2.14")
    assert p["allowed"] is True
    assert p["effects"], "an allowed change must say what it will do"
    # An exact (name, firmware) key does NOT imply the device-wide key, so a
    # different firmware on a device with no device-wide entry still refuses.
    p2 = N.plan_mode_change(requested=N.MODE_AP, observed=obs,
                            device_name="Ascent_VRX_max_WF", firmware="19.2.15")
    assert p2["blocked"] == N.BLOCKED_NO_TARGET


def test_an_unregistered_receiver_still_refuses():
    """The gate did not become a formality when the first target was proven."""
    p = N.plan_mode_change(requested=N.MODE_AP, observed={"mode": N.MODE_OFF},
                           device_name="Ascent_VRX_max_WF", firmware="19.2.14")
    assert p["allowed"] is False
    assert p["blocked"] == N.BLOCKED_NO_TARGET


def test_client_is_offered_on_the_proven_receiver():
    """Client mode was proven on the MAX HF on 2026-10-10 (shipped wpa_supplicant
    ran, listed nl80211 and scanned), so the planner allows it once a network is
    named. The runtime still gates on the supplicant being INSTALLED on the box
    -- that is client_mode_status / netrunner_client_connect, not this pure
    planner -- so "the model can do it" and "it is ready now" stay separate.
    """
    p = N.plan_mode_change(requested=N.MODE_CLIENT, observed={"mode": N.MODE_OFF},
                           device_name="Ascent_VRX_max_HF",
                           network={"ssid": "TAK-NET"})
    assert p["allowed"] is True
    assert p["to"] == N.MODE_CLIENT
    assert p["effects"], "an allowed change must say what it will do"
    assert N.MODE_CLIENT in N.mode_commands_for("Ascent_VRX_max_HF", None)["modes"]


def test_client_mode_availability_is_a_runtime_fact_not_a_policy():
    """It needs the radio AND the installed supplicant; unknown reads as 'not
    read', never a false 'cannot'."""
    assert N.client_mode_status(wifi_present=True, tools_installed=True)["available"] is True
    assert N.client_mode_status(wifi_present=True, tools_installed=False)["available"] is False
    assert N.client_mode_status(wifi_present=False)["available"] is False
    unread = N.client_mode_status()
    assert unread["available"] is False and "not been read" in unread["reason"]


def test_the_proven_receiver_is_allowed_ap():
    p = N.plan_mode_change(requested=N.MODE_AP, observed={"mode": N.MODE_OFF},
                           device_name="Ascent_VRX_max_HF")
    assert p["allowed"] is True


# --------------------------------------------------------------------------- #
# Two sources of the same players
# --------------------------------------------------------------------------- #

def test_direct_reception_and_pc_forwarding_refresh_the_same_uid():
    """Both receive paths may be active; full-UID refresh prevents duplicate contacts."""
    r = N.cot_source_policy(vrx_mode=N.MODE_CLIENT, vrx_joins_multicast=True,
                            pc_forwarding=True)
    assert r["source"] == N.BOTH_ACTIVE
    assert "same contact" in r["message"]


def test_todays_answer_is_the_pc_forward():
    """If direct membership is not observed, an active PC forward is a separate path."""
    r = N.cot_source_policy(vrx_mode=N.MODE_CLIENT, vrx_joins_multicast=False,
                            pc_forwarding=True)
    assert r["source"] == N.FORWARD_FROM_PC


def test_joining_a_network_is_not_receiving_multicast():
    """Client mode with no join is still the forward, not the direct path. These
    are two different things and the policy must not treat one as the other."""
    assert N.cot_source_policy(vrx_mode=N.MODE_CLIENT, vrx_joins_multicast=False,
                               pc_forwarding=False)["source"] == N.NO_COT_SOURCE


# --------------------------------------------------------------------------- #
# Secrets and operator language
# --------------------------------------------------------------------------- #

def test_no_credential_is_stored_or_returned():
    """A client-mode passphrase is a secret. It must not be echoed into a plan, a
    document, or anything a log could pick up."""
    obs = {"mode": N.MODE_OFF}
    p = N.plan_mode_change(requested=N.MODE_CLIENT, observed=obs,
                           network={"ssid": "MESH-1", "psk": "hunter2-correct-horse"})
    blob = repr(p) + repr(N.document(observed=N.observe()))
    assert "hunter2" not in blob
    assert "psk" not in blob.lower()


def test_the_module_never_stores_a_passphrase():
    """RE-AIMED, 2026-10-09, and deliberately made stronger.

    This asserted that the word "passphrase" did not appear in netrunner's CODE
    at all. That was right while the module only observed and planned. AP mode
    cannot exist without handling one -- WPA2 has no configuration without a
    passphrase -- so the old form would have forced either no AP mode or an open
    access point, and an open AP carrying the operator's link is a trap.

    So the property being protected is now stated directly instead of by proxy:
    the passphrase is never written to host disk, never logged, and never
    returned in anything a caller might render or persist. Those are the things
    that could actually leak it; the identifier never could.
    """
    import ast
    import inspect
    src = (ROOT / "host" / "netrunner.py").read_text(encoding="utf-8")
    tree = ast.parse(src)

    # 1. Nothing in this module opens a file for writing, or logs.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = (node.func.id if isinstance(node.func, ast.Name)
                    else getattr(node.func, "attr", ""))
            assert name not in ("open", "write_text", "write_bytes"), \
                "netrunner writes to host disk"
            assert name not in ("print", "debug", "info", "warning", "error"), \
                "netrunner logs"

    # 2. No module-level state that could accumulate one.
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    assert "pass" not in tgt.id.lower(), \
                        f"module-level {tgt.id} could hold a secret"

    # 3. The status document does not carry it back, whatever the device says.
    st = N.parse_ap_status("\n".join([
        f"{N.OK_AP} hostapd=yes",
        f"{N.OK_AP} wpa_passphrase=hunter2-the-secret",
        f"{N.OK_AP} end=1"]))
    blob = repr(st).lower()
    assert "hunter2" not in blob
    assert "passphrase" not in blob and "psk" not in blob

    # 4. And the read command never asks for it.
    assert "passphrase" not in N.ap_status_command()


def test_operator_text_carries_no_protocol_vocabulary():
    blob = " ".join([*N.MODE_PURPOSE.values(), N.UNAVAILABLE_BODY,
                     *(e for m in N.REQUESTABLE for e in N._effects(m))]).lower()
    for word in ("hostapd", "wpa_supplicant", "udhcpd", "wlan0", "ssh",
                 "ip_add_membership", "multicast group"):
        assert word not in blob, f"operator text says {word!r}"


def test_each_mode_explains_what_it_is_for():
    for m in N.REQUESTABLE:
        assert N.MODE_PURPOSE[m] and len(N.MODE_PURPOSE[m]) > 30
    assert "LIVE" in N.MODE_PURPOSE[N.MODE_AP]
    assert "join" in N.MODE_PURPOSE[N.MODE_CLIENT]


def test_this_module_contacts_nothing():
    import tokenize
    out = []
    with open(ROOT / "host" / "netrunner.py", "rb") as fh:
        for tok in tokenize.tokenize(fh.readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING):
                continue
            out.append(tok.string)
    code = " ".join(out)
    for word in ("socket", "subprocess", "urllib", "http", "os.system"):
        assert word not in code, f"netrunner uses {word}"


# --------------------------------------------------------------------------- #
# What the 19.2.14 rootfs trace established
# --------------------------------------------------------------------------- #

def test_ap_and_client_are_recorded_as_being_in_different_states():
    """The main thing to know about this feature. AP needs nothing added to the
    receiver; client mode needs a binary shipped onto it. Collapsing the two
    would let a UI offer them as if they were the same switch."""
    assert N.STACK["ap"]["supported_by_stock_firmware"] is True
    assert N.STACK["ap"]["needs_binary_added"] is False
    assert N.STACK["client"]["supported_by_stock_firmware"] is False
    assert N.STACK["client"]["needs_binary_added"] is True


def test_the_missing_client_tooling_is_named():
    """Not 'client mode is hard' -- the exact absent binaries, so the decision to
    ship one is made on facts."""
    missing = N.STACK["client"]["missing"]
    for tool in ("wpa_supplicant", "iw", "iwconfig"):
        assert tool in missing


def test_the_ap_path_is_recorded_exactly():
    ap = N.STACK["ap"]
    assert ap["start_script"] == "/ar8030soc/wireless/start_wifi.sh"
    assert ap["address"] == "192.168.0.1"
    assert ap["powers_radio_via_gpio"] == 22


def test_every_registered_entry_was_earned_on_hardware():
    """The registry is no longer empty, and the bar for an entry has not moved.

    It opened on 2026-10-10 when the full cycle ran on a MAX HF: the disable
    steps tore the vendor AP down and ap_enable_steps brought it back up under
    this application's own hostapd config. Every entry must carry that
    provenance, so a future one cannot be added by reading a filesystem.
    """
    assert N.MODE_COMMANDS, "the proven target is registered"
    for key, entry in N.MODE_COMMANDS.items():
        assert entry.get("proven_on"), f"{key} must say when it was proven"
        assert entry.get("proven_by"), f"{key} must say how it was proven"
        for m in entry["modes"]:
            assert m in N.REQUESTABLE, f"{key}: {m!r} is not a requestable mode"
    # The sample SSID is still never inherited -- the config is built, not read.
    assert N.STACK["ap"]["shipped_ssid_is_a_sample"] is True
    conf = N.build_hostapd_conf(ssid="X", passphrase="12345678")
    assert "caddx" not in conf and "ssid=test" not in conf


def test_no_device_still_means_no_mode_change():
    """document() with no device named must not inherit the proven target."""
    assert N.document()["mode_change_available"] is False


# --------------------------------------------------------------------------- #
# Getting position reports off the phone and into MAPSTER
# --------------------------------------------------------------------------- #

def test_the_multicast_path_is_refused_with_the_measured_reason():
    """ATAK's DEFAULT is multicast, so "it does not work" needs a reason.

    Measured on the MAX HF: no socat, python, perl, nc or tcpdump, and the
    BusyBox on this image has no nc applet. The refusal must name that, because
    the remedy is a cross-compiled binary and no amount of configuring helps.
    """
    o = N.cot_path_options(wifi_mode=N.MODE_AP, ip_forward=True,
                           pc_address="192.168.0.50")
    mc = [x for x in o["options"]
          if x["path"] == N.COT_PATH_MULTICAST_ON_RECEIVER][0]
    assert mc["available"] is False, "not available on any input"
    assert "multicast group" in mc["why_not"]
    for tool in ("socat", "nc"):
        assert tool in mc["missing"]


def test_the_unicast_path_opens_once_its_three_conditions_hold():
    ready = N.cot_path_options(wifi_mode=N.MODE_AP, ip_forward=True,
                               pc_address="192.168.0.50")
    uni = [x for x in ready["options"]
           if x["path"] == N.COT_PATH_UNICAST_VIA_RECEIVER][0]
    assert uni["available"] is True
    assert uni["needs"] == []
    assert "192.168.0.50:6969" in uni["configure_atak"]
    # and it is the one recommended, since it is the one that can work
    assert ready["recommended"] == N.COT_PATH_UNICAST_VIA_RECEIVER


def test_each_missing_condition_is_named_separately():
    """A single "not ready" cannot be acted on. Each gap is its own sentence."""
    o = N.cot_path_options(wifi_mode=N.MODE_OFF, ip_forward=None,
                           pc_address=None)
    uni = [x for x in o["options"]
           if x["path"] == N.COT_PATH_UNICAST_VIA_RECEIVER][0]
    assert len(uni["needs"]) == 3
    assert uni["available"] is False


def test_forwarding_that_could_not_be_read_is_not_reported_as_off():
    """None is "not read". Treating it as off would claim a fact about the
    receiver that nothing established."""
    assert N.parse_ip_forward("") is None
    assert N.parse_ip_forward("cat: not found") is None
    assert N.parse_ip_forward("ASCENT_FWD=1") is True
    assert N.parse_ip_forward("0") is False


def test_enabling_forwarding_writes_nothing_persistent():
    """The user's standing rule: no boot config, no persistent storage, without
    explicit approval. This writes a /proc node and nothing else."""
    cmd = N.ip_forward_enable_command()
    assert "/proc/sys/net/ipv4/ip_forward" in cmd
    for persistent in ("sysctl.conf", "/etc/", "init.d", "/usrdata", "run.sh"):
        assert persistent not in cmd


def test_ap_direct_cot_needs_no_pc_forwarder():
    assert N.cot_source_policy(vrx_mode=N.MODE_AP,vrx_joins_multicast=True,pc_forwarding=False)['source']==N.RECEIVE_ON_VRX
