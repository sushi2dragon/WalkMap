# Goal and delivery gates

Build an Android capture app and laptop processor that turns a walking survey into an exportable measured point cloud, then a cleaned architectural model and floor plan, and eventually supports repeat-visit indoor localisation.

## Scope and evidence

0. Radio-first feasibility: first iteration uses ambient signals and motion sensors only. Test whether available observations constrain geometry; never turn RSSI into invented walls. If signal-only geometry cannot be supported, use visual SLAM for mapping and investigate signal-based localisation against surveyed references. Camera mode must require an explicit mode selection.
1. Connection: authenticated phone-to-PC transport over USB adb reverse, optionally trusted local Wi-Fi. Detect actual device features. Persist timestamped data with explicit acknowledgements. Prove upload and reconnect behavior, then verify on the connected handset.
2. Geometry: capture ARCore world points and, where available, depth-derived points with camera poses; preserve tracking quality. Fuse and clean on laptop; export PLY. Prove coordinates and fusion on controlled fixtures and on a measured room.
3. Models: expose a clearly labelled coarse surface mesh and exploratory floor projection; then develop robust wall/plane fitting, openings, rooms and textured mesh. Never label an occupancy projection as an accurate architectural floor plan.
4. Localisation: current-session ARCore pose first; persistent visual relocalisation, loop closure and radio fingerprint fusion are separate acceptance gates.

## Constraints

- No LiDAR assumption. Galaxy A17 variant, ARCore installation and runtime depth availability require device inspection.
- Ordinary Wi-Fi signal strength is not wall-ranging radar. UWB and Wi-Fi RTT require actual hardware/API support and suitable peers. Unsupported signals must be reported honestly.
- Use existing well-tested libraries where appropriate and implement custom capture, fusion, quality assessment and reconstruction around them. Novel SLAM from scratch is a research programme, not a prerequisite to an evidence-producing prototype.
- Phone must see the scene; pocket-only scans cannot supply camera geometry. Mirrors, glass, blank walls, darkness and rapid motion need explicit testing.
- Local processing first. No paid servers, raw capture uploads to cloud, or public releases without a separate decision.
- Keep raw room images, radio identifiers, tokens and device identifiers out of GitHub. Private repository only.
- Monitor project, tools, caches and capture size. Warn before 30 GB and stop growth at the threshold pending SSD relocation. First bootstrap budget below 5 GB.

## Acceptance and residuals

Connection must survive malformed input and retries without silent data loss. Tracking loss must not create geometry. Repeated coordinates must fuse predictably. Exports must parse and contain measured points. A measured room walk is required for a user-facing accuracy claim. No guarantee of error-free software or universal building reconstruction is made.

## Next experiments

Short loop through a textured room; compare measured wall distances and loop endpoint drift. Repeat with a blank wall and tracking interruption. Record runtime depth support, coverage, frame rate, dropped packets, thermal behavior and upload latency. Compare camera-only, camera+IMU and available radio contributions rather than assuming every signal improves accuracy.
