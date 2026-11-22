# Dense room reconstruction after sparse mesh rejection

User assessment: the sparse textured patches are not recognizable and do not support a useful floor plan. Preserve that experiment as a baseline, but success now requires materially better room-scale surfaces and a legible top-down layout with unsupported areas explicit.

Inputs remain the recorded video frames, ARCore visual-inertial poses, raw IMU/magnetic/radio observations and sparse depth. Do not claim a new IMU fusion path without implementing calibrated time/axis alignment and testing it. Explore pose-conditioned dense multi-view reconstruction and learned depth as an explicitly inferred source, then evaluate agreement and layout support. Do not close unseen walls to make the output look complete.

Hardware readback: RTX 4060 Laptop, 8,188 MiB total VRAM, 7,956 MiB free at investigation start; about 73.7 GB free disk. Project must remain below 30 GB. Check model/dependency download and peak-memory budgets before GPU launches. Preserve existing environment/receiver and all original captures.

Registry: android / raw sensor-clock and orientation audit / read-only capture + ignored analysis / <=250-word evidence; receiver / dense model feasibility research / official source and license/memory/dependency findings / <=250 words; radio_feasibility / independent quality critic after candidate output / image comparison and geometry evidence / <=250 words. Parent owns environment, dense reconstruction experiment, viewer integration and documentation. No agent may overwrite captures or merge independently.

## Implemented reconstruction and its evidence boundary

The sparse 193-triangle video mesh is the rejected baseline. New geometry uses the Apache-2.0 Depth Anything 3 Small/Base models conditioned on the saved ARCore visual-inertial poses and camera intrinsics. This is learned, inferred depth, not measured surfaces or a newly trained custom foundation model. WalkMap supplies the capture system, sensor/clock audit, coordinate conversions, depth-reference calibration, bounded surface reconstruction, evidence gates and viewer.

Native JPEGs are stored sideways for this portrait recording. The driver rotates them upright **with** matching camera-axis and intrinsic changes, then restores predicted rasters/calibration to the native texture frame. Quarter-turn tests cover all four orientations. Native texture reprojection on actual outputs was independently checked within 0.00002 pixels. That proves the coordinate conversion, not depth accuracy.

ARCore already fuses camera and IMU. Raw recorded gyroscope samples now independently exercise the session's clock/axis consistency: zero image-clock offset at 5 ms resolution; held-out median/p95 angular residual 0.0364/0.1165 degrees. App acquisition time is about 191 ms later and is not used as the camera time. Gravity has 0.795-degree held-out p95 dispersion and 0.583-degree tilt from anchor Y. The bundle requires dispersion <=2 degrees and tilt <=5 degrees before using this gravity direction for the plan projection. No raw acceleration is integrated into position; no new standalone VIO accuracy is claimed.

DA3's returned camera matrices copy supplied poses by contract. The wrapper therefore records the pre-alignment predicted trajectory, actual fitted scale and residuals instead of treating equal returned poses as proof of scale. Model depth required an additional scalar calibration against recorded ARCore depth. Packet 317 supplies 183 comparisons for fitting; packet 322 supplies 688 held-out raw-depth comparisons. Neither packet's raw depth enters neural inference. These are held-out **depth observations**, not held-out video views or external measurements. Repeated model selection uses the same local patch, so these scores are diagnostic rather than an unbiased room benchmark.

| Upright trial | CPU inference + export (s) | Peak process MiB | Calibrated local median error | Local p90 error |
|---|---:|---:|---:|---:|
| Small, 24 views, 504 | 25.83 | 2089 | 4.37% | 15.99% |
| Base, 12 views, 504 | 26.48 | 2325 | 4.95% | 12.83% |
| Base, 24 views, 504 | 61.76 | 3318 | 5.39% | 12.50% |

GPU installation was unnecessary for these bounded experiments; all listed runs used CPU and stayed local. Models and source were downloaded, but no room data was uploaded. Total source/tool/data footprint was 4.1 GB before the additional 542 MB Base weights and final outputs; remains below the user's 30 GB limit.

The mesh uses native photo textures with depth/confidence/discontinuity and triangle-size gates. Plan candidates require near-vertical triangle normals, matching plane orientation, overlapping height bands and continuous along-plane support from at least two translated views. They remain **open inferred surface candidates**, not classified building walls. Furniture, curled model surfaces, duplicate boundaries and unseen areas remain material limitations. Raw depth references are displayed separately and are not called independent measurements because some support calibration.

## Reproduce locally

Use a separate Python 3.10 environment. The receiver's Python 3.13/NumPy 2 environment stays unchanged. CPU NumPy 1.26 compatibility tests are separate in CI because upstream model dependencies differ.

```powershell
py -3.10 -m venv .tools/dense-cpu
.tools/dense-cpu/Scripts/python -m pip install --upgrade pip
.tools/dense-cpu/Scripts/python -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cpu
.tools/dense-cpu/Scripts/python -m pip install -r requirements-dense.txt
git clone https://github.com/ByteDance-Seed/Depth-Anything-3 .tools/depth-anything-3
git -C .tools/depth-anything-3 checkout 3d835ec1a5802d64a8b8b15f817a1ab54809bfe4
git -C .tools/depth-anything-3 apply ../../experiments/patches/da3-lazy-export.patch
.tools/dense-cpu/Scripts/python -m experiments.fetch_dense_model --model base --output .tools/dense-models/DA3-BASE
```

The small patch lazily imports optional exporters and uses float32 CPU inference; the experiment does not install unrelated Open3D/Gaussian/video export packages. The downloader pins checkpoint revision, byte size and SHA-256. An interrupted partial download is preserved; inspect it before explicitly removing/restarting it.

Run `experiments.imu_alignment --database DB --session UUID --output FRESH_IMU_DIR` using the receiver Python. Then run these modules from the repository root with the dense Python (each output must be fresh):

```text
experiments.dense_reconstruct --database DB --session UUID --output FRESH_RUN --model-dir .tools/dense-models/DA3-BASE --source-root .tools/depth-anything-3 --frames 24 --resolution 504 --device cpu
experiments.build_dense_bundle --database DB --session UUID --run FRESH_RUN --imu-report FRESH_IMU_DIR/imu-alignment.json --output FRESH_BUNDLE
```

The bundle includes OBJ/MTL/native JPEGs, viewer mesh JSON, SVG/JSON plan evidence, inference/IMU/depth-assessment reports and ZIP. Input NPZ and frame manifest are bound by hashes before calibration; original observations and raw predictions remain unchanged. The receiver only serves prepared dense bundles; ML inference is currently an offline command, not an app button. A later processing-job layer can invoke this tested path.

Primary references: [DA3 source and model API](https://github.com/ByteDance-Seed/Depth-Anything-3), [Small model](https://huggingface.co/depth-anything/DA3-SMALL), [Base model](https://huggingface.co/depth-anything/DA3-BASE), [ARCore tracking](https://developers.google.com/ar/develop/fundamentals), [Android sensor timestamps](https://developer.android.com/reference/android/hardware/SensorEvent#timestamp).

## Remaining acceptance gate

Visual checks found recognizable bedding, wardrobe, curtains and lighting in the dense models, a material improvement over sparse patches. They also found floating ceiling layers, bent/duplicated walls and missing floor/corners. Door and mattress endpoints are not established; the supplied physical dimensions are therefore not used to claim accuracy. A reliable room floor plan still requires translating capture, coverage of the hidden wall/floor, repeated-view consistency and independently measured endpoints. Do not turn the current open candidates into a closed polygon just to produce a plausible room.

## Delivered candidate and live verification

Selected Base24 after same-camera visual comparisons with Small24 and Base12. Its 68,443 vertices and 122,636 triangles retain recognizable room details and more continuous side coverage. Seven supported open segments remain, including duplicate near-parallel far-edge candidates; these are not seven verified walls. Output is original `exports/dense-room-textured.zip` plus `dense-room-plan.svg` and private PNG previews. All ZIP entries were byte-checked against the prepared assets before publication.

Live Chrome 157 rendered all 24 patches (367,908 indices per complete draw set), decoded the plan and displayed the inferred/incomplete caption. The actual browser download matched the 5,880,125-byte prepared ZIP by SHA-256. All 29 viewer assets matched authenticated HTTP responses; three archive-only evidence reports matched disk and returned 404 if requested through the asset endpoint. Missing authentication returned 401. Raw and cleaned clouds, the older video mesh and actual 103.479-second recorded-video playback worked; returning to Raw closed and cleared the plan image. No JavaScript errors were observed. Private evidence: original `exports/dense-room-viewer.png` and `dense-room-viewer-qa.json`.

Final combined project footprint across both checkouts: 5.051 GB (decimal). Captured packets, token and phone APK remain unchanged. Source and documentation are in private PR 7; no room images, models, captures or credentials were committed. Review findings were checked against source: scale-container equality is not accuracy, reference checks are correlated/local, candidate lines require support but are not architectural classification, and ZIP publication needs member/byte checks.
