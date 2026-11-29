# ASCENT Netrunner

A standalone widget that manages an Ascent receiver's **network** -- the NIC
readout, VRX Wi-Fi (access point / client / routing) and a host-local USB/Wi-Fi
start-up draft. It runs on its own, like the Tracker widget: its own `widget/`
UI, its own loopback `host/widget_server.py`, and the full Netrunner engine
vendored under `host/`.

This is a public, full-fat widget: it ships the complete engine, not a sanitized
subset.

## Layout

```
host/        Full Netrunner engine (netrunner*.py), the standalone host adapter
             (netrunner_host.py), the local draft store (local_settings.py) and
             the loopback server (widget_server.py). Standard-library only.
widget/      Self-contained UI (index.html, netrunner.css, netrunner.js).
receiver/    Receiver Wi-Fi bundle source + recipe (binaries hash-pinned, not committed).
vrx/         Receiver-side USB/Wi-Fi handoff policy (C) and its sanitizer test.
tools/       SDK preview + deterministic bench-bundle builders; tree/privacy checks.
tests/       Engine + host + server tests.
docs/        Widget guide and qualification/integration notes.
```

## Run it

```sh
python host/widget_server.py --receiver 192.168.3.102 \
    --ssh-key /path/to/managed_ed25519 --platform MAX \
    --device-name Ascent_VRX_max_WF --firmware 19.2.14
```

Open the printed `http://127.0.0.1:<port>/`. See `docs/netrunner-widget.md`.

## Checks

```sh
PYTHONPATH=host python3 -m pytest -q tests          # engine + host + server
node --check widget/netrunner.js                    # view syntax
python3 tools/build_sdk_preview.py /tmp/sdk.zip     # ASCENT Widget SDK 0.1 preview
python3 tools/build_netrunner_widget.py --source-tree /tmp/netrunner.zip  # bench bundle
```

The SDK manifest is `id: netrunner`, `version: 0.1.0` (SDK `0.1`). The repository
release line (2.10.x) versions the receiver Wi-Fi tools and is separate.

## Boundaries

- Wi-Fi is separate from USB, which is never affected; it reverts on a power
  cycle unless *Keep after reboot* is on.
- Receiver Wi-Fi binaries (`wpa_supplicant`, `wpa_cli`, `ascent_wifi_channels`)
  are hash-pinned and not committed -- build them from `receiver/`.
- RTSP encoding and the standard-VRX setup flow are integrated-application
  subsystems and are not exposed by this standalone widget.
