---
name: review-sprint-results
description: Inspect sealed evaluation scores, intermediate checkpoint curves, and dev-vs-sealed overfitting gaps, then prepare an approved snapshot for human promotion.
---

# Review Sprint Results

1. Run `scripts/research-sprint.sh summarize --sprint <sprint_dir>` and read the latest `runs/<run_id>/morning_report.md` and `score_details.json`.
2. Compare:
   - `final_main` vs intermediate checkpoints (`t*m`) vs `methods/versions/v*`
   - `dev_score` in `methods/experiment_log.md` vs sealed `raw_score` (flag overfitting if dev rose while sealed dropped)
   - Slice metrics (e.g., unseen groups, latency budget)
3. Never auto-modify production code or official `SOT/SourceOfTruth.md`. Present the winning snapshot path and diff summary for explicit human approval.
