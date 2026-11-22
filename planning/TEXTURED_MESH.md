# Textured reconstruction experiment

Objective: try reconstructing a textured mesh from the latest recorded camera views, using saved visual-inertial poses and intrinsics; compare against existing measured depth. Preserve raw data, do not fill unseen walls or silently label inferred geometry as measured.

Input: finalized capture c07069b4-6f4d-49af-8815-62913bcaf6b4, original local database. Original JPEGs are preferable to the encoded preview because they retain native calibration and avoid additional video compression. All private images, models and diagnostic output stay ignored.

Gates: establish actual sensor fusion path; test known-pose multi-view geometry on a bounded sample; reject near-zero-parallax, behind-camera, high-reprojection-error and long/discontinuous triangles. If video stereo cannot support a room, report the measured result and produce only defensible textured depth patches. A textured result is not dimensional accuracy proof.

Deliverable: reproducible local reconstruction/export path, textured model view, provenance and quality report, behavior tests, independently reviewed code. CPU first; no large models or GPU jobs without checking resources. Keep total project below 30 GB.

Worker registry: android / sensor and stereo exploration / read-only source plus ignored experiment files / report <=250 words; receiver / textured depth mesh implementation / isolated clone reconstruction module and tests only / scoped commit + real artifact; radio_feasibility / independent refutation / read-only code and artifact review / <=250 words. Parent owns API/viewer integration, dependencies, docs, changelog and final claims. Workers must not merge or edit private captures.
