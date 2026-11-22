# Wireless capture setup

Objective: let the existing A17 capture app stream video/sensor packets over the local Wi-Fi network while unplugged. Preserve the receiver token, previous scans, dense outputs and USB fallback. No cloud endpoint or wireless ADB is required.

Grounding: the app already accepts a non-loopback HTTP receiver when its trusted-LAN checkbox is enabled. `start-server.ps1 -Lan` already supports a LAN listener. Current live receiver is loopback-only on port 8765. `connect-phone.ps1` currently sets up USB reverse only. Laptop currently uses Wi-Fi address 192.168.1.37; phone address has not yet been observed. Network addresses belong in this local setup record, not a fixed application default.

Proof gate: phone connection and a short packet upload to the laptop's LAN address, with USB reverse removed; then user can unplug and check connectivity. Report actual receipt/finish/drop accounting, not merely a running listener. Existing capture queue is in-memory and bounded; Wi-Fi coverage is needed while recording.

Registry: wireless_setup / bounded pairing-command implementation / owns scripts/connect-phone.ps1 and optional script tests only / isolated clone / parent owns network/firewall, phone actions, planning/changelog and deployment. Independent review follows the actual diff and live connection evidence. No worker may alter captures, print tokens, change firewall or merge independently.

Additional grounded capture issue: MainActivity has no screen-on flag, and leaving the foreground stops capture. A plugged-in development phone may mask normal display timeout. android / bounded foreground screen-on fix / owns MainActivity.java only in isolated clone / gate build plus actual window flag during Start/Stop when phone returns. Follow Android's documented FLAG_KEEP_SCREEN_ON lifecycle; no background recording or wake-lock permission.

## Installed and verified

The existing receiver was restarted with `scripts/start-server.ps1 -Lan` after checking all recordings were finalized. It now listens on IPv4 port 8765 and preserves the original data directory and token. Actual receiver source is the original data/toolchain checkout. Laptop Wi-Fi is currently `192.168.1.37/24`; phone is `192.168.1.36/24`. Windows already allowed the active Python 3.13 receiver on its Public profile; no firewall rule, network classification or router setting was changed. No wireless ADB listener was enabled.

Pairing command: `scripts/connect-phone.ps1 -Wireless -Address 192.168.1.37`. It validates a currently assigned private laptop address, preflights the token against the receiver without redirects/proxies, targets one authorized phone, and removes the receiver's USB reverse mapping. The default command still restores USB pairing. It does not force-stop an active capture. A warm Activity may retain old fields: confirm the displayed URL and enter it manually if needed. The app's **Allow cleartext on trusted LAN** checkbox remains explicit.

Installed APK SHA-256: `a7bc7639694e145dbc0a95341da830133872611424ea21f11dfe57d12a4cf545`. The screen-on change was compiled with existing Android host tests and then observed on this handset: `mHoldScreenWindow` was null when idle, the WalkMap window during capture, and null after Stop/confirmed finish. This uses the [Android foreground screen-on flag](https://developer.android.com/develop/background-work/background-tasks/awake/screen-on); it does not add background capture or a wake-lock permission.

Real Wi-Fi upload test: session `eaec3206-cf08-445b-bc03-87381903fcfd`, camera-off radio survey, 10 acknowledged packets, 1,257 sensor samples, eight Wi-Fi observations, zero pending packets, zero dropped batches/sensor samples/Wi-Fi observations, and receiver-confirmed finish. Receiver logs show session creation, packet uploads and finish from `192.168.1.36`, while `adb reverse --list` was empty. The diagnostic recording remains preserved and contains no camera images. The earlier 416-image room scan and dense mesh remain available.

After this test the operator physically unplugged USB, pressed **Check receiver**, and confirmed it still reported the LAN receiver reachable. That establishes unplugged reachability; the acknowledged upload was performed over the same Wi-Fi path with USB forwarding absent. Video bandwidth during a moving wireless room scan remains to be observed on the next pass. A basic reachability check alone does not validate the token; the acknowledged test upload did.

## Next scan and restart

Keep laptop awake and both devices on the same trusted Wi-Fi. In WalkMap choose **Visual SLAM · camera on**, leave **Record camera snapshots** checked, then Start. Stop and wait for **Receiver confirmed finish** before leaving the app. Capture remains foreground-only and the bounded in-memory queue is not an offline recorder.

Current phone URL is `http://192.168.1.37:8765`; laptop viewer remains `http://127.0.0.1:8765`. Token is unchanged. If the laptop's DHCP address changes, update the phone URL or rerun wireless pairing while briefly connected by USB. Pairing details are not permanently saved in the app; reopening may require re-entry. LAN transport is the existing cleartext trusted-network prototype, not Internet hosting or TLS pairing.

Independent source review found no blocking issue in the scoped pairing and screen lifecycle changes. Residuals: failed launch after reverse removal requires normal USB pairing to restore it, warm app intents need displayed-field verification, and Check receiver is reachability-only. The real upload and physical-unplug checks close the current task's transport gate.

Repeatable pairing checks: `powershell.exe -NoProfile -File tests/test_connect_phone.ps1` (or `pwsh`) passed using the production pairing script, a synthetic token, a temporary local HTTP receiver and stub adb. They reject public/loopback/invalid addresses, verify authentication precedes adb side effects, distinguish USB setup from wireless removal and assert token output suppression. The harness requires Windows with a preferred private IPv4 and never operates a real phone. Parent reran the integrated harness successfully; the installed artifact was copied to the original normal APK output path and its hash rechecked.
