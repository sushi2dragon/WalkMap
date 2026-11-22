# Wireless capture setup

Objective: let the existing A17 capture app stream video/sensor packets over the local Wi-Fi network while unplugged. Preserve the receiver token, previous scans, dense outputs and USB fallback. No cloud endpoint or wireless ADB is required.

Grounding: the app already accepts a non-loopback HTTP receiver when its trusted-LAN checkbox is enabled. `start-server.ps1 -Lan` already supports a LAN listener. Current live receiver is loopback-only on port 8765. `connect-phone.ps1` currently sets up USB reverse only. Laptop currently uses Wi-Fi address 192.168.1.37; phone address has not yet been observed. Network addresses belong in this local setup record, not a fixed application default.

Proof gate: phone connection and a short packet upload to the laptop's LAN address, with USB reverse removed; then user can unplug and check connectivity. Report actual receipt/finish/drop accounting, not merely a running listener. Existing capture queue is in-memory and bounded; Wi-Fi coverage is needed while recording.

Registry: wireless_setup / bounded pairing-command implementation / owns scripts/connect-phone.ps1 and optional script tests only / isolated clone / parent owns network/firewall, phone actions, planning/changelog and deployment. Independent review follows the actual diff and live connection evidence. No worker may alter captures, print tokens, change firewall or merge independently.
