from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = REPO_ROOT / "plugins" / "research-sprint" / "scripts" / "ree_runner.py"
SPEC = importlib.util.spec_from_file_location("ree_runner", RUNNER_PATH)
assert SPEC and SPEC.loader
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class ResearchSprintTestCase(unittest.TestCase):
    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = runner.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_marketplace_registers_research_sprint(self) -> None:
        manifest = json.loads((REPO_ROOT / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8"))
        names = [p["name"] for p in manifest["plugins"]]
        self.assertEqual(["research-sprint"], names)
        plugin_json = json.loads(
            (REPO_ROOT / "plugins" / "research-sprint" / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        self.assertEqual("research-sprint", plugin_json["name"])

    def test_compute_ree_score_both_directions(self) -> None:
        # Higher is better: starter=0.5, upper=1.0
        unclipped, score = runner.compute_ree_score(0.75, 0.5, 1.0)
        self.assertAlmostEqual(0.5, unclipped)
        self.assertEqual(50.0, score)
        # Below starter clips to 0
        unclipped, score = runner.compute_ree_score(0.4, 0.5, 1.0)
        self.assertLess(unclipped, 0)
        self.assertEqual(0.0, score)
        # Lower is better: starter=10.0, upper=0.0
        unclipped, score = runner.compute_ree_score(2.5, 10.0, 0.0)
        self.assertAlmostEqual(0.75, unclipped)
        self.assertEqual(75.0, score)
        # Failed run -> 0
        self.assertEqual((None, 0.0), runner.compute_ree_score(None, 0.5, 1.0))

    def test_init_seal_grade_dry_run_and_summarize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sprint = root / "toy-sprint"
            store = root / "sealed-store"

            code, out, err = self.run_cli(["init", "--target", str(sprint), "--task-name", "toy", "--time-minutes", "15"])
            self.assertEqual(0, code, err)
            init_payload = json.loads(out)
            self.assertEqual("initialized", init_payload["status"])

            # Starter returns 0.5
            (sprint / "methods" / "starter" / "solve.py").write_text("VALUE = 0.5\n", encoding="utf-8")
            # Sealed grader reads VALUE from solve.py and compares with secret target in sealed_data.json
            (sprint / "sealed_staging" / "sealed_data.json").write_text(json.dumps({"target": 1.0}), encoding="utf-8")
            (sprint / "sealed_staging" / "grade.py").write_text(
                "import argparse, importlib.util, json\n"
                "from pathlib import Path\n"
                "p = argparse.ArgumentParser()\n"
                "p.add_argument('--method', required=True)\n"
                "p.add_argument('--data', required=True)\n"
                "p.add_argument('--output', required=True)\n"
                "a = p.parse_args()\n"
                "spec = importlib.util.spec_from_file_location('solve', Path(a.method) / 'solve.py')\n"
                "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n"
                "target = json.loads((Path(a.data) / 'sealed_data.json').read_text())['target']\n"
                "raw = max(0.0, 1.0 - abs(target - float(mod.VALUE)))\n"
                "Path(a.output).write_text(json.dumps({'ok': True, 'raw_score': raw}))\n",
                encoding="utf-8",
            )

            # Running before seal must fail closed
            code, _, err = self.run_cli(["run", "--sprint", str(sprint), "--dry-run"])
            self.assertNotEqual(0, code)
            self.assertIn("sealed_staging", err)

            # Seal encrypts outside workspace and deletes staging
            code, out, err = self.run_cli(["seal", "--sprint", str(sprint), "--sealed-store", str(store)])
            self.assertEqual(0, code, err)
            seal_payload = json.loads(out)
            self.assertEqual("sealed", seal_payload["status"])
            self.assertEqual(0.5, seal_payload["starter_raw_score"])
            self.assertFalse((sprint / "sealed_staging").exists())
            self.assertTrue(Path(seal_payload["encrypted_archive"]).exists())

            # Dry-run verifies Claude and Codex invocations
            code, out, err = self.run_cli(["run", "--sprint", str(sprint), "--agent", "claude", "--minutes", "20", "--dry-run"])
            self.assertEqual(0, code, err)
            dry = json.loads(out)
            self.assertEqual("dry_run", dry["status"])
            self.assertIn("WebSearch", dry["cmd"])
            self.assertEqual("900000", dry["env_overrides"]["API_TIMEOUT_MS"])

            code, out, err = self.run_cli(["run", "--sprint", str(sprint), "--agent", "codex", "--minutes", "20", "--dry-run"])
            self.assertEqual(0, code, err)
            dry_codex = json.loads(out)
            self.assertIn("workspace-write", dry_codex["cmd"])

            # Simulate improved method in main and a version snapshot
            (sprint / "methods" / "main" / "solve.py").write_text("VALUE = 0.85\n", encoding="utf-8")
            v1 = sprint / "methods" / "versions" / "v001_improved"
            v1.mkdir(parents=True)
            (v1 / "solve.py").write_text("VALUE = 0.90\n", encoding="utf-8")

            code, out, err = self.run_cli(["grade", "--sprint", str(sprint)])
            self.assertEqual(0, code, err)
            graded = json.loads(out)
            self.assertAlmostEqual(70.0, graded["final"]["ree_score"], places=1)
            self.assertEqual("v001_improved", graded["best_overall"]["name"])
            self.assertAlmostEqual(80.0, graded["best_overall"]["ree_score"], places=1)

            # Summarize prints markdown table
            code, out, err = self.run_cli(["summarize", "--sprint", str(sprint)])
            self.assertEqual(0, code, err)
            self.assertIn("v001_improved", out)


if __name__ == "__main__":
    unittest.main()
