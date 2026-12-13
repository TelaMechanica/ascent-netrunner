# Netrunner qualification and AC+ integration

## What is lifted, and what is deliberately not

The standalone widget runs the **same engine** AC+ ships -- `netrunner.py` and
its siblings decide every receiver command and parse every readback -- and the
**same handler logic**, lifted from `dev_harness` into `host/netrunner_host.py`.
A standalone widget owns one receiver over one transport, so these AC+-only
concerns are intentionally **not** reproduced:

- **Service-mode receiver selection and access epochs.** One receiver is
  configured on the command line. The `expected_target` contract is still
  carried in the document so the view behaves identically.
- **Widget-manager release payloads.** The receiver Wi-Fi bundle is hash-pinned
  and installed from `receiver/`; `tools/install` and `startup/update` are gated
  on that bundle being present beside the host and say `RECEIVER_BUNDLE_NOT_
  INSTALLED` when it is not.
- **The private RTSP encoder and standard-VRX controllers.** These are separate
  subsystems, not part of the public Netrunner engine. Their routes answer with
  a typed `UNAVAILABLE_IN_STANDALONE_WIDGET` document so the view degrades
  cleanly instead of 404-ing.

## Host-side guarantees (reproduced from AC+)

- **No credential is stored by the host.** The engine never writes a passphrase
  to disk, never logs one, and never returns one in a document; the client PSK
  is derived before it reaches the receiver file. The engine's own tests assert
  this (`tests/test_netrunner.py`).
- **The USB/Wi-Fi start-up draft is host-local.** `local_settings` persists the
  operator's intent on the PC; `receiver_applied` is always `False`.
- **One mutation at a time.** The loopback server holds a single-flight lock
  around every `/api/netrunner/*` POST and refuses a concurrent one with
  `DEVICE_BUSY` (`tests/test_widget_server.py`).
- **Loopback only.** Every response carries a strict CSP; POSTs require a
  loopback `Origin` and all requests require the loopback `Host`.

## Bench evidence carried forward (engine)

- Wi-Fi AP, client join and off are implemented and were proven on the shipped
  supplicant; what gates client mode at runtime is the radio being present and
  the shipped supplicant being installed, reported as a fact rather than a
  policy (`tests/test_netrunner.py`, `tests/test_netrunner_ap.py`).
- The boot script does its work backgrounded, does nothing when its config file
  is absent, and bounds every wait (`tests/test_netrunner_process_scope.py`).
- Removing persistence takes exactly the two files it added and never touches a
  vendor file; the client software is retained unless explicitly removed
  (`tests/test_netrunner_persist.py`).
- The Ascent VRX Pro radio profile uses its own power driver and preflight and is not
  inherited from the SoC family (`tests/test_netrunner_pro_profile.py`).
- The USB handoff policy validator refuses credentials and arbitrary commands,
  and the receiver-side policy encoder passes its sanitizer suite
  (`tests/test_netrunner_handoff.py`, `vrx/netrunner_runtime`).

## AC+ host scope

The public SDK ZIP (`tools/build_sdk_preview.py`) describes Netrunner in Widget
Manager as a standalone widget; its `view.json` points the operator at this
monitor rather than rendering live network state inside the catalog. The SDK
manifest version is `0.1.0` (SDK `0.1`); the repository release line (2.10.x)
versions the receiver Wi-Fi tools and is separate.

## Open items

- On-device qualification of the Ascent VRX Max receiver Wi-Fi bundle built from
  `receiver/` before it replaces the vendor binaries.
- Standalone Widget Manager lifecycle admission for the Ascent VRX Pro and Ascent VRX
  receiver profiles.

## Receiver unload ownership

AC+ installs three pinned executables under `/usrdata/ascent/netrunner`.
NetRunner can separately create `boot.conf`, `wpa.conf`, startup backups,
and the `/etc/init.d/S99znetrunner` hook. Its live AP and client modes also
create temporary files. The existing standalone tool-removal route removes
the executable files and startup hook and preserves saved Wi-Fi settings.
It checks that NetRunner’s own Wi-Fi processes are stopped before changing the receiver, and
requires readback of the absence of the executables.

Full Widget Manager **Unload** still needs an ownership check for the
persistent and temporary files and the matching processes. NetRunner's
regular Wi-Fi Off command can stop vendor Wi-Fi processes and power down
shared radio hardware. Widget removal must scope process checks to
NetRunner's own executable or configuration, and leave the vendor startup
script, vendor configuration, and shared network resources in place.
Verify the result over a management connection that remains available when
NetRunner's Wi-Fi service stops.
