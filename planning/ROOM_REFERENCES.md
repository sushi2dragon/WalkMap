# Room survey references

## User report, 22 November 2026

The operator panned and tilted slowly around most of the room while seated in one place, against a wall. The wall directly behind the operator was not captured. Broad viewing-direction coverage is not proof of complete surface coverage.

| Reference | Approximate supplied dimensions | Converted dimensions |
|---|---|---|
| Mattress propped against the facing wall | Long side 77–78 in; short side 37–38 in | 1.9558–1.9812 m by 0.9398–0.9652 m |
| Wardrobe in a corner | Length 30 in; breadth 20 in | 0.762 m by 0.508 m |
| Door on the wall opposite the wardrobe | Width about 36 in | About 0.9144 m |

Conversions use exactly 0.0254 m/in; extra decimal places do not imply measurement precision. The wardrobe dimensions are recorded as supplied, without interpreting either as height. Door leaf versus clear opening width is not yet distinguished.

The wardrobe is partly open, with clothes hanging on its door. Treat those surfaces as foreground clutter/occluders, not evidence of a room wall. The mattress is an object in front of a wall; its visible face need not be coplanar with that wall because of thickness and lean. The opposing-door relation is user-reported, not a measured coordinate constraint.

## Check against recorded motion

Read-only analysis of the depth-rich capture found 147 tracked poses in 153 packets, maximum pairwise camera separation 0.3204 m, and an observed heading arc of about 214.4 degrees. Pitch ranged approximately -39.7 to +39.7 degrees. The preceding sparse capture had 159 tracked poses, maximum separation about 0.357 m and heading arc about 223 degrees. These are ARCore estimates, not independent motion ground truth. Parent independently reproduced the latest pose count and maximum separation.

This supports the operator's description of a mainly stationary sweep. Translation was nonzero but limited. Heading span does not establish uninterrupted coverage, and does not locate the hidden wall in the map.

## Calibration boundary

The actual saved packets contain points, pose, tracking/source metadata, separate timestamps, motion sensors and Wi-Fi. The current app renders a camera preview but does not save RGB keyframes or video. No recorded video is available to label the mattress, wardrobe or door retrospectively. Existing private diagnostic screenshots are partial views, not a synchronized labelled survey.

Keep these sizes as independent validation references. Do not rescale the cloud to make an assumed mattress fit, infer labels from similarly sized point clusters, equate cloud bounding-box dimensions with room dimensions, or close the unseen wall as observed geometry. Object endpoint correspondence remains unverified, so no dimension error can be reported yet.

## Next acquisition and implementation

Add timestamped RGB keyframes with camera intrinsics/pose and a way to mark reference endpoints; show translation/coverage feedback during capture. Then collect a slow translating survey from several viewpoints, including the previously hidden wall, keeping the scene static and revisiting the starting area. Match known object endpoints before assessing metric error. Avoid fitting clothing, the open door leaf or the leaning mattress as structural walls.

ARCore documents depth from camera motion and possible missing depth with inadequate tracking/motion: https://developers.google.com/ar/develop/java/depth/developer-guide. This explains why a translating survey is a better next experiment than another stationary panorama; it does not certify a particular accuracy.
