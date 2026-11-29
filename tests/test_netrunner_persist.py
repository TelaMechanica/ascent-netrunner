"""The only part of NETRUNNER that changes how the receiver BOOTS.

Everything here is host-side: these tests build the files and assert their
properties. Nothing in this module contacts a device.

The safety argument has three legs and each one is tested by name:

* we ADD a file, we never EDIT a vendor file, so removal restores stock exactly;
* the script cannot hold the boot sequence open;
* a half-removed install is inert rather than broken.
"""
import pytest
import subprocess
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "host"))
import netrunner as N                                        # noqa: E402
import netrunner_persist as P                                # noqa: E402

SSID = "TAK-NET"
PSK64 = "a" * 64


def _script(tmp_path):
    p = tmp_path / "S99znetrunner"
    p.write_text(P.build_boot_script())
    return p


# --------------------------------------------------------------------------- #
# It has to be valid shell. This one runs at boot.
# --------------------------------------------------------------------------- #

def test_the_boot_script_is_valid_shell(tmp_path):
    """A syntax error here is a receiver that may not come up."""
    r = subprocess.run(["sh", "-n", str(_script(tmp_path))],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_the_emitted_supplicant_config_quotes_the_ssid(tmp_path):
    """REGRESSION. The first version emitted `ssid=$SSID` unquoted because the
    escaping was wrong, which wpa_supplicant rejects and which breaks outright
    on a network name containing a space."""
    body = P.build_boot_script()
    # The emitting lines of do_client, run on their own. Taken by scanning for
    # the block rather than by slicing on offsets, so the test does not break
    # every time a line moves.
    lines, inside = [], False
    for line in body.splitlines():
        if line.startswith("do_client()"):
            inside = True
            continue
        if inside:
            if line.strip().startswith("} >"):
                break
            if line.strip().startswith(("echo ", "[ ", "if ", "else", "fi")):
                lines.append(line)
    harness = tmp_path / "emit.sh"
    harness.write_text('SSID="My TAK Net"\nHIDDEN=1\nPSK=%s\n' % PSK64
                       + "\n".join(lines) + "\n")
    r = subprocess.run(["sh", str(harness)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert 'ssid="My TAK Net"' in r.stdout, r.stdout
    assert "psk=%s" % PSK64 in r.stdout


# --------------------------------------------------------------------------- #
# We add a file. We never edit one.
# --------------------------------------------------------------------------- #

def test_no_step_writes_to_a_vendor_file():
    """The vendor's own commented-out start_wifi.sh line stays commented out.
    That is what makes removal a true restore rather than an approximation."""
    steps = P.install_steps(P.build_boot_conf(mode=N.MODE_OFF))
    steps += P.remove_steps()
    for s in steps:
        cmd = s["command"] + " " + str(s.get("target") or "")
        assert P.VENDOR_INIT_SCRIPT not in cmd, s["step"]
        assert "/ar8030soc" not in cmd, s["step"]


def test_removal_takes_exactly_the_two_files_we_added():
    cmds = " ".join(s["command"] for s in P.remove_steps())
    assert P.BOOT_SCRIPT in cmds and P.BOOT_CONF in cmds
    assert "rm -rf" not in cmds, "removal is two files, not a tree"


def test_removing_persistence_does_not_uninstall_the_supplicant():
    """Different acts. An operator who turned off "start at boot" has not asked
    for the software to be deleted."""
    cmds = " ".join(s["command"] for s in P.remove_steps())
    assert N.SUPPLICANT not in cmds
    assert "wpa_supplicant" not in cmds


def test_the_script_says_it_is_ours_and_how_to_undo_it():
    body = P.build_boot_script()
    assert "ADDED BY ASCENT CONTROL" in body
    assert "not a vendor file" in body
    assert N.TOOLS_DIR in body


# --------------------------------------------------------------------------- #
# It cannot hang the boot, and a half-install is inert
# --------------------------------------------------------------------------- #

def test_the_work_is_backgrounded():
    body = P.build_boot_script()
    assert ") &" in body, "the start case must background its work"


def test_every_wait_is_bounded():
    body = P.build_boot_script()
    assert "while true" not in body
    assert "[ $i -lt 30 ]" in body, "the association wait must be bounded"


def test_a_missing_config_makes_the_script_do_nothing(tmp_path):
    """A half-removed install must be inert, not broken."""
    script = _script(tmp_path)
    r = subprocess.run(["sh", str(script), "start"], capture_output=True,
                       text=True, timeout=20)
    assert r.returncode == 0
    assert r.stdout.strip() == ""


def test_it_sorts_after_the_vendor_platform_script():
    """Starting the radio before the platform is up has not been tested."""
    assert P.BOOT_SCRIPT.rsplit("/", 1)[-1] > P.BOOT_SCRIPT_RUNS_AFTER


def test_the_name_has_no_sh_suffix():
    """rcS SOURCES a *.sh and forks anything else. Sourced, a script that
    blocked would block the boot."""
    assert not P.BOOT_SCRIPT.endswith(".sh")


# --------------------------------------------------------------------------- #
# What gets stored
# --------------------------------------------------------------------------- #

def test_the_stored_key_is_derived_never_the_passphrase():
    conf = P.build_boot_conf(mode=N.MODE_CLIENT, ssid=SSID, psk=PSK64)
    assert "PSK=" + PSK64 in conf
    assert "correct horse" not in conf


def test_a_psk_that_is_not_64_hex_is_refused():
    for bad in ("short", "z" * 64, PSK64 + "a", 12345, None if False else "'"):
        try:
            P.build_boot_conf(mode=N.MODE_AP, ssid=SSID, psk=bad)
        except N.NetrunnerError:
            continue
        raise AssertionError(f"{bad!r} was accepted as a stored key")


def test_an_ssid_with_a_single_quote_is_refused_not_escaped():
    """It becomes a single-quoted shell assignment. A quote inside would end
    the string and let the rest be read as shell."""
    try:
        P.build_boot_conf(mode=N.MODE_AP, ssid="it's mine", psk=PSK64)
    except N.NetrunnerError as e:
        assert "single quote" in str(e)
        return
    raise AssertionError("a quoted SSID was accepted")


def test_an_ssid_with_a_newline_is_refused():
    for bad in ("a\nMODE=CLIENT", "a\rb"):
        try:
            P.build_boot_conf(mode=N.MODE_AP, ssid=bad, psk=PSK64)
        except N.NetrunnerError:
            continue
        raise AssertionError(f"{bad!r} was accepted")


def test_a_static_address_is_validated_before_it_is_stored():
    for bad in ("1.2.3", "10.0.0.1; reboot", "banana"):
        try:
            P.build_boot_conf(mode=N.MODE_CLIENT, ssid=SSID, psk=PSK64,
                              addressing=N.ADDRESS_STATIC,
                              static={"address": bad})
        except N.NetrunnerError:
            continue
        raise AssertionError(f"{bad!r} was stored as an address")


def test_off_is_a_storable_mode_and_carries_no_network():
    conf = P.build_boot_conf(mode=N.MODE_OFF)
    assert conf.strip() == "MODE=OFF"


def test_an_unrequestable_mode_is_refused():
    try:
        P.build_boot_conf(mode=N.MODE_UNKNOWN, ssid=SSID)
    except N.NetrunnerError:
        return
    raise AssertionError("UNKNOWN was accepted as a persistent mode")


# --------------------------------------------------------------------------- #
# Reading the state back
# --------------------------------------------------------------------------- #

def _probe(**kv):
    return "\n".join(f"{N.OK_NR} {k}={v}" for k, v in kv.items())


def test_one_half_present_is_reported_as_incomplete_not_as_off():
    """A script with no config is still a file on the receiver. Reporting it as
    "not persistent" would hide it."""
    out = P.parse_probe(_probe(script="yes", conf="no"))
    assert out["persistent"] is False
    assert out["incomplete"] is True
    assert out["script_present"] is True


def test_both_halves_present_is_persistent():
    out = P.parse_probe(_probe(script="yes", conf="yes", boot_mode="AP"))
    assert out["persistent"] is True
    assert out["incomplete"] is False
    assert out["boot_mode"] == "AP"


def test_neither_half_present_is_simply_not_persistent():
    out = P.parse_probe(_probe(script="no", conf="no"))
    assert out["persistent"] is False
    assert out["incomplete"] is False


def test_an_uncommented_vendor_line_is_reported_not_corrected():
    """Somebody uncommenting the vendor's own line would start the vendor AP
    with its sample credentials beside ours. It is not our file to edit."""
    out = P.parse_probe(_probe(script="yes", conf="yes", vendor_line="1"))
    assert out["vendor_wifi_line_active"] is True
    out2 = P.parse_probe(_probe(script="yes", conf="yes", vendor_line="0"))
    assert out2["vendor_wifi_line_active"] is False


# --------------------------------------------------------------------------- #
# Persistent by default, with the USB cable as the way back
# --------------------------------------------------------------------------- #









# --------------------------------------------------------------------------- #
# A custom AP subnet survives into the boot settings, and an old boot.conf
# without the new keys still brings the AP up on the stock pool.
# --------------------------------------------------------------------------- #

def test_a_custom_ap_subnet_round_trips_into_boot_conf():
    conf = P.build_boot_conf(mode=N.MODE_AP, ssid=SSID, psk=PSK64, channel=6,
                             ap_address="10.20.0.1", netmask="255.255.255.0",
                             dhcp_start="10.20.0.100", dhcp_end="10.20.0.150")
    assert "APADDR=10.20.0.1" in conf
    assert "APMASK=255.255.255.0" in conf
    assert "DHCPSTART=10.20.0.100" in conf
    assert "DHCPEND=10.20.0.150" in conf


def test_an_ap_boot_conf_without_a_subnet_uses_the_defaults():
    conf = P.build_boot_conf(mode=N.MODE_AP, ssid=SSID, psk=PSK64, channel=6)
    assert "APADDR=192.168.0.1" in conf
    assert "DHCPSTART=192.168.0.20" in conf and "DHCPEND=192.168.0.254" in conf


def test_a_broken_ap_subnet_is_refused_before_it_is_stored():
    with pytest.raises(N.NetrunnerError):
        P.build_boot_conf(mode=N.MODE_AP, ssid=SSID, psk=PSK64, channel=6,
                          ap_address="192.168.0.100",  # inside its own pool
                          dhcp_start="192.168.0.20", dhcp_end="192.168.0.254")


def test_an_old_boot_conf_without_the_subnet_keys_still_builds():
    """The init script must default every AP-network var, so a boot.conf written
    before these keys existed still brings the radio up on the stock pool rather
    than onto a blank address."""
    script = P.build_boot_script()
    # Each new var is sourced with the stock default as its fallback.
    assert "${APADDR:-192.168.0.1}" in script
    assert "${APMASK:-255.255.255.0}" in script
    assert "${DHCPSTART:-192.168.0.20}" in script
    assert "${DHCPEND:-192.168.0.254}" in script




def test_software_uninstall_disables_startup_and_preserves_saved_configuration(tmp_path):
    script=tmp_path/'startup';script.write_text('old startup')
    conf=tmp_path/'boot.conf';conf.write_text('MODE=AP\nSSID=retained\n')
    steps=P.remove_steps(retain_settings=True)
    assert len(steps)==1
    command=steps[0]['command'].replace(P.BOOT_SCRIPT,str(script)).replace(P.BOOT_CONF,str(conf))
    result=subprocess.run(['sh','-c',command],capture_output=True,text=True,timeout=5)
    assert result.returncode==0,result.stderr
    assert not script.exists()
    assert conf.read_text()=='MODE=AP\nSSID=retained\n'


def test_startup_removal_failure_is_not_hidden_by_success_marker():
    for step in P.remove_steps():
        result=subprocess.run(['sh','-c','rm(){ return 1; }; sync(){ echo UNEXPECTED_SYNC; }; '+step['command']],capture_output=True,text=True,timeout=3)
        assert result.returncode!=0
        assert 'persisted=no'not in result.stdout and 'UNEXPECTED_SYNC'not in result.stdout


def test_tool_removal_retains_unverified_startup_hook(tmp_path, monkeypatch):
    import hashlib

    hook = tmp_path / "S99znetrunner"
    monkeypatch.setattr(P, "BOOT_SCRIPT", str(hook))
    approved = b"fixture supplied by the widget"
    command = P.remove_steps(retain_settings=True,
                             expected_script_digest=hashlib.sha256(approved).hexdigest())[0]["command"]
    hook.write_bytes(b"modified fixture")
    run = subprocess.run(["sh", "-c", command], capture_output=True, timeout=5)
    assert run.returncode != 0
    assert hook.read_bytes() == b"modified fixture"
    hook.write_bytes(approved)
    run = subprocess.run(["sh", "-c", command], capture_output=True, timeout=5)
    assert run.returncode == 0
    assert not hook.exists()
