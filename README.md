# WalkMap

Radio-first indoor survey on an Android phone, with explicit visual SLAM fallback and local PC processing. The objective is a measured building map, an architectural model and reliable indoor localisation. This repository currently implements the capture and exploratory reconstruction foundation; it is not a finished navigation system.

## What works

- Native Android radio survey defaults to camera off: accelerometer, gyroscope, magnetometer and fresh Wi-Fi scan observations. Runtime capability inventory distinguishes unavailable UWB/RTT and unimplemented BLE measurements.
- Authenticated phone-to-PC upload over USB, with trusted local Wi-Fi as an optional development transport. Visible acknowledgement, pending and dropped-data counters. SQLite persists accepted packets transactionally and makes exact retries idempotent.
- Local dashboard lists captures, sensor/radio counts and device capabilities. Exploratory Wi-Fi matching uses operator-surveyed reference coordinates in the same capture session and abstains on stale, weak or ambiguous matches.
- Explicit camera mode captures ARCore sparse/depth points where supported, relative to a retained Y-up anchor. Server voxel fusion exports measured PLY, a coarse occupied-voxel OBJ and an exploratory X-Z projection SVG. These are not fitted architectural walls or a textured game interior.
- Optional cleanup removes low-confidence and spatially isolated points without changing their coordinates or overwriting the original. The dashboard can switch between Raw and Cleaned views and export a filtered PLY or cleaned coarse voxel OBJ. Filter thresholds are visible and adjustable; they are not calibrated accuracy guarantees.
- Experimental textured surfaces: build small depth/photo patches in the viewer and download OBJ/MTL/JPEG bundles. A separate offline video-only triangulation experiment uses recorded ARCore poses, with clearly separate provenance and a viewer selector. The actual seated scan yielded 193 video-derived triangles and 1,433 depth-derived triangles; neither is a complete room. See [experiment, reproduction and limits](planning/TEXTURED_MESH.md).
- Dense estimated surfaces: the repeated room recording now has a prepared 24-view, 122,636-triangle textured model. In the dashboard select **Dense estimated surfaces**, then **Show textured mesh**; **Open plan evidence** displays incomplete inferred segments, and **Download textured OBJ bundle** exports OBJ/MTL/photos and reports. Geometry uses locally inferred depth, recorded visual-inertial poses, held-out raw-depth scale checks and an IMU gravity constraint. It is more recognizable than the sparse patches, but warped surfaces, incomplete floor and unknown boundaries remain. It is not a measured floor plan. [Reproduce the dense experiment](planning/DENSE_RECONSTRUCTION.md).

Actual A17 5G USB radio testing received 5,877 sensor samples and 10 Wi-Fi observations with zero dropped batches in a clean VPN-off run. A subsequent visual scan received 17,131 measured points, fused into 7,120 voxels; conservative cleanup retained 3,572 points. See [verification evidence](planning/VERIFICATION.md) for restart tests and remaining proof boundaries.

## Run on this laptop

In PowerShell from this project:

```powershell
./scripts/build-android.ps1
./scripts/start-server.ps1
./scripts/connect-phone.ps1 -Install
```

Use [the local dashboard](http://127.0.0.1:8765), with the token from ignored `data/.token`. The pairing script fills the phone's token field. Keep captures and credentials private. If a receiver is already listening, reuse it rather than launching a second one.

On the phone, allow Wi-Fi observations, keep Location services enabled, choose **Radio survey · camera off**, and press **Start capture**. Keep the app foreground. Press **Stop capture** and wait for confirmed finish. Wi-Fi scans are Android-throttled; the app requests them approximately every 35 seconds and preserves observation age. No AP connection is necessary to observe its signal strength.

For visual fallback, select **Visual SLAM · camera on**, grant camera permission and press Start. Slowly move the rear camera across textured, well-lit surfaces. Avoid fast pans. A new capture creates a new coordinate origin. The camera needs to see the scene; pocket-only capture will not reconstruct geometry. Radio mode deliberately has no 3D export.

Enable the camera recording checkbox for a sampled, no-audio preview (target 5 frames/s, subject to device and upload load). Stop and wait for confirmed finish before unplugging. The viewer lets you orbit/pan/zoom the raw or cleaned cloud, inspect camera poses and packet sensor/Wi-Fi data, scrub recorded JPEGs, and pick two measured points to estimate distance. Approximate reference dimensions remain independent checks; a picked voxel is not automatically an object endpoint or a wall.

After capture, **Build video** creates a local MP4 using FFmpeg and ffprobe on PATH; **Load video** synchronizes playback to recorded acquisition times and corresponding packets. Older captures explicitly have no video. JPEG frames remain available if encoding fails. Video export is capped at 3,000 images, 10 minutes and 64 MiB; local cache budget is 1 GiB. See [recording contract](planning/RECORDING_VIEWER.md). An actual A17 repeat recorded 416 images at about 4 fps and passed upright MP4/packet/JPEG playback checks; physical dimensional accuracy remains unvalidated.

For wireless development, see [setup](planning/SETUP.md). LAN HTTP is for a trusted network only; no internet-facing server is deployed. Phone queue currently holds 24 packets in memory. Long disconnections can drop new batches; killing the app can lose unacknowledged data. This is not an offline recorder yet.

Wi-Fi capture is configured and tested on this laptop. Start the receiver with `scripts/start-server.ps1 -Lan`, then pair with `scripts/connect-phone.ps1 -Wireless -Address <laptop-private-IPv4>` while briefly connected by USB. Confirm the app's LAN URL and trusted-LAN checkbox, then unplug. The current address is recorded in [wireless setup and verification](planning/WIRELESS_CAPTURE.md). The app keeps its screen awake during active foreground capture and releases it after stopping. Keep both devices on the same Wi-Fi and the laptop awake; the token is unchanged between USB and Wi-Fi modes. A real camera-off upload and an unplugged reachability check passed; the next room pass will exercise wireless camera throughput.

## Checks

```powershell
./.venv/Scripts/python.exe -m unittest discover -s tests -v
node --check server/static/dashboard.js
./scripts/check-storage.ps1
```

The storage script includes project-local tools and caches and warns at 25 GB, stopping at 30 GB (decimal). The receiver has a separate 5 GiB database cap. Raw captures, APKs, caches and pairing secrets are ignored by Git.

## Planning and research

- [Goal, milestones and constraints](planning/PLAN.md)
- [Radio feasibility and prior art](planning/FEASIBILITY.md)
- [Actual handset inventory](planning/DEVICE.md)
- [Protocol, coordinates and clocks](planning/PROTOCOL.md)
- [Setup](planning/SETUP.md) and [verification](planning/VERIFICATION.md)
- [Shared changelog](CHANGELOG.md)

Remaining work includes durable offline capture, BLE observations, persistent project radio identifiers, cross-session held-out localisation, loop closure, robust plane fitting and room topology, complete texture coverage, metric accuracy evaluation and cloud processing. Existing ARCore supplies visual tracking/depth; custom code supplies capture, transport, fusion and reference matching. No claim of inventing a new SLAM algorithm is made.

ARCore's pose already combines camera observations with inertial measurements. The dense pipeline additionally checks raw gyroscope timing/axes against those poses and uses a checked accelerometer gravity direction for plan projection. It does not integrate acceleration into position or implement a new pose optimizer. Magnetometer and Wi-Fi remain inspection/localisation inputs rather than dense geometry measurements. The original cloud averages points into 5 cm voxels; cleanup removes observations and does not flatten them into walls.
