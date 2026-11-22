# Current state and continuation

Data/toolchain checkout: `C:/Users/sarth/OneDrive/Desktop/projects/WalkMap`. Currently deployed receiver source: `C:/Users/sarth/.codex/worktrees/walkmap-android/WalkMap`, branch `work/textured-mesh`. Private GitHub: https://github.com/sushi2dragon/WalkMap. Read root CHANGELOG.md before editing. All captured surroundings, tokens, local tools and generated exports stay ignored.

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

Recording/viewer PR 5 merged at 9dbab63 after hosted checks. Sixteen receiver tests, eight Android host tests and browser checks passed; independent failure probes covered wrong fixed-rate timestamps, failed JPEG preservation, missing video cache and stale UI requests. Installed APK SHA256 F75ABDCD36015F2BF72A12332F73AE021EAFAF79361BB9E1C5DA32B0E586694F. Actual repeat capture c07069b4-6f4d-49af-8815-62913bcaf6b4 finalized 573 packets, 416 images at about 4.02 fps, and 848 fused / 659 cleaned points. Local MP4 is 103.479 seconds; actual upright playback, packet/JPEG seeking and rendered camera-pose changes verified. Reference items are visible in images but reliable geometric endpoints remain unvalidated. Previous scan remains 7,120 raw voxels with zero images. Live receiver retains original data directory and token; copied synthetic fixtures exist only in ignored worktree tools, clearly labelled. Main data/toolchain checkout is synchronized with merged code; current receiver process uses the managed worktree source.

The operator clarified that the scans were mostly stationary pan/tilt around most of the room; the wall behind them was unseen. Approximate mattress, wardrobe and door dimensions are recorded in ROOM_REFERENCES.md. The first capture has no RGB; the repeat has synchronized images but no validated object endpoints. These dimensions cannot yet establish scale error. Next: translating multi-view survey including the hidden wall, then coverage, drift and independent dimensional checks.

Textured mesh PR 6: actual repeated CPU video reconstruction retained 298 multiview tracks and 193 distinct textured triangles; separate paired depth/photo mesh has 1,433 triangles. Both are local patch sets with open gaps. Viewer supports separate sources, raw/clean comparison and textured ZIP export. Final files are ignored `exports/textured-video-mesh.zip`, `exports/textured-depth-mesh.zip` and corresponding preview PNGs. Video reconstruction is currently an offline CLI; depth patch build is available in the viewer. See TEXTURED_MESH.md for exact provenance, bounds and proof. The current phone APK was not changed during this experiment.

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
