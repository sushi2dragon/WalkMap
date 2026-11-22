# Work registry

Parent owns repository setup, toolchain, integration, README, planning and top-level CHANGELOG.md. Implementation workers use isolated worktrees and return scoped commits; do not overwrite other agents' work. No captures or credentials in Git.

| Worker | Role | Owned scope | Proof | State |
|---|---|---|---|---|
| receiver | build, later test critic | server/, tests/, requirements.txt | real HTTP capture, retries, fusion, browser, cleanup and exports | PRs 1 and 4 merged; 952952f |
| android | build, receiver test critic | android/ | debug APK, actual USB radio/depth, negative-control tests | PRs 2 and 3 merged; dc542a2 |
| radio_feasibility | research, change critic, visual checker | report only | primary sources, source refutation, UI screenshot, actual cloud sample | reviews complete; residuals in STATUS.md |

All workers report <=250 words, findings before claims. Parent verifies artifacts and reviews before integrating.

Recording/viewer continuation: parent integrates in managed worktree `C:/Users/sarth/.codex/worktrees/walkmap-android/WalkMap`, branch `work/recording-viewer`; original checkout holds real data/toolchain and deployed receiver. Receiver worker owns static viewer (69eafce, browser proof complete), Android worker owns sampled recording (957ec13, geometry-preservation follow-up active) and separately authored recording API tests (716788a). Radio-feasibility worker is read-only change critic (backend cache finding fixed, Android preservation finding being fixed, viewer review active). Parent owns backend, recovery tests and docs. No captures or credentials are committed.

Managed worktree directories were outside writable roots. Work continued in isolated local Git clones under ignored `.tools/receiver` and `.tools/android`, within the authorized project workspace. No overlapping write sets. The authoritative repository is `C:/Users/sarth/OneDrive/Desktop/projects/WalkMap`; do not resume work in the empty external worktree. Receiver reviewed in private PR https://github.com/sushi2dragon/WalkMap/pull/1. Planning/changelog changes are maintained by the parent only.
