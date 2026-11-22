# Current state and continuation

Data/toolchain checkout: `C:/Users/sarth/OneDrive/Desktop/projects/WalkMap`. Recording/viewer implementation and currently deployed receiver source: `C:/Users/sarth/.codex/worktrees/walkmap-android/WalkMap`, branch `work/recording-viewer`. Private GitHub: https://github.com/sushi2dragon/WalkMap. Read root CHANGELOG.md before editing. All captured surroundings, tokens, local tools and generated exports stay ignored.

## Delivered and exercised

- USB capture connection installed on the user's SM-A176B; real radio and visual capture, receiver restart/retry and explicit drop accounting exercised.
- Default camera-off survey captures Wi-Fi and accel/gyro/magnetometer. UWB and RTT unavailable on advertised device API surface; BLE is inventoried, not sampled.
- Explicit ARCore fallback captured actual depth; same-frame depth/confidence pairing corrected against hardware evidence and Google docs. Stable session anchor and separate source timestamps implemented.
- Authenticated local receiver, persistent raw packets, voxel fusion, browser viewer and PLY/coarse OBJ/exploratory SVG exports.
- Non-destructive cleanup, raw/cleaned toggle, filtered PLY and coarse OBJ; actual scan 7,120 fused → 3,572 retained.
- Private PRs 1–4 merged. Python behavior tests, Android anchor negative control, actual phone capture and browser tests recorded in VERIFICATION.md. Hosted receiver and Android checks passed on the cleanup PR.

## Local operation

Receiver uses `python -m server`, port 8765, with local token in ignored `data/.token`. The launch helper starts it hidden and records a PID; confirm /api/health and token-authenticated /api/sessions rather than trusting the PID alone. Current captures are finalized. Use scripts/connect-phone.ps1 after USB reconnection. No cloud or public endpoint was provisioned.

Usable artifacts: `android/build/outputs/apk/debug/WalkMap-debug.apk`; `exports/latest-depth.ply`, `.obj`, `.svg`; cleaned exports and canvas preview in `exports/`. Raw data is in `data/captures.sqlite3`. Do not push these. Local install/tooling footprint about 1.5 GB; run scripts/check-storage.ps1 before large downloads/captures. Stop growth at 30 GB until SSD relocation.

## Next evidence gate

Recording/viewer PR 5 adds orbit/pan/zoom, point measurement, camera trajectory, packet/IMU/Wi-Fi inspection, optional sampled RGB JPEGs and timestamped local MP4. Sixteen receiver tests, eight Android host tests and browser checks passed; independent failure probes covered wrong fixed-rate timestamps, failed JPEG preservation, missing video cache and stale UI requests. Installed the recording APK after USB reauthorization. The user is making a repeat seated sweep; phone JPEG orientation/cadence/finish and physical object correspondence still need actual capture verification. Previous scan remains 7,120 raw voxels with zero recorded frames. Live receiver retains original data directory and token; copied synthetic fixtures exist only in ignored worktree tools, clearly labelled.

The operator clarified that the scan was a mostly stationary pan/tilt around most of the room; the wall behind them was unseen. Approximate mattress, wardrobe and door dimensions are recorded in ROOM_REFERENCES.md. The saved capture has no RGB video/keyframes and no validated object endpoints, so these dimensions cannot yet establish scale error. Next: synchronized RGB references and coverage feedback, then a translating multi-view survey including the hidden wall. Quantify coverage, drift and dimensional error before presenting architectural reconstruction as accurate.

Next implementation slices: robust plane proposals with explicit unsupported regions, wall/opening topology, texture capture, and a persistent project-level radio map. Radio-only stock RSSI has no demonstrated building-geometry solution here. The radio-localisation baseline needs surveyed references and independent held-out passes, then project-stable identifiers and calibrated clock/pose association; current per-session hashes prevent cross-session place matching.

## Open technical findings

- Phone queue is bounded and in-memory: long receiver outages drop new batches with visible counters; process death can lose pending data. Durable spool remains to build. Confirmed discard exists; exact in-flight cancellation timing still needs phone testing.
- One anchor is a room-scale prototype, not global loop closure or a persistent navigable map. AR source clocks are retained separately; cross-sensor timebase equivalence is not assumed.
- Depth skip diagnostics expose unavailable/repeated/empty images. A depth timestamp is marked seen before confidence filtering; if evidence shows later confidence improvement at the same depth timestamp, allow retry of unintegrated depth frames.
- Cleanup parameters are heuristic and source confidences differ. Active preview/export are separate snapshots; finalize capture for exact comparisons. Geometry cleanup/OBJ/SVG have explicit 50k-voxel caps.
- Trusted LAN HTTP is a development option, USB loopback is default; authenticated TLS pairing is not implemented.

## Environment and housekeeping

Windows sandboxed network/TestClient operations stalled; scoped escalations allowed the same real tests to run. Initial hosted sdkmanager PATH failure was fixed with its explicit Android SDK path. An automatic review rejected deletion of a temporary agent draft folder; it was instead moved intact to `.tools/initial-receiver-draft`, with every file hash verified. No deletion bypass or lost draft data.

Implementation agents used isolated writable clones under `.tools/receiver` and `.tools/android`. They have no outstanding edits. Root owns documentation/changelog and integration. Preserve these until the main checkout and remote are verified, then archive if useful; they are small and ignored.
