"""Component versions identify file bundles, separately from live process state."""
from pathlib import Path
import hashlib
import re

MAPSTER_VERSION = '1.2.2'
NATIVE_MAPSTER_VERSION = '1.2.5'
NETRUNNER_VERSION = '1.3.3'  # PC controls; delivered by the desktop installer. 1.3.3: first-generation Ascent VRX Wi-Fi setup mirrors the Max access-point form (network name + WPA2 passphrase); the USB timeout moved under Advanced (default 60 s); the WAP passphrase pre-fills the Caddx default 12345678 for initial setup only and stays blank when editing an installed policy; the "PHONE HANDOFF" panel is renamed "WI-FI ACCESS POINT". 1.3.2: Configure Wi-Fi is one window -- applying the AP keeps it after reboot by default (no separate "save for next reboot" step, no passphrase re-entry); session-only and forget-saved moved under Advanced.
NETRUNNER_TOOLS_VERSION = '2.10.1'  # package: upstream WPA 2.10 plus channel discovery.
MAX_MAP_FILES = {
    '/opt/ascent/bin/ascent_map_engine': 'ascent_map_engine',
    '/opt/ascent/bin/libascent_frame_overlay.so': 'libascent_frame_overlay.so',
    '/opt/ascent/bin/ascent_runtime_bridge': 'ascent_runtime_bridge',
    '/usrdata/ascent/runtime/ascent_runtime_bridge': 'ascent_runtime_bridge',
    '/opt/ascent/ascent-start.sh': '../install/ascent-start.sh',
    '/etc/init.d/S99zascent': '../install/S99zascent',
}

def map_probe_command():
    # Fixed paths only; no UI or device-supplied shell text.
    return ' '.join(
        f'if [ -f {p} ]; then sha256sum {p}; '
        f'elif [ ! -e {p} ]; then echo absent {p}; else echo invalid {p}; fi;'
        for p in MAX_MAP_FILES) + ' echo MAPSTER_FILES_END'

def parse_map_probe(text):
    lines=text.splitlines()
    if not lines or lines[-1] != 'MAPSTER_FILES_END':
        raise ValueError('Incomplete Mapster file inventory')
    files={}
    for line in lines[:-1]:
        parts=line.split()
        if len(parts)!=2 or parts[1] not in MAX_MAP_FILES or parts[1] in files:
            raise ValueError('Invalid Mapster file inventory')
        digest,path=parts
        if digest!='absent' and not re.fullmatch('[0-9a-f]{64}',digest):
            raise ValueError('Unreadable Mapster file inventory')
        files[path]=None if digest=='absent' else digest
    if set(files)!=set(MAX_MAP_FILES):raise ValueError('Partial Mapster file inventory')
    return files

def map_version(files=None, directory=None, *, expected=None):
    directory=Path(directory) if directory else Path(__file__).parent/'device_tools/aarch64'
    if expected is None:
        expected = {p: hashlib.sha256((directory / n).read_bytes()).hexdigest()
                    for p, n in MAX_MAP_FILES.items()}
    out=dict(bundled=MAPSTER_VERSION,installed=None,state='UNKNOWN',file_scope='installed files; running process version not established')
    if files is None:return out
    if set(files)!=set(expected):return out
    present=any(files.values())
    matches=files==expected
    out.update(state='CURRENT' if matches else 'UPDATE_REQUIRED' if present else 'NOT_INSTALLED',
               installed=MAPSTER_VERSION if matches else None,
               fingerprint=hashlib.sha256(''.join(f'{p} {files[p] or "absent"}\n'for p in sorted(files)).encode()).hexdigest(),
               files=files)
    return out
