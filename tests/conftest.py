"""Standalone Netrunner widget test fixtures.

The vendored engine is on ``host/``; add it to the path for every test.

Several engine tests build the receiver boot script, which embeds the SHA-256 of
the Wi-Fi channel helper (``ascent_wifi_channels``). The receiver binaries are
hash-pinned and NOT committed to this public source tree, so for the host-side
tests we place a deterministic stand-in file at the path the engine reads. Its
digest is used only to prove the boot script's STRUCTURE (backgrounding, bounded
waits, config-absent inertness); it is never asserted against the pinned
receiver digest, and the real helper is produced by ``receiver/build-max.sh``.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "host"
sys.path.insert(0, str(HOST))

# Give the local draft store its own throwaway root so tests never touch a real
# application-data directory.
os.environ.setdefault("ASCENT_NETRUNNER_CONFIG", str(ROOT / "build" / "test-config"))


def _ensure_channel_helper():
    target = HOST / "device_tools" / "aarch64" / "ascent_wifi_channels"
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    # A deterministic, non-executable stand-in. Only its SHA-256 matters here,
    # and only to prove the generated boot script's structure.
    target.write_bytes(b"ascent-netrunner channel helper stand-in (host tests only)\n")


_ensure_channel_helper()
