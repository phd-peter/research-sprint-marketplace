---
name: init-research-sprint
description: Initialize an isolated REE-style autonomous research sprint workspace with dev/sealed separation, starter baseline, experiment log, and version snapshots.
---

# Init Research Sprint

Use `scripts/ree_runner.py init` to create a new autonomous research sprint workspace.

## Rules
1. Never initialize inside `SOT/`, `02_SOURCE/`, or `04_OUTPUT/` of a `project-workflow-template` workspace. Inside a formal project, place the sprint under `03_WORK/WNN_yyyy-mm-dd_topic/sprint/`.
2. After scaffolding, populate:
   - `spec/TASK.md` (clear contract, metric, latency/resource limits, forbidden shortcuts)
   - `spec/sprint.json` (metric upper bound, `python_executable`, `self_check_command`)
   - `data/dev/` (agent-visible development instances)
   - `methods/starter/` (clean baseline method)
   - `sealed_staging/` (`grade.py` + sealed hold-out instances)
3. Proceed to `$seal-and-run-sprint` before starting any autonomous agent.
