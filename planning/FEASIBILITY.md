# Radio-first feasibility and prior art

## Decision

Honor radio-only capture as the initial mode. Treat automatic metric building geometry from uncontrolled stock-phone Wi-Fi RSSI as unsupported by the available measurements. Do not ship a fabricated point cloud or claim hidden walls are measured. Keep visual SLAM/depth behind an explicit fallback. Build a testable signal-localisation baseline using labelled reference positions.

This is an engineering inference: scalar RSSI conflates transmitter position, transmit power, antenna orientation, path loss, material attenuation and multipath. Several different buildings and transmitter configurations can produce similar observations. More sensor channels only help if they constrain the unknowns; integrating acceleration twice without corrections does not give reliable walking positions.

## Primary sources checked

- [Samsung A17 5G specs](https://www.samsung.com/uk/smartphones/galaxy-a/galaxy-a17-5g-black-128gb-sm-a176bzkaeub/): representative hardware, actual device takes priority.
- [Android Wi-Fi scanning](https://developer.android.com/develop/connectivity/wifi/wifi-scan): public scan results, permission and Location requirements; active foreground scans throttled to four per two minutes and stale results possible. Preserve observation timestamps and age.
- [Android RTT](https://developer.android.com/develop/connectivity/wifi/wifi-rtt): ranges require supported devices and RTT responders. Known AP coordinates plus ranges support localisation, not direct wall reconstruction.
- [Android UWB](https://developer.android.com/develop/connectivity/uwb): supported hardware and peers are required.
- [ARCore devices](https://developers.google.com/ar/devices): A17 5G supports Depth API; validate at runtime.
- [Wiffract research](https://web.ece.ucsb.edu/~ymostofi/papers/PallaproluKoranyMostofi_MobiCom2022.pdf): controlled RF imaging uses fixed transmitters, receiver arrays and a spatial sampling grid. Research feasibility does not establish arbitrary freehand phone scanning.
- [DLR Channel-SLAM](https://elib.dlr.de/103288/): multipath-based mapping/localisation research; virtual transmitter mapping should not be equated with full architectural geometry.
- [Espressif ESP-CSI](https://github.com/espressif/esp-csi): external ESP32 CSI research path; Apache-2.0. Not stock phone RSSI. No code imported yet.

## Signal-only localisation experiment

Survey 6–10 reference positions in adjacent rooms, including different floors if available. Record actual xyz or room labels and fresh Wi-Fi fingerprints while stationary. Hold out a second independently collected pass, change phone orientation and grip, and test missing APs. Report median and 90th-percentile position error, room/floor accuracy, rejection rate, elapsed observation age, and a majority-room baseline. A nearest fingerprint is a hypothesis, not a calibrated accuracy radius.

First implementation uses per-session hashed identifiers for privacy. Cross-session matching requires a persistent project salt and a map identity; do not claim repeat-visit localisation before that exists. Reference positions initially come from operator measurements, later from the visual fallback trajectory. No coordinates are inferred from radio-only packets without surveyed references.

## Reconstruction research gates

Visual fallback can produce measured sparse or depth points and fuse them in a metric voxel grid. Sparse points are insufficient for watertight building surfaces. Next gates are camera/depth alignment, robust outlier rejection, loop closure, floor/wall plane fitting, openings, room topology, texture capture, persistent visual map and radio-map alignment. No textured game-ready building or navigation-grade positioning is claimed in the first connection milestone.
