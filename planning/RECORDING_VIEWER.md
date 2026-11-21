# Recording and inspection contract

User is away with phone unplugged. Do not access/launch/install/record on the handset until they return. Build and validate locally, then report ready. Preserve radio-only camera-off mode.

## Recording packet

Optional `camera_frame` on visual packets only:
`{jpeg_base64, width, height, intrinsics:[fx,fy,cx,cy], image_timestamp_ns, capture_timestamp_ns, android_camera_timestamp_ns?, rotation_degrees}`.

JPEG is an unrotated CPU image, max 512 KiB compressed, max dimension 1280 and max area 1,228,800 pixels; target longest side 640, quality 65. Intrinsics correspond to transmitted pixels (adjust any resizing/crop). rotation_degrees is 0/90/180/270 clockwise for display. Pose and frame_timestamp_ns in the containing packet are sampled from the same ARCore Frame. capture_timestamp_ns is elapsedRealtimeNanos at acquisition, before JPEG compression; packet timestamp_ns is later assembly time. Keep image/frame/Android camera clocks separate. Missing tracking -> no pose/points, but video may continue. No camera images on sensor_only packets.

Target 5 sampled video frames/second; geometry can remain 1 Hz. Copy YUV respecting all plane strides/crop and close Image promptly; compress in one bounded background slot. Count dropped frames/packets. Use existing byte-identical retry queue, never discard acknowledged raw history or upload token in URL. No audio. JPEG data persists in raw packet; no raw media in Git. 5 GiB database cap remains, cache/video quota also bounded. Full offline spool remains outside this slice.

## Receiver interface (parent owns server implementation)

- GET `/api/sessions/{id}/timeline?offset=0&limit=500`: `{samples:[{sequence,timestamp_ns,capture_timestamp_ns?,frame_timestamp_ns?,pose,tracking,source,point_count,has_image,sensor_stats,wifi}],next_sequence,has_more}`. sensor_stats keys sensor name, values `{count,mean:[x,y,z]}`. Times are integer nanoseconds; viewer subtracts a local base for seconds. Stored packet sequence remains stable ID.
- GET `/api/sessions/{id}/packets/{sequence}`: packet fields with JPEG bytes removed from camera_frame; includes actual sensors/wifi/points for inspection.
- GET `/api/sessions/{id}/frames/{sequence}`: authenticated JPEG, 404 when absent.
- GET `/api/sessions/{id}/video`: status `{status:"unavailable"|"not_built"|"building"|"ready"|"error",reason?,frame_count,...}`. Old captures explicitly unavailable. Only finalized captures build.
- POST `/api/sessions/{id}/video`: trigger bounded local FFmpeg build, returns same status shape; poll GET.
- GET `/api/sessions/{id}/video/file`: authenticated MP4. Viewer fetches with Bearer into a bounded Blob; no token query string. Max output 64 MiB.
- GET `/api/sessions/{id}/video/timeline`: `{frames:[{time_seconds,sequence,capture_timestamp_ns}],duration_seconds}`. Frame order/time is verified from encoded MP4 via ffprobe; this sidecar maps actual playback presentation times to the source packet. Do not assume ARCore timestamps equal elapsed realtime.
- GET `/api/references`: `{items:[...]}` optional local reference descriptions and approximate dimension ranges; no claimed automatic object correspondence.

Existing session/point/cleanup/export endpoints retain behavior. All new API routes authenticated. Static assets must load locally; CSP permits same-origin scripts and blob media/images. Backend adds static-route support for viewer vendor assets.

## Viewer worker ownership

Own server/static/ and optional frontend build manifests only. Interactive orbit/pan/zoom 3D cloud, grid/axes, raw/clean toggles, camera path + selected pose, timeline/playback synchronization, video or selected JPEG panel, IMU and Wi-Fi data, tracking quality, recording gaps and mode status. Old captures remain inspectable. Two-point distance measurement if bounded. Never imply fitted room geometry or synced old video. Read token from password input, retain only in memory.

## Registry

Parent: server protocol/media/timeline APIs, tests, docs, changelog and integration in writable managed checkout on work/recording-viewer. Android: isolated writable clone .tools/recording-client, android/ only. Viewer: isolated writable clone .tools/inspection-viewer, server/static/ and frontend manifests only. Research agent: recording API feasibility then independent review, no edits. Every worker reports <=250 words. Reviews cover both production behavior proof and failure hunting before private PR integration.
