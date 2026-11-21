# Work registry

Parent owns repository setup, toolchain, integration, README, planning and top-level CHANGELOG.md. Implementation workers use isolated worktrees and return scoped commits; do not overwrite other agents' work. No captures or credentials in Git.

| Worker | Role | Owned scope | Proof | State |
|---|---|---|---|---|
| receiver | build | server/, tests/, requirements.txt | real HTTP capture, retries, fusion and exports | queued |
| android | build | android/ | debug APK compiles, runtime capability gates | queued |
| research | explore | report only | primary-source feasibility and prior art | queued |

All workers report <=250 words, findings before claims. Parent verifies artifacts and reviews before integrating.
