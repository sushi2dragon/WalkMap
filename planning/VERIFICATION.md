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

## Limits still requiring experiments

No measured-room reconstruction accuracy, repeat-visit localisation, navigation accuracy, multi-floor map, textured architectural mesh or arbitrary-building coverage is verified. Radio matching needs independently surveyed references and held-out observations; replaying calibration data is not an accuracy test. A retained anchor helps maintain coordinates within one visual session but does not supply global bundle adjustment or building-scale loop closure.

No BLE samples, UWB ranges, RTT ranges or raw Wi-Fi CSI are captured in this milestone. BLE capability is inventoried; actual BLE scan/fusion is future work. Cloud processing and remote deployment are not configured. Phone queue is in memory; process death can lose unacknowledged data and is reported on reopening.
