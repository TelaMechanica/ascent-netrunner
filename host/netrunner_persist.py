"""NETRUNNER -- making a Wi-Fi mode survive a power cycle.

Separated from `netrunner.py` because this is the only part of NETRUNNER that
changes how the receiver BOOTS, and that difference should be visible in the
import list rather than buried two hundred lines into a module about radios.

## What this does to the receiver

`/etc/init.d/rcS` runs every `/etc/init.d/S??*` in order. A name with no `.sh`
suffix is forked as `$i start` rather than sourced, which is what we want: a
sourced script that blocked would block the boot.

**We ADD a file. We do not EDIT one.** The vendor's own
`#/ar8030soc/wireless/start_wifi.sh &` line in `S99ar8030` stays commented out
and untouched. Uninstalling is removing our file, after which the receiver
boots exactly as it did before -- the radio off. That is the "restore to
default behaviour" an operator was promised, not an approximation of it.

The boot script reads its settings from a file under `TOOLS_DIR` rather than
carrying them inline, so changing the network does not rewrite an init script.

## What is deliberately NOT here

Turning off "start at boot" does not uninstall the supplicant. Those are
different acts and an operator who asked for the first should not silently get
the second.
"""
from __future__ import annotations
import hashlib
import re
from pathlib import Path

from netrunner import (
    ADDRESS_DHCP, ADDRESS_STATIC, AP_ADDRESS, AP_CONF, AP_DHCP_END,
    AP_DHCP_START, AP_LEASES, AP_NETMASK, AP_RADIO_GPIO, AP_PERFORMANCE_DIRECTIVES, CLIENT_CONF,
    CLIENT_CTRL, CLIENT_LOG, MANAGED_INTERFACE, MODE_AP, MODE_CLIENT, MODE_OFF,
    OK_NR, TOOLS_DIR, NetrunnerError, validate_ap_network, validate_channel, wifi_stop_command, radio_prepare_steps, ap_verify_steps,
    validate_ssid, validate_static,
)

STARTUP_VERSION = '1.3.1'
BOOT_SCRIPT = "/etc/init.d/S99znetrunner"
BOOT_CONF = TOOLS_DIR + "/boot.conf"
STARTUP_BACKUP_DIR = TOOLS_DIR + "/startup-backups"

#: Sorts after the vendor's own S99ar8030, which brings the platform up.
#: Starting the radio before that has not been tested and there is no reason to.
BOOT_SCRIPT_RUNS_AFTER = "S99ar8030"

#: The vendor file we must never modify, named so a test can assert it.
VENDOR_INIT_SCRIPT = "/etc/init.d/S99ar8030"


def build_boot_conf(*, mode, ssid=None, psk=None, channel=None, hidden=False,
                    addressing=ADDRESS_DHCP, static=None, ap_address=None,
                    netmask=None, dhcp_start=None, dhcp_end=None, device_name=None, firmware=None) -> str:
    """The settings the boot script reads. Shell-sourceable, fully quoted.

    The PSK is the DERIVED key, never the passphrase -- the same rule as the
    live path, for the same reason: `psk=<64 hex>` is unquoted and cannot carry
    a quote, a newline or a `#`, so a legal passphrase cannot terminate the
    value and append directives.
    """
    import netrunner
    profile=netrunner._pro_radio_profile(device_name,firmware)
    if profile and mode==MODE_AP:
        profile.ap_configuration('channel='+str(validate_channel(channel)))
    if mode not in (MODE_AP, MODE_CLIENT, MODE_OFF):
        raise NetrunnerError("MODE_NOT_REQUESTABLE",
                             f"{mode!r} cannot be made persistent")
    lines = [f"MODE={mode}"]
    if mode in (MODE_AP, MODE_CLIENT):
        name = validate_ssid(ssid)
        # Single-quoted, and validate_ssid has already refused control
        # characters. A single quote inside would still break the line, so it
        # is refused here rather than escaped.
        if "'" in name:
            raise NetrunnerError(
                "SSID_INVALID",
                "a stored network name cannot contain a single quote")
        lines.append(f"SSID='{name}'")
        if psk:
            if not (isinstance(psk, str) and len(psk) == 64
                    and all(c in "0123456789abcdefABCDEF" for c in psk)):
                raise NetrunnerError(
                    "PSK_INVALID", "the stored key must be 64 hex characters")
            lines.append(f"PSK={psk}")
        lines.append(f"HIDDEN={1 if hidden else 0}")
    if mode == MODE_AP:
        lines.append(f"CHANNEL={validate_channel(channel)}")
        # The AP address and DHCP pool. Validated together so a stored subnet
        # that leases nothing is refused here, not discovered at boot. Distinct
        # var names (APADDR/APMASK/DHCPSTART/DHCPEND) so they cannot collide with
        # the client ADDRESS/NETMASK lines. The boot script defaults each one, so
        # an older boot.conf without these keys still brings the AP up on the
        # stock pool.
        net = validate_ap_network(
            address=ap_address or AP_ADDRESS, netmask=netmask or AP_NETMASK,
            dhcp_start=dhcp_start or AP_DHCP_START,
            dhcp_end=dhcp_end or AP_DHCP_END)
        lines.append(f"APADDR={net['address']}")
        lines.append(f"APMASK={net['netmask']}")
        lines.append(f"DHCPSTART={net['dhcp_start']}")
        lines.append(f"DHCPEND={net['dhcp_end']}")
    if mode == MODE_CLIENT:
        if addressing not in (ADDRESS_DHCP, ADDRESS_STATIC):
            raise NetrunnerError("ADDRESSING_INVALID",
                                 f"{addressing!r} is not an addressing mode")
        lines.append(f"ADDRESSING={addressing}")
        if addressing == ADDRESS_STATIC:
            st = validate_static(**(static or {}))
            lines.append(f"ADDRESS={st['address']}")
            lines.append(f"NETMASK={st['netmask']}")
            if st["gateway"]:
                lines.append(f"GATEWAY={st['gateway']}")
    return "\n".join(lines) + "\n"


def build_boot_script(*,device_name=None,firmware=None,channel_digest=None) -> str:
    """The init script.

    Three properties it must have, because this one runs at boot and a mistake
    here is a receiver that does not come up:

    * It does its work in a BACKGROUND subshell, so nothing it does can hold
      the boot sequence open.
    * It does nothing at all when its config file is missing, so a half-removed
      install is inert rather than broken.
    * Every wait is bounded. There is no `while true` and no unbounded retry.
    """
    import netrunner
    profile=netrunner._pro_radio_profile(device_name,firmware)
    read_conf='. "$CONF"'
    if profile:read_conf+='\n'+profile.preflight_command()+' || exit 1'
    performance=AP_PERFORMANCE_DIRECTIVES
    ht_line='        if [ "$CHANNEL" = 6 ]; then echo "ht_capab=[SHORT-GI-20][SHORT-GI-40][HT40+]"; else echo "ht_capab=[SHORT-GI-20]"; fi'
    stop_line=f'    ifconfig {MANAGED_INTERFACE} down 2>/dev/null'
    if profile:
        ht_line='        echo "ht_capab=[SHORT-GI-20]"'
        stop_line='    '+profile.client_deconfigure_command()+'\n'+stop_line
        stop_line+='\n    '+profile.radio_unload_command()+'\n    [ ! -d /sys/class/gpio/gpio105 ] || echo 0 > /sys/class/gpio/gpio105/value'
    if channel_digest is None:
        channel_probe = Path(__file__).parent / 'device_tools/aarch64/ascent_wifi_channels'
        channel_digest = hashlib.sha256(channel_probe.read_bytes()).hexdigest()
    if not re.fullmatch(r'[0-9a-f]{64}', channel_digest):
        raise ValueError('Invalid Netrunner channel helper digest')
    q = chr(34)          # a double quote, kept out of the f-string braces
    bt = chr(96)         # a backtick
    return f"""#!/bin/sh
# ASCENT_NETRUNNER_STARTUP_VERSION={STARTUP_VERSION}
# Ascent Control -- NETRUNNER.
#
# ADDED BY ASCENT CONTROL. This is not a vendor file. Removing it and
# {TOOLS_DIR} restores this receiver's stock behaviour, which is the
# Wi-Fi radio off. No vendor file was modified to install it.

CONF={BOOT_CONF}
TOOLS={TOOLS_DIR}

[ -f "$CONF" ] || exit 0
{read_conf}

start_radio() {{
{chr(10).join('    '+step['command'] for step in radio_prepare_steps(device_name=device_name,firmware=firmware))}
    ifconfig {MANAGED_INTERFACE} up 2>/dev/null
}}

do_ap() {{
    start_radio
    # Pin the read-only helper and check current driver permission on each boot.
    [ "$(sha256sum "$TOOLS/ascent_wifi_channels" 2>/dev/null | cut -d' ' -f1)" = {channel_digest} ]
    "$TOOLS/ascent_wifi_channels" --check-channel "$CHANNEL"
    ifconfig {MANAGED_INTERFACE} "${{APADDR:-{AP_ADDRESS}}}" \\
        netmask "${{APMASK:-{AP_NETMASK}}}" 2>/dev/null
    mkdir -p /tmp/var/run
    {{
        echo "interface={MANAGED_INTERFACE}"
        echo "driver=nl80211"
        echo "ssid=$SSID"
        if [ "$CHANNEL" -le 13 ]; then echo "hw_mode=g"; else echo "hw_mode=a"; fi
{chr(10).join('        echo "' + directive + '"' for directive in performance if not directive.startswith('ht_capab='))}
{ht_line}
        echo "channel=$CHANNEL"
        echo "ignore_broadcast_ssid=$HIDDEN"
        echo "auth_algs=1"
        echo "wpa=2"
        echo "wpa_psk=$PSK"
        echo "wpa_key_mgmt=WPA-PSK"
        echo "rsn_pairwise=CCMP"
        echo "macaddr_acl=0"
    }} > {AP_CONF}
    {{
        echo "interface {MANAGED_INTERFACE}"
        echo "start ${{DHCPSTART:-{AP_DHCP_START}}}"
        echo "end ${{DHCPEND:-{AP_DHCP_END}}}"
        echo "option subnet ${{APMASK:-{AP_NETMASK}}}"
        echo "opt router ${{APADDR:-{AP_ADDRESS}}}"
        echo "option lease 864000"
        echo "option domain local"
        echo "lease_file {AP_LEASES}"
    }} > /tmp/ascent_udhcpd.conf
    hostapd -B {AP_CONF} 2>/dev/null
    touch {AP_LEASES}
    udhcpd /tmp/ascent_udhcpd.conf 2>/dev/null
{chr(10).join("    "+step["command"] for step in ap_verify_steps())}
}}

do_client() {{
    start_radio
    {{
        echo "ctrl_interface={CLIENT_CTRL}"
        echo "update_config=0"
        echo "network={{"
        echo "	ssid=\\{q}$SSID\\{q}"
        [ "$HIDDEN" = 1 ] && echo "	scan_ssid=1"
        if [ -n "$PSK" ]; then
            echo "	key_mgmt=WPA-PSK"
            echo "	psk=$PSK"
        else
            echo "	key_mgmt=NONE"
        fi
        echo "}}"
    }} > {CLIENT_CONF}
    $TOOLS/wpa_supplicant -B -i {MANAGED_INTERFACE} -D nl80211 \\
        -c {CLIENT_CONF} -f {CLIENT_LOG} 2>/dev/null
    i=0
    while [ $i -lt 30 ]; do
        st={bt}$TOOLS/wpa_cli -p {CLIENT_CTRL} -i {MANAGED_INTERFACE} status \\
            2>/dev/null | sed -n 's/^wpa_state=//p'{bt}
        [ "$st" = COMPLETED ] && break
        i={bt}expr $i + 1{bt}
        sleep 1
    done
    [ "$st" = COMPLETED ] || return 1
    if [ "$ADDRESSING" = {ADDRESS_STATIC} ]; then
        ifconfig {MANAGED_INTERFACE} "$ADDRESS" netmask "$NETMASK" 2>/dev/null
        [ -n "$GATEWAY" ] && route add default gw "$GATEWAY" \\
            {MANAGED_INTERFACE} 2>/dev/null
    else
        udhcpc -i {MANAGED_INTERFACE} -n -t 8 -T 2 >/dev/null 2>&1
    fi
}}

case "$1" in
  start)
    # BACKGROUNDED. Nothing here may hold the boot sequence open.
    (
        set -e
        umask 077
        case "$MODE" in
          {MODE_AP})     do_ap ;;
          {MODE_CLIENT}) do_client ;;
          *)             : ;;
        esac
    ) &
    ;;
  stop)
    {wifi_stop_command(("udhcpd","hostapd","wpa_supplicant","udhcpc"))}
{stop_line}
    ;;
esac
exit 0
"""


def install_steps(boot_conf: str, *,device_name=None,firmware=None,channel_digest=None) -> list:
    """Make the chosen mode survive a power cycle."""
    return [
        {"step": "WRITE_BOOT_CONF",
         "describe": "Store the network settings on the receiver",
         "stdin": boot_conf, "target": BOOT_CONF,
         "command": f"mkdir -p {TOOLS_DIR} && cat > {BOOT_CONF}"},
        {"step": "WRITE_BOOT_SCRIPT",
         "describe": "Add the start-up script",
         "stdin": build_boot_script(device_name=device_name,firmware=firmware,channel_digest=channel_digest), "target": BOOT_SCRIPT,
         "command": f"cat > {BOOT_SCRIPT}"},
        {"step": "MAKE_EXECUTABLE",
         "describe": "Make the start-up script runnable",
         # sync, because the thing being proven is that it survives power loss.
         "command": (f"chmod 755 {BOOT_SCRIPT} && sync && "
                     f"echo {OK_NR} persisted=yes")},
    ]


def remove_steps(*, retain_settings=False, expected_script_digest=None) -> list:
    """Stop it starting at boot, and leave the receiver as it shipped.

    The binaries are deliberately NOT removed here -- see the module docstring.
    """
    guard = ''
    if expected_script_digest == '':
        # No digest is available. A missing file is the only verified state.
        guard = f'test ! -L {BOOT_SCRIPT} && test ! -e {BOOT_SCRIPT} && '
    elif expected_script_digest is not None:
        if not isinstance(expected_script_digest, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_script_digest):
            raise ValueError('Invalid startup script digest')
        guard = (f'test ! -L {BOOT_SCRIPT} && '
                 f'{{ [ ! -e {BOOT_SCRIPT} ] || {{ [ -f {BOOT_SCRIPT} ] && '
                 f"[ \"$(sha256sum {BOOT_SCRIPT} | cut -d ' ' -f1)\" = {expected_script_digest} ]; }}; }} && ")
    steps = [
        {"step": "REMOVE_BOOT_SCRIPT",
         "describe": "Disable automatic network startup",
         "command": f"{guard}rm -f {BOOT_SCRIPT} && test ! -e {BOOT_SCRIPT} && test ! -L {BOOT_SCRIPT} && sync"},
    ]
    if not retain_settings:
        steps.append({"step": "REMOVE_BOOT_CONF",
             "describe": "Remove the stored network settings",
             "command": f"rm -f {BOOT_CONF} && test ! -e {BOOT_CONF} && sync && echo {OK_NR} persisted=no"})
    return steps


def probe_command() -> str:
    """Is it set to start at boot, and has anyone touched the vendor's line?"""
    return (f"echo {OK_NR} script=$([ -x {BOOT_SCRIPT} ] && echo yes || echo no); "
            f"echo {OK_NR} conf=$([ -f {BOOT_CONF} ] && echo yes || echo no); "
            f"echo {OK_NR} script_hash=$(sha256sum {BOOT_SCRIPT} 2>/dev/null | cut -d\' \' -f1); "
            f"echo {OK_NR} boot_mode=$(sed -n 's/^MODE=//p' {BOOT_CONF} 2>/dev/null); "
            f"echo {OK_NR} vendor_line=$(grep -c "
            f"'^[[:space:]]*/ar8030soc/wireless/start_wifi.sh' "
            f"{VENDOR_INIT_SCRIPT} 2>/dev/null); "
            f"echo {OK_NR} end=1")


def parse_probe(stdout, *,device_name=None,firmware=None,channel_digest=None) -> dict:
    """Both halves must be present. One without the other is not persistence."""
    fields = {}
    for line in (stdout or "").splitlines():
        if OK_NR not in line:
            continue
        rest = line.split(OK_NR, 1)[1].strip()
        if "=" in rest:
            k, _, v = rest.partition("=")
            fields[k.strip()] = v.strip()
    script = fields.get("script") == "yes"
    conf = fields.get("conf") == "yes"
    import hashlib
    expected=hashlib.sha256(build_boot_script(device_name=device_name,firmware=firmware,channel_digest=channel_digest).encode()).hexdigest()
    observed=fields.get("script_hash")
    complete=fields.get('end')=='1'
    return {
        'observed':complete,
        "startup_bundled_version":STARTUP_VERSION,
        "startup_installed_version":STARTUP_VERSION if complete and observed==expected else None,
        "startup_matches_shipped":observed==expected if complete and observed else None,
        "startup_hash":observed or None,
        "persistent": script and conf,
        "script_present": script,
        "config_present": conf,
        "boot_mode": fields.get("boot_mode") or None,
        # A non-zero count means somebody uncommented the VENDOR's own line,
        # which would start the vendor AP with its sample credentials beside
        # ours. Reported, never silently corrected: it is not our file.
        "vendor_wifi_line_active": (fields.get("vendor_line") or "0") != "0",
        # A half-install is its own state. Reporting it as "not persistent"
        # would hide a file that is still on the receiver.
        "incomplete": script != conf,
    }


def startup_update_command(*,device_name=None,firmware=None,channel_digest=None):
    """Preserve saved network secrets; only replace the generated startup script."""
    import hashlib
    script=build_boot_script(device_name=device_name,firmware=firmware,channel_digest=channel_digest).encode()
    digest=hashlib.sha256(script).hexdigest()
    staged=STARTUP_BACKUP_DIR+'/startup.updating'
    backup=STARTUP_BACKUP_DIR+'/startup.before-'+STARTUP_VERSION+'.backup'
    command=(f'set -e; umask 077; test -f {BOOT_CONF}; test -x {BOOT_SCRIPT}; '
        f'mkdir -p {STARTUP_BACKUP_DIR}; chmod 700 {STARTUP_BACKUP_DIR}; '
        f'test ! -e {staged}; '
        f'(set -C; cat > {staged}); '
        f'test "$(sha256sum {staged} | cut -d\' \' -f1)" = {digest}; '
        f'/bin/sh -n {staged}; '
        f'if test ! -f {backup}; then cp {BOOT_SCRIPT} {backup}; chmod 600 {backup}; fi; '
        f'chmod 755 {staged}; mv {staged} {BOOT_SCRIPT}; '
        f'sync; echo NETRUNNER_STARTUP_UPDATED')
    return command,script
