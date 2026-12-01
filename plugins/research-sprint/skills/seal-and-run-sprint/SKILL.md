---
name: seal-and-run-sprint
description: Measure starter baseline on sealed data, encrypt sealed_staging outside the workspace, and run a time-boxed Claude Code or Codex CLI autonomous research sprint.
---

# Seal and Run Sprint

## Steps
1. Seal the hold-out test set and grader:
   ```zsh
   scripts/research-sprint.sh seal --sprint <sprint_dir>
   ```
   Verify `sealed_staging/` was removed and `spec/seal_manifest.json` recorded the starter score and SHA-256 checksums.
2. Preview the exact agent command before launching:
   ```zsh
   scripts/research-sprint.sh run --sprint <sprint_dir> --agent claude --minutes 30 --dry-run
   ```
3. Launch the autonomous sprint:
   ```zsh
   scripts/research-sprint.sh run --sprint <sprint_dir> --agent claude --minutes 30
   ```
   The runner snapshots intermediate checkpoints, enforces the hard timeout, decrypts the sealed archive into an ephemeral directory only after the agent exits, and writes `runs/<run_id>/morning_report.md`.
