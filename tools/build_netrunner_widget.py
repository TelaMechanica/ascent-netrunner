"""Build an independent Netrunner bench bundle.

By default the members are read from a committed Git revision, so the archive is
reproducible from history. ``--source-tree`` reads them from the working tree
instead, which lets the bundle be built (and its determinism checked) BEFORE the
commit exists -- the pre-commit path CI uses.

The receiver Wi-Fi binaries are hash-pinned and NOT committed; the bundle carries
the source and recipe (``receiver/``) to rebuild them, never the binaries.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]

FILES = (
    'README.md',
    'docs/netrunner-widget.md',
    'docs/qualification-and-host-integration.md',
    'host/requirements.txt',
    'host/local_settings.py',
    'host/netrunner.py',
    'host/netrunner_channels.py',
    'host/netrunner_handoff.py',
    'host/netrunner_host.py',
    'host/netrunner_observation.py',
    'host/netrunner_persist.py',
    'host/netrunner_pro.py',
    'host/widget_server.py',
    'host/widget_versions.py',
    'widget/index.html',
    'widget/netrunner.css',
    'widget/netrunner.js',
    'receiver/UPSTREAM.md',
    'receiver/build-max.sh',
    'receiver/package-max.py',
    'receiver/probe.c',
    'vrx/netrunner_runtime/netrunner_handoff.c',
    'vrx/netrunner_runtime/netrunner_handoff.h',
    'vrx/netrunner_runtime/tests/handoff_test.c',
    'vrx/netrunner_runtime/RUN_TESTS.sh',
)


def git(*args):
    return subprocess.check_output(('git', '-C', str(ROOT), *args))


def build(output, revision='HEAD', source_tree=False):
    if source_tree:
        commit = None
        payload = {name: (ROOT / name).read_bytes() for name in FILES}
    else:
        commit = git('rev-parse', '--verify', '--end-of-options',
                     revision + '^{commit}').decode().strip()
        payload = {name: git('show', f'{commit}:{name}') for name in FILES}
    manifest = {
        'id': 'netrunner',
        'schema': 'ascent.netrunner.bench-bundle.v1',
        'source_commit': commit,
        'files': {name: sha256(blob).hexdigest() for name, blob in payload.items()},
    }
    with ZipFile(output, 'x', compression=ZIP_DEFLATED) as archive:
        members = (*payload.items(),
                   ('netrunner-bundle.json', json.dumps(manifest, indent=2, sort_keys=True).encode() + b'\n'))
        for name, blob in members:
            entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, blob, compress_type=ZIP_DEFLATED)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--revision', default='HEAD')
    parser.add_argument('--source-tree', action='store_true',
                        help='Read members from the working tree (pre-commit)')
    options = parser.parse_args()
    build(options.output, options.revision, options.source_tree)
