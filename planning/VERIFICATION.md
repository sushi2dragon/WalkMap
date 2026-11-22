# Verification record

## Radio capture on the actual Samsung SM-A176B

22 November 2026, Android 16, authorized USB with adb reverse on port 8765. Compiled native APK installed, receiver token paired, actual app UI used to start and stop. Sensor records and Wi-Fi observations inspected at receiver, not inferred from process startup.

- First run: 105 accepted packets, 15,594 accelerometer/gyro/magnetometer samples, 27 Wi-Fi observations, zero geometry; server confirmed finished. During a deliberate receiver shutdown, the app visibly retained 24 queued packets, retried unchanged requests and drained on restart. Three new batches were dropped once the queue filled; UI reported the drops. This is bounded online capture, not guaranteed offline recording.
- User reported disabling their phone VPN. Repeated without VPN: 40 accepted packets, 5,877 sensor samples, 10 Wi-Fi observations, zero geometry, zero pending packets, zero dropped batches and confirmed finish. Earlier successful packets remain valid; VPN impact beyond these USB runs is not measured.
- Removing adb reverse alone did not reliably break an existing pooled connection. The recovery test used a verified receiver process shutdown instead. Do not use port-forward deletion as a sufficient disconnection test.
- Sensor-only export correctly refuses to manufacture PLY/OBJ/SVG geometry. Hardware feature inventory is in DEVICE.md.

## Automated receiver evidence

Five production API unittest cases cover auth/bounds; strict byte-identical retry and restart durability; radio-only geometry rejection; same-session reference matches and stale/ambiguous/poor-overlap abstention; tracking-loss gating, metric voxel fusion and parsed PLY/OBJ/SVG exports. An independent test critic sabotaged auth, conflicting retry, paused-point fusion and stale observation handling in memory: each corresponding test failed by assertion. No weakened test gates.

On this Windows environment, Starlette TestClient's socket creation stalled inside the shell sandbox. The same tests ran successfully outside it. This is an environment limitation; it is not proof that a hanging test passed.

Source reviews caught and prompted corrections for stale radio matches, calibration self-query, visual source timestamps, mutable ARCore world coordinates, abandoned upload recovery and visible token masking. Updated code and actual hardware remain separate proof surfaces.

## Browser and phone interface checks

An isolated headless Chrome session connected to the real receiver and verified the two A17 captures, correct radio counts, readable tables, explicit absence of geometry, and hidden geometry/export controls for radio-only data. No JavaScript errors or horizontal page overflow. A separate synthetic fixture exercised the projected cloud, changed view rotation and downloaded/parsed exactly three supplied PLY vertices; this tests the interface/export path, not real reconstruction accuracy.

The initial phone screenshot revealed a password field transformation reset and ambiguous dropped-Wi-Fi label. The corrected APK reports the token field as password-protected in the actual accessibility hierarchy and displays separate captured and dropped observation counts. The local token was rotated before the next test. Screenshots stay ignored and private.

## Actual visual capture and depth diagnosis

The first visual run finalized 163 packets, 770 measured sparse points and 492 fused points. It confirmed ARCore tracking and runtime depth support, but the app's depth-confidence timestamp equality guard blocked usable mismatched pairs. The exported real PLY parsed successfully; its extreme sparse outliers made it unsuitable as a building model.

Google's raw-depth API pairs depth and confidence from the same Frame without requiring image timestamp equality. After removing that undocumented restriction and adding diagnostics, a real A17 pair with differing image timestamps yielded 518 confidence-filtered depth points. This supplies a concrete counterexample to the prior guard. Some equal-timestamp pairs initially had no qualifying confidence, so capture conditions also matter.

The second visual run confirmed finish with 153 acknowledged packets, zero pending and zero dropped batches. It contained 43 depth packets, 106 sparse packets and four sensor-only packets, with 17,131 measured points (16,971 depth and 160 sparse), 7,120 fused voxels and 52 Wi-Fi observations. Real PLY, coarse OBJ and exploratory SVG are saved under ignored exports/latest-depth.*. The PLY vertex count and finite four-column values were parsed. These files contain the user's measured surroundings and are not in GitHub.

A scout read the actual PLY and packet records: depth ranges from the paired camera were 0.21–4.03 m (median 2.40, p95 2.96, p99 3.42), median confidence 0.431. Two sparse features at roughly 20 and 96 m caused the extreme fused-cloud bounds; 7,118 of 7,120 voxels lay within 5 m of origin. These observations support local surface fragments, not a complete room model or architectural floor plan. Capture coverage, independent scale accuracy and loop closure remain unmeasured.

The production anchor transform has a local Java test with rotation and translation under a simulated ARCore world rebase. Removing the inverse caused the expected coordinate assertion failure; restoring it passed. Hosted CI built the Android APK and passed receiver tests. An initial hosted failure was structural: sdkmanager was not in PATH. The workflow now uses the explicit SDK command path and both jobs passed.

## Conservative cleanup of the actual scan

Default cleanup requires confidence at least 0.4 and at least two other confidence-eligible points within 0.15 m. It retains original coordinate/confidence tuples, never invents surface samples, and leaves raw packets and ordinary exports untouched. All bounds and counts are visible. Confidence from sparse and depth sources has different semantics; this is selective exploratory filtering, not probabilistic error certification.

Actual result: 7,120 fused points → 3,572 retained; 3,517 rejected by confidence and 31 by isolation. Parent independently reproduced counts and asserted the retained set is an exact subset. Cleaned bounds are x [-1.65,2.82], y [-1.13,1.53], z [-2.87,0.22] metres in the capture anchor coordinate system. The 20 m and 96 m isolated sparse outliers no longer control the view. This is a local scan fragment; bounds are not room dimensions.

Independent critics compared spatial-grid results with brute-force neighbors on random and boundary fixtures; confidence/isolation sabotage made tests fail. A targeted diagonal-neighbor regression ensures nearby grid cells alone do not qualify without Euclidean distance. Browser QA on a read-only backup of the finished actual session verified Raw/Cleaned toggling, preview/download count agreement and exact raw-row retention. The final canvas-only screenshot in exports/point-cloud-preview.png shows the cleaned actual data, not synthetic geometry. Preview/export while a capture is active are separate live snapshots; finish first for stable comparisons.

## Recording and inspection checks

Private PR 5 adds a locally vendored Three.js viewer and sampled JPEG recording. On the integrated backend, all 16 Python tests passed, including actual FFmpeg encode/decode and independent ffprobe presentation-time comparison for irregular acquisition gaps (0, .127, .683 seconds). A deliberately fixed-rate sidecar failed the same timing assertion. Test inputs distinguish capture from assembly and ARCore clocks. Auth rejection, malformed JPEGs, retries across restart, lost cache rebuild and encoder/quota failures preserve raw frames.

Eight Android host tests pass, covering anchor rebasing, image stride/downscale/rotation, crop calibration bounds, and preserving the original geometry packet when encoding returns no JPEG or throws. Debug APK installs successfully; actual sampled camera behavior awaits the repeat phone pass. Backend source review found stale ready state after cache removal; file-authoritative readiness and worker-start recovery are now tested.

Headless Chrome exercised the actual prior cloud (7,120 voxels), raw/cleaned exports and explicit old-capture no-video state. Orbit/pan/zoom changed rendered pixels. A labelled synthetic two-point fixture measured 0.080 m; actual encoded playback/seek selected the matching source packet and image. Media uses authenticated fetch and bounded Blob URLs, revoked on capture change. Browser negative controls reproduced stale no-video after first JPEG, stale cache-ready retries, and a late reference response after switching away/back; updated controls passed the same probes. These establish viewer behavior, not physical room accuracy.

## Remaining experiments

### Actual sampled phone recording

Finished capture c07069b4-6f4d-49af-8815-62913bcaf6b4 has 573 accepted packets, 416 JPEGs (640 by 480, 90-degree display rotation), 4,320 measured points, 848 fused voxels and 659 after default cleanup. Stored image acquisition span is 103.278 seconds, about 4.018 fps; median gap .221 seconds and maximum .684 seconds. There are 414 tracked images and two paused images. Arrival records cannot distinguish dropped frames from camera unavailability. Camera pose spans approximately .215/.063/.200 m on XYZ with 211.6-degree yaw sweep, consistent with a small-displacement pan.

Actual local FFmpeg output is 5,752,937 bytes, 480 by 640 upright, 103.479 seconds, with 417 encoded frames (the final image repeats to hold its duration). Chrome played this MP4 and sought to source packets 92 and 404, displaying matching JPEGs and changing the rendered camera pose; switching captures revoked old media. Private visual review found plausible colors without obvious tearing. The video contains recognizable mattress bedding and wardrobe. No room dimensions are certified.

Two packets contain both JPEG and usable depth: 317 (230 points) and 322 (816 points). Their saved poses/intrinsics allow projection of all 1,046 samples inside the image, but the inspected surfaces do not identify both endpoints of any supplied reference dimension. This is a registration sanity check, not geometric accuracy proof. The new cloud is fragmented. Compared with the previous pass, geometry yield is lower; scene/motion variability and recording workload have not been separated by a controlled experiment.

Private local artifacts: exports/repeat-recorded-preview.mp4, repeat-recorded-raw.ply, repeat-recorded-cleaned.ply, inspection-recorded-mp4-and-jpeg.png, inspection-recorded-session-cloud.png; data/capture-comparison.json. Source and tests are private GitHub PR 5; captured surroundings remain local. Next accuracy gate needs deliberately identified reference endpoints supported by depth from translated camera views, including previously unseen surfaces.

No measured-room reconstruction accuracy, repeat-visit localisation, navigation accuracy, multi-floor map, textured architectural mesh or arbitrary-building coverage is verified. Radio matching needs independently surveyed references and held-out observations; replaying calibration data is not an accuracy test. A retained anchor helps maintain coordinates within one visual session but does not supply global bundle adjustment or building-scale loop closure.

No BLE samples, UWB ranges, RTT ranges or raw Wi-Fi CSI are captured in this milestone. BLE capability is inventoried; actual BLE scan/fusion is future work. Cloud processing and remote deployment are not configured. Phone queue is in memory; process death can lose unacknowledged data and is reported on reopening.
