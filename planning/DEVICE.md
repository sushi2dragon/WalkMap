# Connected device evidence

Inspected 22 November 2026 through Google's adb tools over authorized USB. Serial identifiers deliberately omitted.

| Observation | Result | Evidence |
|---|---|---|
| Model | Samsung SM-A176B, product a17xins | `adb devices -l` |
| OS | Android 16, API 36 | `getprop ro.build.version.release`, `getprop ro.build.version.sdk` |
| Motion | Accelerometer, gyroscope, compass | `pm list features` |
| Accelerometer / gyro | STM LSM6DSVTR | filtered `dumpsys sensorservice` |
| Magnetometer | Haechitech MXG4300S | filtered `dumpsys sensorservice` |
| Radios advertised | Wi-Fi, Wi-Fi Direct, Passpoint, Bluetooth, BLE | `pm list features` |
| UWB / Wi-Fi RTT | Neither feature advertised by this handset | full feature list filtered for wifi / uwb; app runtime checks also required |
| AR runtime | com.google.ar.core installed | `pm list packages com.google.ar.core` |
| ARCore depth | A17 5G listed by Google; runtime not yet tested | https://developers.google.com/ar/devices |

No raw CSI, ranging measurements, BLE observations or image geometry have been measured at this point. Package presence is not proof of successful AR tracking. Missing feature advertisement is evidence about this stock OS API surface, not a teardown claim about the radio silicon.
