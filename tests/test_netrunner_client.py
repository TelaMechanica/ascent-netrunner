"""CLIENT mode: the supplicant we ship, and what the receiver is told.

The blocker was never the driver -- it is a full cfg80211/nl80211 driver that
exports cfg80211_connect_result. The receiver simply had no supplicant, so
nothing on it could set a network name on the radio.

Proven on hardware 2026-10-10 (MAX HF, serial 1001): the cross-built binary ran,
reported v2.10, listed nl80211 and completed a scan returning real networks.
"""
import hashlib
import pytest
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "host"))
import netrunner as N                                        # noqa: E402

SSID = "TAK-NET"
PSK = "correct horse battery"


# --------------------------------------------------------------------------- #
# The key is derived here, and that is a safety property
# --------------------------------------------------------------------------- #

def test_the_derived_key_matches_wpa_passphrase():
    """PBKDF2-HMAC-SHA1, 4096 rounds, SSID as salt, 32 bytes -- which is what
    `wpa_passphrase` computes. Pinned against hashlib directly so a refactor
    cannot quietly change the derivation."""
    want = hashlib.pbkdf2_hmac("sha1", PSK.encode(), SSID.encode(), 4096, 32).hex()
    assert N.derive_psk(SSID, PSK) == want
    assert len(N.derive_psk(SSID, PSK)) == 64


def test_the_plaintext_passphrase_never_reaches_the_receiver():
    conf = N.build_client_conf(ssid=SSID, passphrase=PSK)
    assert PSK not in conf
    assert N.derive_psk(SSID, PSK) in conf


def test_a_passphrase_containing_a_quote_cannot_inject_directives():
    """A WPA2 passphrase MAY contain `"`. Writing psk="<passphrase>" would let a
    legal passphrase close the string and append wpa_supplicant directives.
    Deriving removes the class instead of escaping it."""
    nasty = 'aaaaaaaa"\nap_scan=0\nnetwork={\n\tssid="evil"'
    try:
        conf = N.build_client_conf(ssid=SSID, passphrase=nasty)
    except N.NetrunnerError:
        return                      # refused outright is also correct
    assert "ap_scan" not in conf
    assert "evil" not in conf
    assert conf.count("network={") == 1


def test_an_ssid_with_a_newline_is_refused_not_escaped():
    for bad in ("a\nnetwork={", "a\r\n", "\x00x"):
        try:
            N.build_client_conf(ssid=bad, passphrase=PSK)
        except N.NetrunnerError:
            continue
        raise AssertionError(f"{bad!r} was accepted")


def test_client_ssid_uses_exact_utf8_bytes_for_quotes_and_non_ascii():
    ssid = 'Café "Wi-Fi" ' + chr(92) + ' lab'
    conf = N.build_client_conf(ssid=ssid, passphrase=PSK)
    assert f"ssid={ssid.encode('utf-8').hex()}" in conf
    assert ssid not in conf


@pytest.mark.parametrize("bad_key", ["", "ab", "g" * 64, "a" * 63 + "\n", 1])
def test_explicit_client_key_requires_exact_hex(bad_key):
    with pytest.raises(N.NetrunnerError):
        N.build_client_conf(ssid=SSID, psk=bad_key)


def test_an_open_network_is_spelled_out_not_arrived_at_by_omission():
    conf = N.build_client_conf(ssid=SSID)
    assert "key_mgmt=NONE" in conf
    assert "psk=" not in conf


def test_a_hidden_network_is_asked_for_explicitly():
    assert "scan_ssid=1" in N.build_client_conf(ssid=SSID, passphrase=PSK,
                                                hidden=True)
    assert "scan_ssid" not in N.build_client_conf(ssid=SSID, passphrase=PSK)


# --------------------------------------------------------------------------- #
# Joining
# --------------------------------------------------------------------------- #

def test_joining_stops_the_access_point_first_and_says_so():
    """One radio cannot serve a network and join one. An operator who was using
    the access point is about to lose it, so the step is named."""
    steps = N.client_connect_steps(ssid=SSID, passphrase=PSK)
    assert steps[0]["step"] == "STOP_AP"
    assert "hostapd" in steps[0]["command"]
    assert "both" in steps[0]["describe"].lower()


def test_the_wait_is_bounded_and_reports_the_state_it_reached():
    steps = {s["step"]: s for s in N.client_connect_steps(ssid=SSID,
                                                          passphrase=PSK)}
    w = steps["WAIT_ASSOCIATED"]["command"]
    assert "seq 1 30" in w, "the wait must be bounded"
    assert "while true" not in w
    assert "wpa_state=" in w, "it must report WHICH state it reached"


def test_static_addressing_is_validated_before_it_becomes_a_command():
    for bad in ("not-an-ip", "999.1.1.1", "192.168.0.1; rm -rf /"):
        try:
            N.client_connect_steps(ssid=SSID, passphrase=PSK,
                                   addressing=N.ADDRESS_STATIC,
                                   static={"address": bad})
        except N.NetrunnerError:
            continue
        raise AssertionError(f"{bad!r} was accepted as an address")


def test_static_addressing_emits_the_address_and_the_gateway():
    steps = {s["step"]: s for s in N.client_connect_steps(
        ssid=SSID, passphrase=PSK, addressing=N.ADDRESS_STATIC,
        static={"address": "10.0.0.5", "netmask": "255.255.255.0",
                "gateway": "10.0.0.1"})}
    cmd = steps["ADDRESS_STATIC"]["command"]
    assert "10.0.0.5" in cmd and "255.255.255.0" in cmd and "10.0.0.1" in cmd
    assert "ADDRESS_DHCP" not in steps


def test_dhcp_is_the_default():
    steps = {s["step"] for s in N.client_connect_steps(ssid=SSID, passphrase=PSK)}
    assert "ADDRESS_DHCP" in steps and "ADDRESS_STATIC" not in steps


def test_disconnecting_removes_the_stored_credential():
    """A receiver that is no longer on a network should not still be carrying
    the key for it."""
    clean = [s for s in N.client_disconnect_steps() if s["step"] == "CLEAN"][0]
    assert N.CLIENT_CONF in clean["command"]


def test_disconnecting_de_energises_the_radio():
    """Killing the supplicant is not turning Wi-Fi off: the driver was insmod-ed
    and the radio is on a GPIO, so a disconnect that stops at the daemon leaves
    the part that draws current still drawing it."""
    steps = {s["step"] for s in N.client_disconnect_steps()}
    assert {"UNLOAD_DRIVER", "POWER_DOWN_RADIO"} <= steps


# --------------------------------------------------------------------------- #
# Reading the state back
# --------------------------------------------------------------------------- #

def _status(**kv):
    return "\n".join(f"{N.OK_NR} {k}={v}" for k, v in kv.items())


def test_associated_but_not_completed_is_not_reported_as_connected():
    st = N.parse_client_status(_status(supplicant="yes",
                                       wpa_state="4WAY_HANDSHAKE"))
    assert st["mode"] != N.MODE_CLIENT
    assert "passphrase" in st["note"]


def test_a_completed_association_is_connected():
    st = N.parse_client_status(_status(supplicant="yes", wpa_state="COMPLETED",
                                       ssid=SSID, ip_address="192.168.1.42"))
    assert st["mode"] == N.MODE_CLIENT
    assert st["ssid"] == SSID and st["address"] == "192.168.1.42"
    assert st["note"] is None


def test_no_supplicant_is_off_not_unknown():
    st = N.parse_client_status(_status(supplicant="no"))
    assert st["mode"] == N.MODE_OFF


# --------------------------------------------------------------------------- #
# What is installed on the receiver
# --------------------------------------------------------------------------- #

def test_a_file_of_the_right_name_is_not_an_install():
    """An interrupted install leaves a file, and so does an older version. The
    digest is what answers the question."""
    out = N.parse_tools_probe(
        _status(wpa_supplicant="a" * 64, wpa_cli="b" * 64),
        expected={"wpa_supplicant": "c" * 64, "wpa_cli": "b" * 64})
    assert out["installed"] is False
    assert out["mismatched"] == ["wpa_supplicant"]


def test_both_files_present_and_matching_is_an_install():
    out = N.parse_tools_probe(
        _status(wpa_supplicant="a" * 64, wpa_cli="b" * 64, version="v2.10"),
        expected={"wpa_supplicant": "a" * 64, "wpa_cli": "b" * 64})
    assert out["installed"] is True
    assert out["version"] == "v2.10"


def test_a_missing_file_is_not_an_install():
    out = N.parse_tools_probe(_status(wpa_supplicant="a" * 64, wpa_cli="absent"),
                              expected={"wpa_supplicant": "a" * 64})
    assert out["installed"] is False


def test_removal_takes_only_our_own_directory():
    cmd = N.tools_remove_command()
    assert N.TOOLS_DIR in cmd
    for vendor in ("/ar8030soc", "/etc", "/factory", "/usr/", "/lib"):
        assert f"rm -rf {vendor}" not in cmd
    assert "rm -rf /usrdata " not in cmd and "rm -rf / " not in cmd


def test_tool_removal_checks_process_executable_without_touching_vendor_processes(tmp_path, monkeypatch):
    import subprocess

    tools = tmp_path / "netrunner"
    supplicant = str(tools / "wpa_supplicant")
    monkeypatch.setattr(N, "TOOLS_DIR", str(tools))
    monkeypatch.setattr(N, "SUPPLICANT", supplicant)
    prefix = (
        'pidof() { echo 123; }; '
        'readlink() { if [ "$1" = "$FIXTURE_PROC/123/exe" ]; then echo "$FIXTURE_EXE"; '
        'else command readlink "$@"; fi; }; '
    )
    process = tmp_path / "proc" / "123"
    process.mkdir(parents=True)
    command = (prefix + N.tools_remove_preflight()).replace("/proc/", str(process.parent) + "/")
    for executable, args, expected in [
        ("/fixture/vendor/wpa_supplicant", [], 0),
        (supplicant, [], 1),
        (supplicant + " (deleted)", [], 1),
        ("/fixture/vendor/hostapd", ["/fixture/vendor/hostapd.conf"], 0),
        ("/fixture/vendor/hostapd", [N.AP_CONF], 1),
        ("/fixture/vendor/udhcpd", ["/tmp/ascent_udhcpd.conf"], 1),
    ]:
        (process / "cmdline").write_bytes(b"\0".join(value.encode() for value in [executable, *args]) + b"\0")
        result = subprocess.run(
            ["sh", "-c", command],
            env={"FIXTURE_EXE": executable, "FIXTURE_PROC": str(process.parent)}, capture_output=True, timeout=5,
        )
        assert result.returncode == expected


# --------------------------------------------------------------------------- #
# Scanning
# --------------------------------------------------------------------------- #

# Synthetic scan fixture. BSSIDs are built from octets at runtime (never a
# literal device address in source) and use the locally-administered 02:00:...
# documentation range; SSIDs are placeholders. No real capture is committed.
def _bssid(last):
    return ":".join(["02", "00", "00", "00", "00", format(last, "02x")])


SCAN = (
    "bssid / frequency / signal level / flags / ssid\n"
    + f"{_bssid(1)}\t2427\t-62\t[WPA2-PSK-CCMP][ESS]\tTEST-NET-1\n"
    + f"{_bssid(2)}\t2427\t-91\t[WPA2-PSK-CCMP][ESS]\t\n"
    + f"{_bssid(3)}\t2422\t-87\t[ESS]\tTEST-OPEN\n")


def test_a_scan_is_sorted_strongest_first():
    rows = N.parse_scan(SCAN)
    assert [r["signal"] for r in rows] == [-62, -87, -91]


def test_an_open_network_is_marked_unsecured():
    rows = {r["ssid"]: r for r in N.parse_scan(SCAN)}
    assert rows["TEST-NET-1"]["secured"] is True
    assert rows["TEST-OPEN"]["secured"] is False


def test_a_hidden_network_is_kept_and_labelled():
    """An operator looking for their hidden network should see that something
    is there, rather than have the row silently dropped."""
    hidden = [r for r in N.parse_scan(SCAN) if r["hidden"]]
    assert len(hidden) == 1
    assert hidden[0]["ssid"] is None
    assert hidden[0]["bssid"] == _bssid(2)


def test_scan_junk_is_ignored_rather_than_crashing():
    assert N.parse_scan("") == []
    assert N.parse_scan("header\nnonsense\n\t\t\t") == []


# --------------------------------------------------------------------------- #
# Is there a radio in this box at all?
# --------------------------------------------------------------------------- #

def test_a_receiver_with_no_wifi_driver_is_absent_not_unproven():
    """Absent observed software is not evidence of an absent physical chip."""
    out = N.parse_wifi_hardware(_status(driver_ko="no", wlan0="no"),
                                device_name="Ascent_G_Gnd_19_2_14")
    assert out["wifi"] == N.WIFI_ABSENT
    assert "no Wi-Fi driver" in out["evidence"]
    assert out["physical_radio_present"] is None


def test_the_receiver_outranks_the_family_table():
    """The table is a prior. The filesystem in front of us is the evidence."""
    out = N.parse_wifi_hardware(_status(driver_ko="no", wlan0="no"),
                                device_name="Ascent_VRX_max_HF")
    assert out["family_prior"] == N.WIFI_PRESENT
    assert out["wifi"] == N.WIFI_ABSENT, "the reading wins"


def test_an_unread_receiver_falls_back_to_the_family_and_says_so():
    out = N.parse_wifi_hardware("", device_name="Ascent_G_Gnd_19_2_14")
    assert out["wifi"] == N.WIFI_UNKNOWN
    assert out["read_from_receiver"] is False
    assert out["evidence"] == "nothing was read"
    assert out["physical_radio_present"] is None


def test_missing_interface_does_not_claim_a_missing_chip_or_enable_joining():
    result = N.client_mode_status(wifi_present=False, tools_installed=True)
    assert result["available"] is False
    assert "No usable Wi-Fi interface was observed" in result["reason"]
    assert "has no Wi-Fi radio" not in result["reason"]


def test_an_unknown_receiver_that_was_not_read_is_unknown():
    out = N.parse_wifi_hardware("", device_name="Something_Else")
    assert out["wifi"] == N.WIFI_UNKNOWN


def test_the_no_radio_message_does_not_sound_like_a_missing_feature():
    assert "observed" in N.NO_RADIO_MESSAGE
    assert "unverified" in N.NO_RADIO_MESSAGE
    assert "Only the MAX" not in N.NO_RADIO_MESSAGE
