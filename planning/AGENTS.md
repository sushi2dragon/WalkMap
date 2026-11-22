# Work registry

Parent owns repository setup, toolchain, integration, README, planning and top-level CHANGELOG.md. Implementation workers use isolated worktrees and return scoped commits; do not overwrite other agents' work. No captures or credentials in Git.

| Worker | Role | Owned scope | Proof | State |
|---|---|---|---|---|
| receiver | build, later test critic | server/, tests/, requirements.txt | real HTTP capture, retries, fusion, browser, cleanup and exports | PRs 1 and 4 merged; 952952f |
| android | build, receiver test critic | android/ | debug APK, actual USB radio/depth, negative-control tests | PRs 2 and 3 merged; dc542a2 |
| radio_feasibility | research, change critic, visual checker | report only | primary sources, source refutation, UI screenshot, actual cloud sample | reviews complete; residuals in STATUS.md |

All workers report <=250 words, findings before claims. Parent verifies artifacts and reviews before integrating.

Recording/viewer continuation: parent integrates in managed worktree `C:/Users/sarth/.codex/worktrees/walkmap-android/WalkMap`, branch `work/recording-viewer`; original checkout holds real data/toolchain. PR 5 merged. Receiver worker completed static viewer, failure regressions and actual MP4 browser proof; Android worker completed sampled recording, failure-preservation fix, eight host tests, independent receiver tests and actual capture statistics; radio-feasibility worker completed independent code refutation and actual image/depth correspondence review. All implementation findings closed, physical endpoint accuracy remains open. Parent owns backend, recovery tests and docs. No captures or credentials are committed.

Initially managed worktree directories were outside writable roots, so workers used isolated clones under original checkout `.tools/receiver` and `.tools/android`. The parent later obtained the managed worktree as its writable workspace and populated it from main. Both checkouts now contain merged code. Live receiver source is currently the managed worktree; its WALKMAP_DATA points to original checkout data. Use STATUS.md for continuation. Planning/changelog changes are maintained by the parent only.
