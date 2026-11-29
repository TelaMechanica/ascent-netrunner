"""AP mode, built on the rootfs trace rather than on hope.

docs/NETRUNNER_WIFI_EVIDENCE_2026-10-07.md found the whole bring-up already on
the device and merely commented out of boot. Everything here composes those same
steps; nothing new is put on the receiver.

Two things these tests exist to hold in place. The operator's SSID and
passphrase must never be written into the vendor's own config file, and the AP's
address/DHCP pool, now operator-settable, must be validated together so a bad
subnet is refused rather than producing a server that leases nothing. Client mode
is implemented (shipped supplicant, proven 2026-10-10); what gates it is runtime
-- is the supplicant installed -- not a claim that it cannot work.
"""

import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host"))

import netrunner as nr  # noqa: E402

SSID = "Ascent Field"
PSK = "correct-horse-9"


# --------------------------------------------------------------------------- #
# The vendor's file is never touched
# --------------------------------------------------------------------------- #

def test_our_config_lives_in_tmp():
    """tmpfs, so a power cycle undoes everything this feature did -- which is
    the honest rollback story for a radio."""
    assert nr.AP_CONF.startswith("/tmp/")


def test_no_step_writes_the_vendor_config():
    """The shipped file has ssid=test with sample security. Editing it in place
    would persist the operator's credentials on the receiver with no obvious way
    back, and destroy the vendor's file to do it."""
    steps = nr.ap_enable_steps(ssid=SSID, passphrase=PSK) + nr.ap_disable_steps()
    for st in steps:
        cmd = st["command"]
        assert "/ar8030soc/wireless/hostapd.conf" not in cmd or "cat >" not in cmd
        assert "> /ar8030soc" not in cmd
        assert "rm -f /ar8030soc" not in cmd


def test_hostapd_is_run_with_our_config():
    steps = {s["step"]: s for s in nr.ap_enable_steps(ssid=SSID, passphrase=PSK)}
    assert nr.AP_CONF in steps["START_HOSTAPD"]["command"]


# --------------------------------------------------------------------------- #
# Credentials are validated where they enter
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("bad,code", [
    ("", "SSID_REQUIRED"),
    (None, "SSID_REQUIRED"),
    ("x" * 33, "SSID_TOO_LONG"),
    ("bad\nssid=evil", "SSID_INVALID"),
    ("bad\x00ssid", "SSID_INVALID"),
    (" leading", "SSID_INVALID"),
    ("trailing ", "SSID_INVALID"),
])
def test_an_ssid_that_could_become_a_directive_is_refused(bad, code):
    """It becomes a line in a config file. A newline would let an operator add
    arbitrary hostapd directives by typing them into the SSID box."""
    with pytest.raises(nr.NetrunnerError) as e:
        nr.validate_ssid(bad)
    assert e.value.code == code


def test_a_32_byte_ssid_is_accepted():
    assert nr.validate_ssid("x" * 32) == "x" * 32


@pytest.mark.parametrize("bad,code", [
    ("", "PASSPHRASE_REQUIRED"), (None, "PASSPHRASE_REQUIRED"),
    ("short12", "PASSPHRASE_LENGTH"), ("x" * 64, "PASSPHRASE_LENGTH"),
    ("has\nnewline!", "PASSPHRASE_INVALID"),
    ("café-passphrase", "PASSPHRASE_INVALID"),
])
def test_a_passphrase_outside_wpa2s_own_range_is_refused(bad, code):
    with pytest.raises(nr.NetrunnerError) as e:
        nr.validate_passphrase(bad)
    assert e.value.code == code


@pytest.mark.parametrize("ok", ["x" * 8, "x" * 63, PSK])
def test_ordinary_passphrases_are_accepted(ok):
    assert nr.validate_passphrase(ok) == ok


@pytest.mark.parametrize("bad", [14, 0, -1, 35, 999, "6", True, 2.4])
def test_an_invalid_channel_number_is_refused(bad):
    """A channel the radio refuses looks exactly like a failed bring-up."""
    with pytest.raises(nr.NetrunnerError) as e:
        nr.validate_channel(bad)
    assert e.value.code == "CHANNEL_UNSUPPORTED"


def test_the_default_channel_is_offered_when_none_is_given():
    assert nr.validate_channel(None) == nr.AP_DEFAULT_CHANNEL
    assert nr.AP_DEFAULT_CHANNEL in nr.AP_CHANNELS


# --------------------------------------------------------------------------- #
# The security the config actually asks for
# --------------------------------------------------------------------------- #

def test_it_is_wpa2_only():
    conf = nr.build_hostapd_conf(ssid=SSID, passphrase=PSK)
    assert "wpa=2" in conf
    assert "wpa=1" not in conf
    assert "wpa_key_mgmt=WPA-PSK" in conf
    assert "rsn_pairwise=CCMP" in conf


def test_there_is_no_tkip_and_no_shared_key():
    conf = nr.build_hostapd_conf(ssid=SSID, passphrase=PSK)
    assert "TKIP" not in conf
    assert "auth_algs=1" in conf          # open system only; shared key is broken


def test_an_open_access_point_cannot_be_asked_for():
    """An AP this application turns on carries the operator's link. A mode that
    protects nothing would be a trap, so there is no parameter for one."""
    import inspect
    sig = inspect.signature(nr.build_hostapd_conf)
    assert "passphrase" in sig.parameters
    assert sig.parameters["passphrase"].default is inspect.Parameter.empty
    for name in ("open", "security", "encryption", "wpa"):
        assert name not in sig.parameters


def test_the_sample_ssid_is_never_inherited():
    conf = nr.build_hostapd_conf(ssid=SSID, passphrase=PSK)
    assert "ssid=test" not in conf
    assert f"ssid={SSID}" in conf


def test_hidden_is_offered_and_defaults_to_visible():
    assert "ignore_broadcast_ssid=0" in nr.build_hostapd_conf(ssid=SSID, passphrase=PSK)
    assert "ignore_broadcast_ssid=1" in nr.build_hostapd_conf(
        ssid=SSID, passphrase=PSK, hidden=True)


# --------------------------------------------------------------------------- #
# Bring-up and tear-down
# --------------------------------------------------------------------------- #

def test_the_steps_are_named_so_a_failure_can_be_located():
    """"The module did not load" and "hostapd refused the config" are different
    problems with different fixes; one opaque command cannot tell them apart."""
    steps = nr.ap_enable_steps(ssid=SSID, passphrase=PSK)
    names = [s["step"] for s in steps]
    # STOP_CLIENT leads, added 2026-10-10: joining a network already stopped
    # the access point, but starting one did not stop the supplicant, so
    # CLIENT -> AP left the two fighting over wlan0.
    assert names == ["STOP_CLIENT", "STOP_AP", "POWER_RADIO", "LOAD_DRIVER", "INTERFACE_UP", "WRITE_CONFIG",
                     "WRITE_DHCP_CONFIG", "START_HOSTAPD", "START_DHCP", "VERIFY_AP", "VERIFY_DHCP"]
    for s in steps:
        assert s["describe"] and s["command"]


def test_the_radio_is_powered_before_the_driver_loads():
    steps = [s["step"] for s in nr.ap_enable_steps(ssid=SSID, passphrase=PSK)]
    assert steps.index("POWER_RADIO") < steps.index("LOAD_DRIVER")


def test_the_config_is_written_before_hostapd_starts():
    steps = [s["step"] for s in nr.ap_enable_steps(ssid=SSID, passphrase=PSK)]
    assert steps.index("WRITE_CONFIG") < steps.index("START_HOSTAPD")


def test_the_driver_load_is_idempotent():
    """Enabling twice must not insmod a module that is already loaded."""
    steps = {s["step"]: s for s in nr.ap_enable_steps(ssid=SSID, passphrase=PSK)}
    assert "if ! lsmod | grep -q aic8800_fdrv; then" in steps["LOAD_DRIVER"]["command"]


def test_disabling_powers_the_radio_down():
    """Killing hostapd is not disabling Wi-Fi. The driver was insmod'd and the
    radio is energised by a GPIO, so stopping at the daemons leaves the part
    that draws current still drawing it."""
    names = [s["step"] for s in nr.ap_disable_steps()]
    assert "UNLOAD_DRIVER" in names
    assert "POWER_DOWN_RADIO" in names
    assert names.index("STOP_HOSTAPD") < names.index("UNLOAD_DRIVER")
    assert names.index("UNLOAD_DRIVER") < names.index("POWER_DOWN_RADIO")


def test_disabling_removes_the_credentials_from_the_device():
    cmd = [s for s in nr.ap_disable_steps() if s["step"] == "CLEAN_CONFIG"][0]["command"]
    assert nr.AP_CONF in cmd and "rm -f" in cmd


def test_tear_down_tolerates_things_already_stopped():
    """Disabling a receiver that is already off must not report failure.

    Checked as a property of each command rather than by matching its tail:
    no `set -e`, and every call that can fail on an absent target is either
    swallowed or uses a forgiving form.
    """
    for st in nr.ap_disable_steps():
        cmd = st["command"]
        assert "set -e" not in cmd, f"{st['step']} aborts on the first failure"
        for fragile in ("killall", "rmmod"):
            if fragile in cmd:
                if st['step']=='UNLOAD_DRIVER':
                    result=subprocess.run(['sh','-c','lsmod(){ :; }; rmmod(){ return 1; }; '+cmd],capture_output=True,text=True,timeout=3)
                    assert result.returncode==0,result.stderr
                else:
                    assert "2>/dev/null" in cmd and "true" in cmd, \
                        f"{st['step']} does not tolerate {fragile} finding nothing"
        if "rm " in cmd:
            assert "rm -f" in cmd, f"{st['step']} fails on an absent file"


# --------------------------------------------------------------------------- #
# Status
# --------------------------------------------------------------------------- #

def test_status_is_read_only():
    cmd = nr.ap_status_command()
    for destructive in ("insmod", "rmmod", "killall", "cat >", "rm ", "ifconfig"):
        assert destructive not in cmd


def test_status_reports_what_the_device_said():
    st = nr.parse_ap_status("\n".join([
        f"{nr.OK_AP} hostapd=yes", f"{nr.OK_AP} ap_state=ENABLED", f"{nr.OK_AP} dhcp=yes", f"{nr.OK_AP} driver=yes",
        f"{nr.OK_AP} addr={nr.AP_ADDRESS}",
        f"{nr.OK_AP} ssid={SSID}", f"{nr.OK_AP} channel=11",
        f"{nr.OK_AP} clients=2", f"{nr.OK_AP} end=1"]))
    assert st["mode"] == nr.MODE_AP
    assert st["ssid"] == SSID and st["channel"] == 11 and st["clients"] == 2
    assert st["address"] == nr.AP_ADDRESS


def test_the_address_comes_from_the_device_not_from_running():
    """A running hostapd does not prove the interface carries the address.

    `address` used to be `AP_ADDRESS if running else None` -- a constant the
    document asserted because a daemon was up. The receiver is asked instead,
    so a bring-up that started hostapd but failed to address the interface
    reports no address rather than the one it was supposed to get.
    """
    st = nr.parse_ap_status("\n".join([
        f"{nr.OK_AP} hostapd=yes", f"{nr.OK_AP} ap_state=ENABLED", f"{nr.OK_AP} dhcp=yes",
        f"{nr.OK_AP} driver=yes", f"{nr.OK_AP} addr=", f"{nr.OK_AP} end=1"]))
    assert st["mode"] == nr.MODE_AP
    assert st["address"] is None


def test_an_unreadable_client_count_is_not_reported_as_zero():
    """hostapd_cli may be absent. Counting the lines of a command that does not
    exist gives 0, which is a lie that looks like a fact."""
    st = nr.parse_ap_status("\n".join([
        f"{nr.OK_AP} hostapd=yes", f"{nr.OK_AP} clients=unknown",
        f"{nr.OK_AP} end=1"]))
    assert st["clients"] is None


def test_the_probe_does_not_depend_on_pgrep():
    """MEASURED 2026-10-10: this BusyBox has no pgrep, and a missing command in
    $(...) yields an empty string -- which read back as "not running" on a
    receiver whose hostapd was logging AP-ENABLED."""
    assert "pgrep" not in nr.ap_status_command()
    assert "pidof" in nr.ap_status_command()


def test_a_stopped_access_point_reports_off_and_no_address():
    st = nr.parse_ap_status(f"{nr.OK_AP} hostapd=no\n{nr.OK_AP} end=1")
    assert st["mode"] == nr.MODE_OFF
    assert st["address"] is None


def test_an_unreadable_client_count_is_none_not_zero():
    """Zero clients and "we could not count" are different facts."""
    st = nr.parse_ap_status(f"{nr.OK_AP} hostapd=yes\n{nr.OK_AP} clients=\n")
    assert st["clients"] is None


def test_the_passphrase_is_never_read_back():
    """It is on the device because the operator put it there. Reading it into
    this host and then into a status document spreads it for no benefit."""
    assert "wpa_passphrase" not in nr.ap_status_command()
    st = nr.parse_ap_status(f"{nr.OK_AP} hostapd=yes\n{nr.OK_AP} end=1")
    assert "passphrase" not in st and "psk" not in st


# --------------------------------------------------------------------------- #
# Client mode is still not offered
# --------------------------------------------------------------------------- #

def test_client_mode_remains_unsupported_by_the_stock_image():
    assert nr.STACK["client"]["supported_by_stock_firmware"] is False
    assert "wpa_supplicant" in nr.STACK["client"]["missing"]


def test_joining_a_network_is_implemented_on_wlan0_only():
    """Client mode IS implemented now -- the shipped wpa_supplicant was proven on
    the MAX HF on 2026-10-10. The real functions exist, build a supplicant
    bring-up, and address wlan0 ONLY (never usb0/eth0, the lifeline and the video
    pseudowire)."""
    for fn in ("client_connect_steps", "client_disconnect_steps", "scan_command",
               "build_client_conf", "derive_psk"):
        assert hasattr(nr, fn), f"client mode is implemented; {fn} should exist"
    steps = nr.client_connect_steps(ssid="TAK-NET", passphrase=PSK)
    cmds = " ".join(s.get("command", "") for s in steps)
    assert "wpa_supplicant" in cmds, "the supplicant is what sets the SSID"
    assert "usb0" not in cmds and "eth0" not in cmds, \
        "client mode must touch wlan0 only -- never the lifeline or the pseudowire"


def test_no_command_this_module_builds_calls_a_missing_binary():
    """The real behavioural check: whatever the module would SEND to a receiver
    must not invoke a tool the image does not carry."""
    built = [st["command"] for st in
             nr.ap_enable_steps(ssid=SSID, passphrase=PSK) + nr.ap_disable_steps()]
    built.append(nr.ap_status_command())
    for cmd in built:
        for missing in nr.STACK["client"]["missing"]:
            if missing not in cmd:
                continue
            # KILLING a process that may not exist is not CALLING a missing
            # binary. `killall wpa_supplicant 2>/dev/null` is how the AP path
            # stops a client before taking the radio -- one radio cannot serve
            # a network and join one -- and it is correct whether or not the
            # supplicant is installed. (It now usually is: this application
            # ships one. STACK["client"]["missing"] describes the STOCK image,
            # which is still true and is why that list stays.)
            guarded = ("pidof " in cmd and missing in cmd and "/proc/$nr_pid/cmdline" in cmd
                       and "2>/dev/null" in cmd)
            assert guarded, f"a command calls {missing}, which may be absent"


# --------------------------------------------------------------------------- #
# The operator is told the consequences first
# --------------------------------------------------------------------------- #

def test_the_warnings_name_real_consequences():
    w = " ".join(nr.ap_warnings()).lower()
    assert "radio" in w and "current" in w
    assert "192.168.0" in w and "collide" in w
    assert "power cycle" in w


# --------------------------------------------------------------------------- #
# The AP address and DHCP pool are operator-settable, validated together
# --------------------------------------------------------------------------- #

def test_the_defaults_are_the_vendor_pool():
    """Setting nothing serves exactly what AP mode always served."""
    n = nr.default_ap_net()
    assert n == {"address": "192.168.0.1", "netmask": "255.255.255.0",
                 "dhcp_start": "192.168.0.20", "dhcp_end": "192.168.0.254"}
    conf = nr.build_udhcpd_conf()
    assert "start 192.168.0.20" in conf and "end 192.168.0.254" in conf
    assert "opt router 192.168.0.1" in conf


def test_a_custom_subnet_is_served_and_bound():
    """A different subnet appears in the DHCP config and in the interface bring-up."""
    conf = nr.build_udhcpd_conf(address="10.10.0.1", netmask="255.255.255.0",
                                dhcp_start="10.10.0.100", dhcp_end="10.10.0.200")
    assert "start 10.10.0.100" in conf and "end 10.10.0.200" in conf
    assert "opt router 10.10.0.1" in conf
    up = [s for s in nr.ap_enable_steps(ssid=SSID, passphrase=PSK,
                                        ap_address="10.10.0.1",
                                        dhcp_start="10.10.0.100",
                                        dhcp_end="10.10.0.200")
          if s["step"] == "INTERFACE_UP"][0]
    assert "10.10.0.1" in up["command"]


@pytest.mark.parametrize("kw,code", [
    # a pool end outside the AP's subnet
    (dict(address="192.168.0.1", dhcp_start="192.168.0.20",
          dhcp_end="192.168.5.254"), "DHCP_RANGE_OUT_OF_SUBNET"),
    # start after end
    (dict(address="192.168.0.1", dhcp_start="192.168.0.200",
          dhcp_end="192.168.0.50"), "DHCP_RANGE_EMPTY"),
    # the AP's own address sits inside the pool it hands out
    (dict(address="192.168.0.100", dhcp_start="192.168.0.20",
          dhcp_end="192.168.0.254"), "AP_ADDRESS_IN_POOL"),
    # not an address at all
    (dict(address="not-an-ip"), "AP_ADDRESS_INVALID"),
    # not a netmask
    (dict(address="192.168.0.1", netmask="999.0.0.0"), "AP_NETMASK_INVALID"),
    # not an address pair
    (dict(address="192.168.0.1", dhcp_start="nope", dhcp_end="192.168.0.254"),
     "DHCP_RANGE_INVALID"),
])
def test_a_broken_ap_network_is_refused_with_a_reason(kw, code):
    with pytest.raises(nr.NetrunnerError) as e:
        nr.validate_ap_network(**kw)
    assert e.value.code == code


def test_the_ap_network_touches_wlan0_only():
    """Lifeline: a custom AP subnet never names usb0 or eth0."""
    steps = nr.ap_enable_steps(ssid=SSID, passphrase=PSK, ap_address="10.0.0.1",
                               dhcp_start="10.0.0.50", dhcp_end="10.0.0.90")
    cmds = " ".join(s.get("command", "") for s in steps)
    assert "usb0" not in cmds and "eth0" not in cmds
    assert nr.MANAGED_INTERFACE == "wlan0"


def test_the_document_exposes_the_default_ap_network_for_prefill():
    assert nr.document()["ap_net"] == nr.default_ap_net()


# Station addresses are built from octets (never a literal device address in
# source) in the locally-administered 02:00:... documentation range.
_STA = lambda n: ":".join(["02", "00", "00", "00", "00", format(n, "02x")])
_TWO_STATIONS = _STA(1) + "\nauth=1\n" + _STA(2) + "\n"


@pytest.mark.parametrize('exit_code,reply,expected',[(1,'',None),(0,'FAIL\n',None),(0,'',0),(0,_TWO_STATIONS,2)])
def test_station_query_failure_is_unknown_not_zero(tmp_path,exit_code,reply,expected):
    import os,subprocess,shlex
    cli=tmp_path/'hostapd_cli'
    cli.write_text('#!/bin/sh\nprintf %s '+shlex.quote(reply)+'\nexit '+str(exit_code)+'\n')
    cli.chmod(0o755)
    env={**os.environ,'PATH':str(tmp_path)+os.pathsep+os.environ['PATH']}
    result=subprocess.run(['sh','-c',nr.ap_status_command()],env=env,capture_output=True,text=True,timeout=5)
    assert result.returncode==0
    assert nr.parse_ap_status(result.stdout)['clients']==expected
    assert '-p /tmp/var/run/hostapd -i wlan0 all_sta' in nr.ap_status_command()


def test_hostapd_process_alone_does_not_prove_ap_enabled():
    st=nr.parse_ap_status(f"{nr.OK_AP} hostapd=yes\n{nr.OK_AP} end=1")
    assert st['mode']==nr.MODE_UNKNOWN
    assert st['width_mhz']is None


def test_actual_width_is_reported_separately_from_stock_request():
    st=nr.parse_ap_status(f"{nr.OK_AP} hostapd=yes\n{nr.OK_AP} ap_state=ENABLED\n{nr.OK_AP} secondary_channel=0\n{nr.OK_AP} end=1")
    assert st['mode']==nr.MODE_AP and st['width_mhz']==20


def test_partial_status_cannot_claim_off():
    assert nr.parse_ap_status('')['mode']==nr.MODE_UNKNOWN
