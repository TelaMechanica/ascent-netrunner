"""Build a separate station kit from the reviewed Ascent VRX USB guardian.

The static WPA programs speak nl80211. No Max scripts, drivers, interface
setup or radio power operations are used. Preserve the AP kit byte for byte.
"""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import sys

ROOT = Path(__file__).resolve().parents[1] / 'receiver'
AP = '31d779e7f086450df1e5f63518d2cf10415bbbd476dfc37ea6316e56ddfe2db1'
TOOLS = {'wpa_cli': '74fa9f074a98d0e7ac8beea88161ef5634e99246404778553a4486d8a96f7b71',
         'wpa_supplicant': '9766ad9af2589da45b89e0373df44dca10c1d1391107957485580b55a1e5016a'}


def pinned(data, expected):
    if sha256(data).hexdigest() != expected:
        raise ValueError('Unreviewed input')
    return data


def build(ap, bundle, out):
    with ZipFile(BytesIO(pinned(ap.read_bytes(), AP))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    with ZipFile(bundle) as outer, ZipFile(BytesIO(outer.read('variants/max.zip'))) as programs:
        for name, checksum in TOOLS.items():
            files[name] = pinned(programs.read('payload/' + name), checksum)
    # Keep the existing bounded worker termination and exact argv ownership
    # checks in sync with the foreground supplicant and DHCP client.
    old = '"$HOSTAPD" "$TX/private/hostapd.conf"'
    new = '"$HOSTAPD" -i wlan0 -D nl80211 -c "$TX/private/wpa.conf"'
    dhcp = '"$DHCP_BUSYBOX" udhcpd -f "$TX/private/udhcpd.conf"'
    client = '"$DHCP_BUSYBOX" udhcpc -f -i wlan0 -s "$TX/private/lease.sh"'
    for name in ('primary.sh', 'common.sh', 'ap-helper.sh', 'dhcp-helper.sh', 'persistent-common.sh'):
        body = files[name].decode()
        if name == 'common.sh':
            start = body.index('ap_observer() {')
            stop = body.index('worker_executing() {', start)
            body = body[:start] + (ROOT / 'vrx-client-trial.sh').read_text() + '\n' + body[stop:]
        if name == 'primary.sh':
            body = body.replace('file_pinned "$TX/private/hostapd.conf"',
                                'chmod 700 "$TX/private/lease.sh" || exit 13\nfile_pinned "$TX/private/hostapd.conf"')
        if name == 'persistent-common.sh':
            body = body.replace('state=ENABLED', 'wpa_state=COMPLETED').replace(
                r'inet 192\.168\.0\.1/24([[:space:]]|$)', r'inet [1-9][0-9]*\.[0-9]+\.[0-9]+\.[0-9]+/')
        body = body.replace(old, new).replace(dhcp, client)
        body = body.replace('hostapd.conf', 'wpa.conf').replace('udhcpd.conf', 'lease.sh')
        body = body.replace('hostapd_exec', 'supplicant_exec').replace('udhcpd_exec', 'client_dhcp_exec')
        if name == 'common.sh' and (body.count(new) != 2 or body.count(client) != 2):
            raise ValueError('Worker ownership contract changed')
        files[name] = body.encode()
    files['private/lease.sh'] = (ROOT / 'vrx-client-lease.sh').read_bytes()
    with ZipFile(out, 'x') as archive:
        for name, data in sorted(files.items()):
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED, compresslevel=9)


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
