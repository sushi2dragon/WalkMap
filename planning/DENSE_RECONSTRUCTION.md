# Dense room reconstruction after sparse mesh rejection

User assessment: the sparse textured patches are not recognizable and do not support a useful floor plan. Preserve that experiment as a baseline, but success now requires materially better room-scale surfaces and a legible top-down layout with unsupported areas explicit.

Inputs remain the recorded video frames, ARCore visual-inertial poses, raw IMU/magnetic/radio observations and sparse depth. Do not claim a new IMU fusion path without implementing calibrated time/axis alignment and testing it. Explore pose-conditioned dense multi-view reconstruction and learned depth as an explicitly inferred source, then evaluate agreement and layout support. Do not close unseen walls to make the output look complete.

Hardware readback: RTX 4060 Laptop, 8,188 MiB total VRAM, 7,956 MiB free at investigation start; about 73.7 GB free disk. Project must remain below 30 GB. Check model/dependency download and peak-memory budgets before GPU launches. Preserve existing environment/receiver and all original captures.

Registry: android / raw sensor-clock and orientation audit / read-only capture + ignored analysis / <=250-word evidence; receiver / dense model feasibility research / official source and license/memory/dependency findings / <=250 words; radio_feasibility / independent quality critic after candidate output / image comparison and geometry evidence / <=250 words. Parent owns environment, dense reconstruction experiment, viewer integration and documentation. No agent may overwrite captures or merge independently.
