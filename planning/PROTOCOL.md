# Capture protocol v1

HTTP JSON on port 8765. USB: `adb reverse tcp:8765 tcp:8765`, app URL `http://127.0.0.1:8765`. LAN is explicit opt-in and trusted-network only until TLS pairing exists. All /api endpoints except /api/health require `Authorization: Bearer <local token>`. Dashboard asks for token; never embeds it in shipped HTML or URL.

POST /api/sessions with {"device":{...capabilities...}} returns {"id":"uuid"}.

POST /api/sessions/{id}/packets with JSON object:

```json
{"sequence":0,"timestamp_ns":123456789,"tracking":"TRACKING","pose":[0,0,0,0,0,0,1],"points":[[1,2,-3,0.9]],"sensors":[{"type":"accelerometer","timestamp_ns":123,"values":[0,9.81,0]}],"wifi":[{"bssid_hash":"session-salted-sha256","rssi":-55,"frequency":5200}],"source":"arcore_depth"}
```

Response {"accepted":true,"sequence":0,"duplicate":false}. Sequence starts 0, strictly contiguous per session; a retry with identical body is idempotent, conflicting duplicates or gaps rejected (409). App retries the same payload and never discards an unacknowledged packet silently. Bounded queue reports dropped data visibly. Max request 8 MiB and 50,000 points per packet. Timestamps are Android monotonic nanoseconds, pose is ARCore translation xyz plus quaternion xyzw, world coordinates metres, right-handed Y up, camera forward -Z. Point confidence range 0..1. Only TRACKING contributes points. Sparse and depth points are already transformed into ARCore world coordinates by app. Sequence and timestamps must fit safe JSON integer representation; nanosecond Android uptime typically does.

GET /api/sessions -> {"sessions":[...]}; GET /api/sessions/{id} -> stats; GET /api/sessions/{id}/points -> {"points":[[x,y,z,confidence],...]}; POST /api/sessions/{id}/finish finalizes capture. GET /api/sessions/{id}/export?format=ply|obj|svg downloads measured cloud, coarse surface or exploratory floor projection. Server records raw packets, metadata and fusion products locally under ignored data/. No cloud dependency.

Radio observations are optional supporting data; they are not used as geometry. source is arcore_sparse or arcore_depth or sensor_only. Capability manifest must distinguish supported, unavailable, and permission denied. Unsupported depth falls back to sparse points. Recreated ARCore sessions require a new server session because world origin may change.

## Anchored visual coordinates and source clocks

Current visual app emits `coordinate_system: "anchor_y_up"`. The first tracking frame creates one retained anchor at the initial camera translation, with identity world rotation to preserve Y-up. Every subsequent camera pose and point is transformed by that anchor's current inverse pose. Anchor tracking loss suppresses geometry; a stopped anchor requires a new session, never silent origin replacement. This addresses ARCore world-frame changes; building-scale drift and loop closure remain unverified. Historical protocol fixtures without this field are raw world-coordinate test data.

`timestamp_ns` is packet assembly time in Android elapsedRealtimeNanos. Optional `frame_timestamp_ns`, `depth_timestamp_ns` and `pointcloud_timestamp_ns` preserve ARCore/image source timestamps independently. They are NOT assumed to share the packet clock; cross-sensor clock calibration remains a later gate. Sensor-only packets cannot contain visual coordinates or source timestamps.

Wi-Fi observations may include `timestamp_ns` from ScanResult.timestamp converted from microseconds and `age_ms`. The receiver derives age at packet assembly and uses the greater of this and reported age. Fingerprint reference/query matching ignores observations older than 15 seconds, requires at least three overlapping access points and at least 50% Jaccard overlap, and abstains above 15 dB RMSE or below 3 dB best/runner-up margin. These are prototype heuristics, not calibrated confidence bounds. Radio packet browsing is GET /api/sessions/{id}/radio; POST .../radio/references accepts {sequence,xyz}; POST .../radio/query accepts exactly one of {sequence} (held out from registered references) or {wifi}. Raw-query freshness is caller-reported; use stored held-out packets for replay evaluation.

## Optional cleanup

GET /api/sessions/{id}/cleanup returns input/retained/rejected counts and parameters. `include_points=true` also returns filtered_points. Parameters: confidence in [0,1] (default 0.4), radius_metres in [0.05,0.30] (default 0.15), min_neighbors in [1,16] (default 2). Confidence-eligible points need that many OTHER eligible points inside the Euclidean radius. Cleanup is read-only and capped at 50,000 fused points; larger captures return 422 rather than silently truncate. Empty input returns 409. Separate export formats `cleaned_ply` and `cleaned_obj` preserve the ordinary raw exports; empty filtered exports return 409. The OBJ is a coarse occupied-voxel surface, not an architectural wall fit. Active preview/export requests are separate live snapshots.
