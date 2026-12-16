# Netrunner bench widget

Netrunner manages an Ascent receiver's **network**: the NIC readout every VRX
can answer, and -- where the firmware carries the radio -- the VRX Wi-Fi access
point, client join, routing, and the host-local USB/Wi-Fi start-up draft. This
bundle runs the Netrunner view on the PC, standalone, exactly as the Tracker
widget does: its own `widget/` UI, its own loopback `host/widget_server.py`, and
the vendored engine that decides what to send to the receiver and how to read it
back.

## Running it

Extract the ZIP, then start the loopback server and open the printed local URL:

```sh
python host/widget_server.py \
    --receiver 192.168.3.102 --ssh-key /path/to/managed_ed25519 \
    --device-name Ascent_VRX_max_WF --firmware 19.2.14 --platform MAX \
    --pc-address 192.168.3.103
```

* `--receiver` / `--ssh-*` reach the receiver over the managed Service Mode SSH
  key. With no `--receiver`, the page still loads and reports the network as
  **not read** rather than inventing a reading of zero.
* `--device-name` / `--firmware` / `--platform` identify the one receiver this
  standalone instance owns (the integrated application's service-mode selection
  is out of scope for a standalone widget).

The host is **standard-library only**; `host/requirements.txt` exists for the
workflow's install step and pins nothing. The view polls `GET /status` (the
Netrunner document) and posts operator actions to `/api/netrunner/*`.

## What the view shows

* **NETWORK** -- the receiver's Wi-Fi / wired / USB interfaces and addresses.
* **VRX WI-FI** -- live radio state; access-point and client controls when the
  mode has been proven for the firmware; keep-after-reboot; factory reset;
  client-software install; and, under *Advanced*, routing (`ip_forward`) and the
  CoT path summary. Every command is engine-generated and read back; nothing is
  assumed to have worked.
* **USB / WI-FI STARTUP DRAFT** -- operator intent saved **on the PC only**. The
  receiver is never written by this panel; the standard-VRX driver/handoff
  executor is not part of the standalone widget.

## Boundaries

* Wi-Fi is separate from USB, which is never affected, and reverts on a power
  cycle unless *Keep after reboot* is on.
* The receiver Wi-Fi binaries (`wpa_supplicant`, `wpa_cli`,
  `ascent_wifi_channels`) are **hash-pinned and not committed**. Build them from
  `receiver/` and place them in `host/device_tools/aarch64/`. Until they are
  present, `tools/install` and `startup/update` report
  `RECEIVER_BUNDLE_NOT_INSTALLED` rather than pretending.
* RTSP server encoding and the standard-VRX setup flow are separate subsystems
  in the integrated application and are **not** exposed by this standalone
  widget; their routes answer with a typed `UNAVAILABLE_IN_STANDALONE_WIDGET`.

## Receiver Wi-Fi bundle

See `receiver/UPSTREAM.md`. `receiver/build-max.sh` relinks WPA Supplicant 2.10
and the ASCENT channel probe (`receiver/probe.c`) against pinned sources;
`receiver/package-max.py` checks each tool digest. Receiver qualification is
required before the built tools replace the Ascent VRX Max binaries.

### Automatic Wi-Fi on Ascent VRX

With a desktop host providing `wifi.usb.policy`, select a USB timeout from 5 to 600 seconds (default 60), enter a network name and WPA2 passphrase, and save for the next boot. Keep the microSD card installed. The receiver stays on USB while it detects a computer. After continuous USB absence for the configured interval, the receiver requests the 2.4 GHz access point. A saved policy does not verify association. Disable automatic Wi-Fi from this page while connected over USB. Max and Pro use their own networking controls.
