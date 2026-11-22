# Textured reconstruction experiment

Objective: try reconstructing a textured mesh from the latest recorded camera views, using saved visual-inertial poses and intrinsics; compare against existing measured depth. Preserve raw data, do not fill unseen walls or silently label inferred geometry as measured.

Input: finalized capture c07069b4-6f4d-49af-8815-62913bcaf6b4, original local database. Original JPEGs are preferable to the encoded preview because they retain native calibration and avoid additional video compression. All private images, models and diagnostic output stay ignored.

Gates: establish actual sensor fusion path; test known-pose multi-view geometry on a bounded sample; reject near-zero-parallax, behind-camera, high-reprojection-error and long/discontinuous triangles. If video stereo cannot support a room, report the measured result and produce only defensible textured depth patches. A textured result is not dimensional accuracy proof.

Deliverable: reproducible local reconstruction/export path, textured model view, provenance and quality report, behavior tests, independently reviewed code. CPU first; no large models or GPU jobs without checking resources. Keep total project below 30 GB.

Worker registry: android / sensor and stereo exploration / read-only source plus ignored experiment files / report <=250 words; receiver / textured depth mesh implementation / isolated clone reconstruction module and tests only / scoped commit + real artifact; radio_feasibility / independent refutation / read-only code and artifact review / <=250 words. Parent owns API/viewer integration, dependencies, docs, changelog and final claims. Workers must not merge or edit private captures.

## Actual result

Final reproducible CPU run on c070 sampled 100 original JPEGs and evaluated 150 overlapping camera pairs. SIFT mutual matches, triangulation and multi-view fitting retained 298 tracks supported by at least three views, using recorded ARCore poses and CPU-image intrinsics. Captured depth and sparse point fields are excluded from experiment inputs. These points inherit the pose system's scale; low reprojection error is an internal consistency check, not an independent dimensional measurement. Third views need not add significant baseline.

The video mesh retains 193 distinct triangles in 16 texture patches, with 251 per-patch vertex entries. Seventy-nine exact duplicate faces were removed; nearby distinct faces are not merged. The final local run took 17.63 seconds and peaked at 261 MiB working set. A separate same-packet depth/photo result retains 1,433 triangles in two patches with 865 vertex entries. Triangles interpolate between vertices; holes and rejected bridges remain open. Neither output is a watertight room, architectural wall model or verified floor plan. Photo texture does not validate underlying depth.

Actual visual inspection found depth-supported texture fragments around bedding/guitar-area foreground; the video-derived triangles are smaller and more dispersed. The full mattress endpoints and room outlines remain unsupported. No reference dimensions were forced into the reconstruction.

## Reproduce and inspect

Install `requirements-experiments.txt`, then run from the repository:

```powershell
python -m experiments.known_pose_stereo --database data/captures.sqlite3 --session c07069b4-6f4d-49af-8815-62913bcaf6b4 --output exports/new-video-experiment
```

Output must be a fresh directory. Defaults are 100 sampled frames and 150 pairs; hard maxima are 120 and 200, and OpenCV uses two CPU threads. This is currently an offline experiment. The web API builds depth patches from finished captures; prepared video models can be inspected in the separate video view. Local finalized outputs live under `data/mesh-cache/<session>-{depth,video}-v1`; no cloud upload occurs. The demonstrated video model was prepared locally from the final CLI output.

Use the viewer's **Textured surface** selector, **Show textured mesh** and **Download textured OBJ bundle**. Each bundle contains OBJ, MTL, native JPEG textures and mesh JSON/report. Raw and cleaned point views remain available. Source switching or point measurement returns to points; a late mesh download cannot overwrite a newer point-view selection. Browser media requests require bearer authentication; no token is placed in URLs.

## Proof and limitations

Tests cover nonidentity camera transforms, native half-pixel UV convention, holes/depth discontinuities, exact-face deduplication, multiple OBJ vertex/UV offsets, source isolation, API-to-ZIP behavior, cache budgets, low parallax and an inconsistent third observation. Independent review found and closed stale mesh presentation and repeated manifest parsing. The viewer passed an asymmetric red/green/blue/yellow native-image test through actual mesh build and WebGL; deliberately disabling texture Y flip failed the pixel assertions. Bypassing the view-epoch guard reproduced the stale-view defect.

All 31 Python tests and the Android build passed hosted checks. Final live browser readback verified depth 1,433 triangles and video 193 triangles/16 patches, authenticated asset fetches, source switching, and no application console errors. The missing favicon is cosmetic. Both generated preview PNGs and OBJ bundles remain local in ignored exports. All worker implementation and review tasks for this experiment are complete; dimensional accuracy is still an open experimental gate.

Next capture should add overlapping translated views instead of relying mainly on seated rotation, cover the missing wall, and keep reference endpoints visible from several positions. A follow-up needs drift, coverage and held-out physical-distance checks before architectural fitting. Raw accelerometer/gyro timestamps, camera-to-IMU calibration and bias estimation need explicit treatment before a custom visual-inertial optimizer could replace or augment ARCore. Wi-Fi/magnetometer logs are not currently factors in this mesh reconstruction.

Primary references: [ARCore visual-inertial motion tracking](https://developers.google.com/ar/develop/fundamentals), [COLMAP known-pose reconstruction](https://colmap.github.io/faq.html#reconstruct-sparse-dense-model-from-known-camera-poses).
