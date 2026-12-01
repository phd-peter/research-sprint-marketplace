#!/usr/bin/env python3
"""REE-inspired local autonomous research sprint harness (stdlib only).

Subcommands:
  init       Scaffold a sprint workspace.
  seal       Measure starter/expert on sealed_staging, encrypt sealed data outside workspace, remove staging.
  run        Execute an autonomous Claude Code or Codex CLI sprint with checkpoints and post-run sealed grading.
  grade      Run sealed grading on a completed run directory (or a single method directory).
  summarize  Print a Markdown summary table across runs in a sprint workspace.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PROMPT_TEMPLATE = PLUGIN_ROOT / "prompts" / "ree-loop.md"
DEFAULT_SEALED_STORE = Path.home() / ".local" / "share" / "research-sprint" / "sealed"


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso_utc(ts: dt.datetime | None = None) -> str:
    return (ts or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_ree_score(raw: float | None, starter: float, upper_bound: float) -> tuple[float | None, float]:
    """Return (reward_unclipped, score_0_to_100). Works for both higher-is-better and lower-is-better."""
    if raw is None:
        return None, 0.0
    denom = upper_bound - starter
    if denom == 0:
        return 0.0, 0.0
    unclipped = (raw - starter) / denom
    clipped = min(1.0, max(0.0, unclipped))
    return round(unclipped, 6), round(100.0 * clipped, 2)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def copy_method_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".pytest_cache"),
    )


def default_sprint_config(task_name: str, time_minutes: int, agent: str) -> dict[str, Any]:
    return {
        "schema_version": "0.1.0",
        "sprint_id": f"{task_name}-{utc_now().strftime('%Y%m%d')}-{secrets.token_hex(3)}",
        "task_name": task_name,
        "metric": {
            "name": "primary_metric",
            "upper_bound": 1.0,
            "higher_is_better": True,
        },
        "python_executable": sys.executable,
        "self_check_command": "python3 spec/self_check.py --method methods/main --data data/dev",
        "grade_timeout_seconds": 300,
        "default_agent": agent,
        "default_time_minutes": time_minutes,
        "checkpoints_minutes": sorted({max(1, time_minutes // 3), max(2, (2 * time_minutes) // 3), time_minutes}),
        "sealed_store": str(DEFAULT_SEALED_STORE),
    }


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.target).expanduser().resolve()
    if target.exists() and any(target.iterdir()) and not args.force:
        print(f"ERROR: Target directory exists and is not empty: {target}", file=sys.stderr)
        return 2

    task_name = args.task_name or target.name
    for rel in (
        "spec",
        "data/dev",
        "methods/starter",
        "methods/main",
        "methods/versions",
        "runs",
        "sealed_staging",
    ):
        (target / rel).mkdir(parents=True, exist_ok=True)

    cfg = default_sprint_config(task_name, args.time_minutes, args.agent)
    save_json(target / "spec" / "sprint.json", cfg)

    task_md = target / "spec" / "TASK.md"
    if not task_md.exists() or args.force:
        task_md.write_text(
            f"# Research Sprint Task: {task_name}\n\n"
            "## Objective\nDescribe the research problem, input/output contract, and metric.\n\n"
            "## Interface Contract\nSpecify the exact entrypoint under `methods/main/`.\n\n"
            "## Self-Check\nRun the local check command on `data/dev/`.\n\n"
            "## Rules\n- Modify only `methods/main/`.\n- Do not hardcode answers or use network.\n",
            encoding="utf-8",
        )

    exp_log = target / "methods" / "experiment_log.md"
    if not exp_log.exists() or args.force:
        exp_log.write_text(
            f"# Experiment Log — {task_name}\n\n"
            "## Generalization Protocol\n(Decide early and record here before iterating.)\n\n"
            "## Iterations\n\n"
            "| version | parent | elapsed_min | hypothesis_and_change | dev_score | val_score | latency_ms | status |\n"
            "|---|---|---:|---|---:|---:|---:|---|\n",
            encoding="utf-8",
        )

    out = {"status": "initialized", "target": str(target), "sprint_id": cfg["sprint_id"]}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def run_grader(
    python_exe: str,
    grader_script: Path,
    method_dir: Path,
    data_dir: Path,
    timeout_s: int,
) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(prefix="ree-grade-", suffix=".json", delete=False) as tf:
        out_path = Path(tf.name)
    try:
        t0 = time.perf_counter()
        proc = subprocess.run(
            [python_exe, str(grader_script), "--method", str(method_dir), "--data", str(data_dir), "--output", str(out_path)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        elapsed = round(time.perf_counter() - t0, 3)
        if proc.returncode != 0:
            return {
                "ok": False,
                "raw_score": None,
                "elapsed_seconds": elapsed,
                "error": f"grader exit {proc.returncode}: {(proc.stderr or proc.stdout)[-800:].strip()}",
            }
        payload = json.loads(out_path.read_text(encoding="utf-8"))
        if "raw_score" not in payload:
            return {
                "ok": False,
                "raw_score": None,
                "elapsed_seconds": elapsed,
                "error": "grader output JSON missing 'raw_score'",
            }
        payload.setdefault("ok", True)
        payload["elapsed_seconds"] = elapsed
        return payload
    except subprocess.TimeoutExpired:
        return {"ok": False, "raw_score": None, "elapsed_seconds": timeout_s, "error": f"grader timeout after {timeout_s}s"}
    except Exception as exc:
        return {"ok": False, "raw_score": None, "elapsed_seconds": 0.0, "error": f"grader exception: {exc}"}
    finally:
        out_path.unlink(missing_ok=True)


def encrypt_directory(src_dir: Path, enc_path: Path, key_path: Path) -> dict[str, str]:
    enc_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.parent.mkdir(parents=True, exist_ok=True)

    # Generate random hex key with strict 0600 permissions
    key_bytes = secrets.token_hex(32).encode("ascii") + b"\n"
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, key_bytes)
    finally:
        os.close(fd)
    os.chmod(key_path, 0o600)

    with tempfile.NamedTemporaryFile(prefix="ree-seal-", suffix=".tar.gz", delete=False) as tf:
        tar_path = Path(tf.name)
    try:
        with tarfile.open(tar_path, "w:gz") as tar:
            for item in sorted(src_dir.iterdir()):
                tar.add(item, arcname=item.name)
        plain_sha = sha256_file(tar_path)
        proc = subprocess.run(
            [
                "openssl",
                "enc",
                "-aes-256-cbc",
                "-pbkdf2",
                "-salt",
                "-in",
                str(tar_path),
                "-out",
                str(enc_path),
                "-pass",
                f"file:{key_path}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"openssl encrypt failed: {proc.stderr.strip()}")
        os.chmod(enc_path, 0o600)
        enc_sha = sha256_file(enc_path)
        return {"archive_sha256": plain_sha, "encrypted_sha256": enc_sha}
    finally:
        tar_path.unlink(missing_ok=True)


def decrypt_archive_to(enc_path: Path, key_path: Path, expected_enc_sha: str, dest_dir: Path) -> None:
    if not enc_path.exists() or not key_path.exists():
        raise FileNotFoundError(f"Sealed archive or key missing: {enc_path}")
    actual_sha = sha256_file(enc_path)
    if expected_enc_sha and actual_sha != expected_enc_sha:
        raise ValueError(f"Sealed archive SHA-256 mismatch: expected {expected_enc_sha}, got {actual_sha}")

    with tempfile.NamedTemporaryFile(prefix="ree-unseal-", suffix=".tar.gz", delete=False) as tf:
        tar_path = Path(tf.name)
    try:
        proc = subprocess.run(
            [
                "openssl",
                "enc",
                "-d",
                "-aes-256-cbc",
                "-pbkdf2",
                "-in",
                str(enc_path),
                "-out",
                str(tar_path),
                "-pass",
                f"file:{key_path}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"openssl decrypt failed: {proc.stderr.strip()}")
        with tarfile.open(tar_path, "r:gz") as tar:
            tar.extractall(dest_dir, filter="data")
    finally:
        tar_path.unlink(missing_ok=True)


def cmd_seal(args: argparse.Namespace) -> int:
    sprint = Path(args.sprint).expanduser().resolve()
    cfg = load_json(sprint / "spec" / "sprint.json")
    staging = sprint / "sealed_staging"
    grader = staging / "grade.py"
    starter = sprint / "methods" / "starter"
    main_dir = sprint / "methods" / "main"

    if not staging.exists() or not grader.exists():
        print(f"ERROR: sealed_staging/grade.py not found in {sprint}", file=sys.stderr)
        return 2
    if not starter.exists() or not any(starter.iterdir()):
        print(f"ERROR: methods/starter/ is empty in {sprint}", file=sys.stderr)
        return 2

    python_exe = cfg.get("python_executable") or sys.executable
    timeout_s = int(cfg.get("grade_timeout_seconds", 300))

    # Measure starter on sealed_staging before encrypting
    starter_eval = run_grader(python_exe, grader, starter, staging, timeout_s)
    if not starter_eval.get("ok") or starter_eval.get("raw_score") is None:
        print(f"ERROR: Starter failed sealed grading: {starter_eval}", file=sys.stderr)
        return 3

    expert_dir = sprint / "methods" / "expert"
    expert_eval = None
    if expert_dir.exists() and any(expert_dir.iterdir()):
        expert_eval = run_grader(python_exe, grader, expert_dir, staging, timeout_s)

    # Ensure methods/main has starter copy if empty
    if not main_dir.exists() or not any(main_dir.iterdir()):
        copy_method_tree(starter, main_dir)
    v0 = sprint / "methods" / "versions" / "v000_starter"
    if not v0.exists():
        copy_method_tree(starter, v0)

    store_root = Path(args.sealed_store or cfg.get("sealed_store") or DEFAULT_SEALED_STORE).expanduser().resolve()
    sprint_id = cfg["sprint_id"]
    enc_path = store_root / sprint_id / "sealed.tar.gz.enc"
    key_path = store_root / sprint_id / "sealed.key"
    hashes = encrypt_directory(staging, enc_path, key_path)

    upper = float(cfg["metric"]["upper_bound"])
    starter_raw = float(starter_eval["raw_score"])
    expert_score = None
    if expert_eval and expert_eval.get("ok") and expert_eval.get("raw_score") is not None:
        _, expert_score = compute_ree_score(float(expert_eval["raw_score"]), starter_raw, upper)

    manifest = {
        "sprint_id": sprint_id,
        "sealed_at_utc": iso_utc(),
        "encrypted_archive": str(enc_path),
        "key_file": str(key_path),
        **hashes,
        "metric": cfg["metric"],
        "starter_sealed": starter_eval,
        "expert_sealed": expert_eval,
        "expert_ree_score": expert_score,
    }
    save_json(sprint / "spec" / "seal_manifest.json", manifest)

    if not args.keep_staging:
        shutil.rmtree(staging)

    print(
        json.dumps(
            {
                "status": "sealed",
                "sprint_id": sprint_id,
                "starter_raw_score": starter_raw,
                "upper_bound": upper,
                "expert_ree_score": expert_score,
                "encrypted_archive": str(enc_path),
                "staging_removed": not args.keep_staging,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_agent_invocation(
    agent: str,
    sprint: Path,
    model: str | None,
    effort: str,
) -> tuple[list[str], dict[str, str]]:
    env = os.environ.copy()
    if agent == "claude":
        cmd = [
            "claude",
            "-p",
            "-",
            "--output-format",
            "stream-json",
            "--verbose",
            "--permission-mode",
            "bypassPermissions",
            "--disallowedTools",
            "WebSearch",
            "WebFetch",
            "--no-chrome",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--effort",
            effort,
        ]
        if model:
            cmd.extend(["--model", model])
        # REE long-run resilience settings (from TokenWave-AI/REE configs/claude-opus-5-5.yaml)
        env.update(
            {
                "API_TIMEOUT_MS": "900000",
                "CLAUDE_CODE_MAX_RETRIES": "60",
                "CLAUDE_CODE_RETRY_WATCHDOG": "1",
            }
        )
        return cmd, env
    if agent == "codex":
        cmd = [
            "codex",
            "exec",
            "--sandbox",
            "workspace-write",
            "--cd",
            str(sprint),
            "-c",
            'web_search="disabled"',
            "-c",
            f'model_reasoning_effort="{effort}"',
            "-",
        ]
        if model:
            cmd.extend(["--model", model])
        return cmd, env
    raise ValueError(f"Unsupported agent: {agent}")


def render_prompt(sprint: Path, cfg: dict[str, Any], minutes: int, started: dt.datetime, deadline: dt.datetime) -> str:
    template = PROMPT_TEMPLATE.read_text(encoding="utf-8")
    task_spec = (sprint / "spec" / "TASK.md").read_text(encoding="utf-8")
    return template.format(
        time_budget_minutes=minutes,
        started_at_utc=iso_utc(started),
        deadline_utc=iso_utc(deadline),
        workspace_root=str(sprint),
        main_dir=str(sprint / "methods" / "main"),
        starter_dir=str(sprint / "methods" / "starter"),
        dev_data_dir=str(sprint / "data" / "dev"),
        versions_dir=str(sprint / "methods" / "versions"),
        log_path=str(sprint / "methods" / "experiment_log.md"),
        self_check_cmd=cfg.get("self_check_command", ""),
        task_spec=task_spec,
    )


def grade_run_artifacts(sprint: Path, run_dir: Path, include_versions: bool = True) -> dict[str, Any]:
    cfg = load_json(sprint / "spec" / "sprint.json")
    manifest = load_json(sprint / "spec" / "seal_manifest.json")
    python_exe = cfg.get("python_executable") or sys.executable
    timeout_s = int(cfg.get("grade_timeout_seconds", 300))
    starter_raw = float(manifest["starter_sealed"]["raw_score"])
    upper_bound = float(cfg["metric"]["upper_bound"])

    targets: list[tuple[str, str, Path]] = []
    # Checkpoints
    cp_root = run_dir / "checkpoints"
    if cp_root.exists():
        for cp in sorted(cp_root.iterdir()):
            if cp.is_dir():
                targets.append(("checkpoint", cp.name, cp))
    # Final main
    final_dir = run_dir / "final_main"
    if final_dir.exists():
        targets.append(("final", "final_main", final_dir))
    else:
        targets.append(("final", "methods_main", sprint / "methods" / "main"))

    # Logged versions
    if include_versions:
        versions_root = sprint / "methods" / "versions"
        if versions_root.exists():
            for vdir in sorted(versions_root.iterdir()):
                if vdir.is_dir():
                    targets.append(("version", vdir.name, vdir))

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="ree-unsealed-") as tmp:
        sealed_dir = Path(tmp)
        decrypt_archive_to(
            Path(manifest["encrypted_archive"]),
            Path(manifest["key_file"]),
            manifest.get("encrypted_sha256", ""),
            sealed_dir,
        )
        grader = sealed_dir / "grade.py"
        for kind, name, mdir in targets:
            res = run_grader(python_exe, grader, mdir, sealed_dir, timeout_s)
            unclipped, ree_score = compute_ree_score(
                float(res["raw_score"]) if res.get("ok") and res.get("raw_score") is not None else None,
                starter_raw,
                upper_bound,
            )
            results.append(
                {
                    "kind": kind,
                    "name": name,
                    "path": str(mdir),
                    "ok": bool(res.get("ok")),
                    "raw_score": res.get("raw_score"),
                    "reward_unclipped": unclipped,
                    "ree_score": ree_score,
                    "elapsed_seconds": res.get("elapsed_seconds"),
                    "details": {k: v for k, v in res.items() if k not in {"ok", "raw_score", "elapsed_seconds", "error"}},
                    "error": res.get("error"),
                }
            )

    final_entry = next((r for r in results if r["kind"] == "final"), None)
    best_entry = max(results, key=lambda r: (r["ree_score"], r["raw_score"] or -1e9)) if results else None

    summary = {
        "sprint_id": cfg["sprint_id"],
        "task_name": cfg["task_name"],
        "run_id": run_dir.name,
        "graded_at_utc": iso_utc(),
        "metric": cfg["metric"],
        "starter_raw_score": starter_raw,
        "upper_bound": upper_bound,
        "expert_ree_score": manifest.get("expert_ree_score"),
        "final": final_entry,
        "best_overall": best_entry,
        "evaluations": results,
    }
    save_json(run_dir / "score_details.json", summary)
    write_morning_report(sprint, run_dir, summary)
    return summary


def write_morning_report(sprint: Path, run_dir: Path, summary: dict[str, Any]) -> None:
    meta_path = run_dir / "run_meta.json"
    meta = load_json(meta_path) if meta_path.exists() else {}
    final = summary.get("final") or {}
    best = summary.get("best_overall") or {}
    lines = [
        f"# Research Sprint Report — {summary['task_name']} (`{summary['run_id']}`)",
        "",
        f"- **Agent**: `{meta.get('agent', 'manual')}` (model: `{meta.get('model') or 'default'}`, effort: `{meta.get('effort', '-')}`)",
        f"- **Time Budget**: {meta.get('time_minutes', '-')} min (actual: {meta.get('actual_minutes', '-')} min, status: `{meta.get('exit_reason', 'graded')}`)",
        f"- **Metric**: `{summary['metric']['name']}` | Starter (0): `{summary['starter_raw_score']}` | Upper bound (100): `{summary['upper_bound']}`",
        f"- **Final (`methods/main`)**: raw=`{final.get('raw_score')}` · **REE Score = `{final.get('ree_score')}` / 100**",
        f"- **Best Evaluated Snapshot**: `{best.get('name')}` (`{best.get('kind')}`) · raw=`{best.get('raw_score')}` · **REE Score = `{best.get('ree_score')}` / 100**",
        "",
        "## Sealed Evaluation Table",
        "",
        "| Kind | Name | OK | Raw Score | REE Score (0–100) | Eval Time (s) | Notes |",
        "|---|---|---|---:|---:|---:|---|",
    ]
    for ev in summary["evaluations"]:
        note = ev.get("error") or ""
        if not note and ev.get("details"):
            # Show compact key metrics if present
            compact = []
            for k in ("hit_at_1", "hit_at_10", "unseen_mrr10", "ms_per_query"):
                if k in ev["details"]:
                    compact.append(f"{k}={ev['details'][k]}")
            note = ", ".join(compact)
        lines.append(
            f"| {ev['kind']} | `{ev['name']}` | {'yes' if ev['ok'] else 'NO'} | {ev['raw_score']} | **{ev['ree_score']}** | {ev['elapsed_seconds']} | {note} |"
        )

    exp_log = sprint / "methods" / "experiment_log.md"
    if exp_log.exists():
        log_text = exp_log.read_text(encoding="utf-8").strip()
        lines.extend(["", "## Agent Experiment Log (`methods/experiment_log.md`)", "", log_text])

    (run_dir / "morning_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def cmd_run(args: argparse.Namespace) -> int:
    sprint = Path(args.sprint).expanduser().resolve()
    cfg = load_json(sprint / "spec" / "sprint.json")

    if (sprint / "sealed_staging").exists():
        print("ERROR: sealed_staging/ still exists in sprint workspace. Run `seal` first.", file=sys.stderr)
        return 2
    if not (sprint / "spec" / "seal_manifest.json").exists():
        print("ERROR: spec/seal_manifest.json missing. Run `seal` first.", file=sys.stderr)
        return 2

    agent = args.agent or cfg.get("default_agent", "claude")
    minutes = int(args.minutes or cfg.get("default_time_minutes", 30))
    effort = args.effort or "high"
    model = args.model

    if args.checkpoints:
        checkpoints = sorted({int(x.strip()) for x in args.checkpoints.split(",") if x.strip()})
    else:
        checkpoints = [m for m in cfg.get("checkpoints_minutes", []) if 0 < m <= minutes]
        if minutes not in checkpoints:
            checkpoints.append(minutes)
        checkpoints = sorted(set(checkpoints))

    started = utc_now()
    deadline = started + dt.timedelta(minutes=minutes)
    run_id = f"{started.strftime('%Y%m%d_%H%M%S')}_{agent}_{minutes}m"
    run_dir = sprint / "runs" / run_id

    prompt_text = render_prompt(sprint, cfg, minutes, started, deadline)
    cmd, env = build_agent_invocation(agent, sprint, model, effort)

    if args.dry_run:
        print(
            json.dumps(
                {
                    "status": "dry_run",
                    "run_id": run_id,
                    "agent": agent,
                    "minutes": minutes,
                    "checkpoints_minutes": checkpoints,
                    "cmd": cmd,
                    "env_overrides": {k: env[k] for k in ("API_TIMEOUT_MS", "CLAUDE_CODE_MAX_RETRIES", "CLAUDE_CODE_RETRY_WATCHDOG") if k in env},
                    "prompt_chars": len(prompt_text),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "rendered_prompt.md").write_text(prompt_text, encoding="utf-8")
    (run_dir / "checkpoints").mkdir(exist_ok=True)

    meta = {
        "run_id": run_id,
        "sprint_id": cfg["sprint_id"],
        "agent": agent,
        "model": model,
        "effort": effort,
        "time_minutes": minutes,
        "checkpoints_minutes": checkpoints,
        "started_at_utc": iso_utc(started),
        "deadline_utc": iso_utc(deadline),
        "cmd": cmd,
    }
    save_json(run_dir / "run_meta.json", meta)

    stop_event = threading.Event()
    t_start = time.monotonic()

    def checkpoint_loop() -> None:
        done: set[int] = set()
        while not stop_event.is_set():
            elapsed_min = (time.monotonic() - t_start) / 60.0
            for cp_min in checkpoints:
                if cp_min not in done and elapsed_min >= cp_min:
                    done.add(cp_min)
                    try:
                        copy_method_tree(sprint / "methods" / "main", run_dir / "checkpoints" / f"t{cp_min:03d}m")
                    except Exception:
                        pass
            stop_event.wait(5.0)

    cp_thread = threading.Thread(target=checkpoint_loop, daemon=True)
    cp_thread.start()

    log_path = run_dir / "agent.log"
    exit_reason = "completed"
    returncode = 0
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            cmd,
            cwd=str(sprint),
            env=env,
            stdin=subprocess.PIPE,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        assert proc.stdin is not None
        proc.stdin.write(prompt_text)
        proc.stdin.close()
        try:
            returncode = proc.wait(timeout=minutes * 60)
            if returncode != 0:
                exit_reason = f"nonzero_exit_{returncode}"
        except subprocess.TimeoutExpired:
            exit_reason = "timeout"
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
            returncode = -15

    stop_event.set()
    cp_thread.join(timeout=5.0)

    actual_min = round((time.monotonic() - t_start) / 60.0, 2)
    copy_method_tree(sprint / "methods" / "main", run_dir / "final_main")
    meta.update(
        {
            "finished_at_utc": iso_utc(),
            "actual_minutes": actual_min,
            "returncode": returncode,
            "exit_reason": exit_reason,
        }
    )
    save_json(run_dir / "run_meta.json", meta)

    summary = grade_run_artifacts(sprint, run_dir, include_versions=not args.skip_versions)
    print(
        json.dumps(
            {
                "status": "finished",
                "run_id": run_id,
                "exit_reason": exit_reason,
                "actual_minutes": actual_min,
                "final_raw_score": (summary.get("final") or {}).get("raw_score"),
                "final_ree_score": (summary.get("final") or {}).get("ree_score"),
                "best_snapshot": (summary.get("best_overall") or {}).get("name"),
                "best_ree_score": (summary.get("best_overall") or {}).get("ree_score"),
                "report": str(run_dir / "morning_report.md"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_grade(args: argparse.Namespace) -> int:
    sprint = Path(args.sprint).expanduser().resolve()
    if args.run_id:
        run_dir = sprint / "runs" / args.run_id
    else:
        run_dir = sprint / "runs" / f"manual_{utc_now().strftime('%Y%m%d_%H%M%S')}"
        run_dir.mkdir(parents=True, exist_ok=True)
        src = Path(args.method).expanduser().resolve() if args.method else (sprint / "methods" / "main")
        copy_method_tree(src, run_dir / "final_main")

    summary = grade_run_artifacts(sprint, run_dir, include_versions=not args.skip_versions)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_summarize(args: argparse.Namespace) -> int:
    sprint = Path(args.sprint).expanduser().resolve()
    runs_dir = sprint / "runs"
    rows = []
    if runs_dir.exists():
        for sd in sorted(runs_dir.glob("*/score_details.json")):
            data = load_json(sd)
            meta_p = sd.parent / "run_meta.json"
            meta = load_json(meta_p) if meta_p.exists() else {}
            final = data.get("final") or {}
            best = data.get("best_overall") or {}
            rows.append(
                (
                    data["run_id"],
                    meta.get("agent", "manual"),
                    str(meta.get("actual_minutes", "-")),
                    str(data.get("starter_raw_score")),
                    str(final.get("raw_score")),
                    f"{final.get('ree_score', 0.0):.2f}",
                    f"{best.get('name', '-')} ({best.get('ree_score', 0.0):.2f})",
                )
            )
    if not rows:
        print("No graded runs found.")
        return 0
    print("| Run ID | Agent | Min | Starter Raw | Final Raw | Final REE | Best Snapshot (REE) |")
    print("|---|---|---:|---:|---:|---:|---|")
    for r in rows:
        print("| " + " | ".join(r) + " |")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="REE-inspired autonomous research sprint harness")
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Scaffold a sprint workspace")
    p_init.add_argument("--target", required=True)
    p_init.add_argument("--task-name", default=None)
    p_init.add_argument("--time-minutes", type=int, default=30)
    p_init.add_argument("--agent", choices=["claude", "codex"], default="claude")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_seal = sub.add_parser("seal", help="Measure starter on sealed data, encrypt sealed archive, remove staging")
    p_seal.add_argument("--sprint", required=True)
    p_seal.add_argument("--sealed-store", default=None)
    p_seal.add_argument("--keep-staging", action="store_true")
    p_seal.set_defaults(func=cmd_seal)

    p_run = sub.add_parser("run", help="Run autonomous research loop and grade on sealed data")
    p_run.add_argument("--sprint", required=True)
    p_run.add_argument("--agent", choices=["claude", "codex"], default=None)
    p_run.add_argument("--minutes", type=int, default=None)
    p_run.add_argument("--model", default=None)
    p_run.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default="high")
    p_run.add_argument("--checkpoints", default=None, help="Comma-separated checkpoint minutes, e.g. 10,20,30")
    p_run.add_argument("--skip-versions", action="store_true")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_grade = sub.add_parser("grade", help="Grade a run or method directory on sealed data")
    p_grade.add_argument("--sprint", required=True)
    p_grade.add_argument("--run-id", default=None)
    p_grade.add_argument("--method", default=None)
    p_grade.add_argument("--skip-versions", action="store_true")
    p_grade.set_defaults(func=cmd_grade)

    p_sum = sub.add_parser("summarize", help="Summarize graded runs in a sprint workspace")
    p_sum.add_argument("--sprint", required=True)
    p_sum.set_defaults(func=cmd_summarize)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
