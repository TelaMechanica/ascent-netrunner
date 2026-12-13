# ASCENT Netrunner

## What it does

A standalone widget that manages an Ascent receiver's **network**. From its own UI you
can read the receiver's NICs and Wi-Fi hardware, run the receiver as a **Wi-Fi access
point** (SSID / passphrase / channel) or join it to a network as a **client**, install
and manage its Wi-Fi tools, set up **IP forwarding** (so a phone on the receiver's
Wi-Fi can reach past it — including the CoT path), configure the **USB↔Wi-Fi handoff**,
and make any of it survive a reboot. The Ascent VRX Pro uses its own radio profile.

It runs on its own, like the Tracker widget: its own `widget/` UI, its own loopback
`host/widget_server.py`, and the **full Netrunner engine** vendored under `host/` —
this is a public, full-fat widget, not a sanitized subset. The base application only
scans, moves and loads/unloads it.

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
