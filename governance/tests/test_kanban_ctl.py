#!/usr/bin/env python3
"""Tests for the hybrid Kanban governance controller."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "governance" / "kanban_ctl.py"

CONFIG = {
    "schema_version": 1,
    "watch": {
        "roots": ["."],
        "exclude_prefixes": [
            "AGENTS.md",
            "governance/board.json",
            "governance/snapshot.json",
            "governance/events.jsonl",
            "governance/BOARD.md",
            "governance/.lock",
            "governance/.tmp/",
            "governance/evidence/",
            "governance/__pycache__/",
        ],
        "exclude_components": [".git", "__pycache__"],
        "exclude_suffixes": [".pyc"],
        "max_file_bytes": 1048576,
    },
}


def task(
    tid: str,
    *,
    state: str = "TO DO",
    impact: str = "high",
    deps=None,
    mode: str = "manual",
    criteria=None,
    command=None,
    expected_exit: int = 0,
    requires_task=None,
    test_id=None,
) -> dict:
    deps = deps or []
    normalized_deps = []
    for dep in deps:
        if isinstance(dep, str):
            normalized_deps.append({"id": dep, "min_state": "TEST-DONE"})
        else:
            normalized_deps.append(dep)
    criteria = criteria or ["criterio A"]
    verification = {
        "mode": mode,
        "test_id": test_id or ("%s-test" % tid),
        "criteria": list(criteria),
        "requires_task": requires_task,
        "timeout_seconds": 20,
    }
    if mode == "command":
        verification["command"] = command if command is not None else "true"
        verification["expected_exit"] = expected_exit
    return {
        "id": tid,
        "title": "Tarefa %s" % tid,
        "state": state,
        "impact": impact,
        "dependencies": normalized_deps,
        "notes": "fixture",
        "verification": verification,
    }


class GovernanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = Path(self._tmp.name)
        self.root = self.tmpdir / "repo"
        (self.root / "governance").mkdir(parents=True)
        (self.root / "src").mkdir()
        (self.root / "src" / "a.txt").write_text("v1\n", encoding="utf-8")
        self.write_json("governance/config.json", CONFIG)
        self.set_tasks([task("K01")])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_json(self, rel: str, data) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def set_tasks(self, tasks) -> None:
        self.write_json(
            "governance/board.json",
            {
                "schema_version": 1,
                "board": "test",
                "updated_at": "2026-01-01T00:00:00Z",
                "revalidation": {},
                "tasks": tasks,
            },
        )

    def read_board(self) -> dict:
        return json.loads((self.root / "governance" / "board.json").read_text(encoding="utf-8"))

    def task_state(self, tid: str) -> str:
        for t in self.read_board()["tasks"]:
            if t["id"] == tid:
                return t["state"]
        raise AssertionError("task not found: %s" % tid)

    def cli(self, *args):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(self.root), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = None
        return proc.returncode, data, proc.stdout + proc.stderr

    def revalidate(self, reason: str = "test fixture"):
        code, data, raw = self.cli("revalidate", "--reason", reason)
        self.assertEqual(code, 0, raw)
        self.assertTrue(data["ok"], raw)
        return data

    def make_evidence(self, tid: str, criteria, *, result="pass", checks=None, artifacts=None, test_id=None):
        checks = checks if checks is not None else [
            {"criterion": c, "expected": "ok", "observed": "observed ok", "passed": result == "pass"}
            for c in criteria
        ]
        return {
            "task_id": tid,
            "test_id": test_id or ("%s-test" % tid),
            "result": result,
            "tested_at": "2026-12-23T15:00:00Z",
            "tester": "unittest",
            "checks": checks,
            "artifacts": artifacts or [],
        }

    # ------------------------------------------------------------------
    def test_real_board_valid_and_topological_order(self):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(REPO_ROOT), "order", "--format", "json"],
            capture_output=True, text=True, check=False,
        )
        data = json.loads(proc.stdout)
        code = proc.returncode
        raw = proc.stdout + proc.stderr
        self.assertEqual(code, 0, raw)
        ids = [row["id"] for row in data]
        board = json.loads((REPO_ROOT / "governance" / "board.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ids), len(board["tasks"]))
        by_id = {t["id"]: t for t in board["tasks"]}
        for row in data:
            for dep in by_id[row["id"]]["dependencies"]:
                self.assertLess(ids.index(dep["id"]), ids.index(row["id"]),
                                "dependency order violated: %s before %s" % (dep["id"], row["id"]))

    def test_sha256_edit_create_board_and_revalidation_gate(self):
        self.revalidate()
        code, data, raw = self.cli("check")
        self.assertEqual(code, 0, raw)
        self.assertTrue(data["clean"], raw)
        code, gate, raw = self.cli("gate")
        self.assertEqual(code, 0, raw)
        self.assertEqual(gate["action"], "START")
        self.assertEqual(gate["task_id"], "K01")

        # edit -> dirty -> transition blocked
        (self.root / "src" / "a.txt").write_text("v2\n", encoding="utf-8")
        code, data, raw = self.cli("check")
        self.assertEqual(code, 2, raw)
        self.assertIn("src/a.txt", data["snapshot"]["modified"])
        code, gate, raw = self.cli("gate")
        self.assertEqual(gate["action"], "REVALIDATE")
        code, data, raw = self.cli("event", "--task", "K01", "--event", "start")
        self.assertEqual(code, 2, raw)
        self.assertIn("REVALIDATE_REQUIRED", data["errors"][0])
        self.assertEqual(self.task_state("K01"), "TO DO")
        self.revalidate("edited a.txt")
        self.assertEqual(self.cli("gate")[1]["action"], "START")

        # creation -> dirty -> revalidate
        (self.root / "src" / "new.txt").write_text("created\n", encoding="utf-8")
        code, data, raw = self.cli("check")
        self.assertEqual(code, 2, raw)
        self.assertIn("src/new.txt", data["snapshot"]["added"])
        self.revalidate("created new.txt")

        # external board edit -> board_modified dirty -> revalidate
        board_path = self.root / "governance" / "board.json"
        board_path.write_text(board_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        code, data, raw = self.cli("check")
        self.assertEqual(code, 2, raw)
        self.assertTrue(data["snapshot"]["board_modified"], raw)
        self.revalidate("external board review")
        self.assertEqual(self.cli("check")[0], 0)

    def test_manual_falsifiable_test_event_driven_and_accept(self):
        criteria = ["check A", "check B"]
        self.set_tasks([task("K01", criteria=criteria)])
        self.revalidate()
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "start")[0], 0)
        self.assertEqual(self.task_state("K01"), "DOING")
        self.assertEqual(self.cli("gate")[1]["action"], "SUBMIT_TEST")
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "submit_test")[0], 0)
        self.assertEqual(self.task_state("K01"), "DO-TEST")
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "RUN_TEST_MANUAL")
        self.assertEqual(gate["task_id"], "K01")

        # evidence template has all criteria
        code, tpl, raw = self.cli("template", "--task", "K01")
        self.assertEqual(code, 0, raw)
        self.assertEqual([c["criterion"] for c in tpl["checks"]], criteria)

        # invalid evidence (missing criterion + artifact hash mismatch) rejected
        ev_path = self.tmpdir / "ev.json"
        bad = self.make_evidence("K01", criteria, checks=[
            {"criterion": "check A", "expected": "x", "observed": "y", "passed": True}
        ], artifacts=[{"path": "src/a.txt", "sha256": "0" * 64}])
        ev_path.write_text(json.dumps(bad), encoding="utf-8")
        code, data, raw = self.cli("run-test", "--task", "K01", "--evidence", str(ev_path))
        self.assertEqual(code, 3, raw)
        self.assertEqual(self.task_state("K01"), "DO-TEST")

        # valid failing evidence -> TEST-ERROR, gate RETRY
        fail = self.make_evidence("K01", criteria, result="fail", checks=[
            {"criterion": "check A", "expected": "x", "observed": "y", "passed": True},
            {"criterion": "check B", "expected": "x", "observed": "z", "passed": False},
        ])
        ev_path.write_text(json.dumps(fail), encoding="utf-8")
        code, data, raw = self.cli("run-test", "--task", "K01", "--evidence", str(ev_path))
        self.assertEqual(code, 1, raw)
        self.assertEqual(data["to_state"], "TEST-ERROR")
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "RETRY")
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "retry")[0], 0)
        self.assertEqual(self.task_state("K01"), "DOING")
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "submit_test")[0], 0)

        # valid passing evidence with verified artifact hash -> TEST-DONE -> ACCEPT -> DONE
        artifact = self.root / "src" / "artifact.txt"
        artifact.write_text("artifact\n", encoding="utf-8")
        self.revalidate("artifact created before evidence")
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        good = self.make_evidence("K01", criteria, artifacts=[
            {"path": "src/artifact.txt", "sha256": digest}
        ])
        good_path = self.tmpdir / "good-evidence.json"
        good_path.write_text(json.dumps(good), encoding="utf-8")
        code, data, raw = self.cli("run-test", "--task", "K01", "--evidence", str(good_path))
        self.assertEqual(code, 0, raw)
        self.assertEqual(self.task_state("K01"), "TEST-DONE")
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "ACCEPT")
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "accept")[0], 0)
        self.assertEqual(self.task_state("K01"), "DONE")
        self.assertEqual(self.cli("gate")[1]["action"], "COMPLETE")

        # events log records test/transition events
        events = [json.loads(line) for line in (self.root / "governance" / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        types = [e["type"] for e in events]
        self.assertIn("revalidate", types)
        self.assertIn("status_event", types)
        self.assertIn("test_run", types)

    def test_gate_driven_start_and_wip_limit(self):
        self.set_tasks([
            task("K01", impact="high"),
            task("K02", impact="critical"),
        ])
        self.revalidate()
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "START")
        self.assertEqual(gate["task_id"], "K02")
        code, data, raw = self.cli("event", "--task", "K01", "--event", "start")
        self.assertEqual(code, 3, raw)
        self.assertIn("GATE_DRIVEN", data["errors"][0])
        self.assertEqual(self.cli("event", "--task", "K02", "--event", "start")[0], 0)
        # while DOING, gate requires SUBMIT_TEST; another start is refused
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "SUBMIT_TEST")
        code, data, raw = self.cli("event", "--task", "K01", "--event", "start")
        self.assertEqual(code, 3, raw)
        self.assertEqual(self.task_state("K02"), "DOING")

    def test_command_test_fail_retry_pass_accept(self):
        self.set_tasks([task("K01", mode="command", command="test -f src/ready", criteria=["ready file exists"])])
        self.revalidate()
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "start")[0], 0)
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "submit_test")[0], 0)
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "RUN_TEST_AUTO")
        code, data, raw = self.cli("run-test", "--task", "K01")
        self.assertEqual(code, 1, raw)
        self.assertEqual(self.task_state("K01"), "TEST-ERROR")

        # create condition and revalidate (watched file changed)
        (self.root / "src" / "ready").write_text("yes\n", encoding="utf-8")
        self.assertEqual(self.cli("check")[0], 2)
        self.revalidate("created ready file")
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "RETRY")
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "retry")[0], 0)
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "submit_test")[0], 0)
        code, data, raw = self.cli("run-test", "--task", "K01")
        self.assertEqual(code, 0, raw)
        self.assertEqual(self.task_state("K01"), "TEST-DONE")
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "accept")[0], 0)
        self.assertEqual(self.task_state("K01"), "DONE")
        self.assertEqual(self.cli("gate")[1]["action"], "COMPLETE")

    def test_requires_task_blocks_test_and_cycle_invalid(self):
        self.set_tasks([
            task("K01", mode="manual", state="DO-TEST", impact="critical", requires_task="K02"),
            task("K02", impact="high"),
        ])
        self.revalidate()
        # no ready TO DO (K02 depends? none: K02 is TO DO ready -> gate START K02, not blocked)
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "START")
        self.assertEqual(gate["task_id"], "K02")

        # invalid schema / cycle detected deterministically
        (self.root / "governance" / "board.json").write_text(json.dumps({
            "schema_version": 1,
            "board": "bad",
            "tasks": [
                {"id": "K01", "title": "a", "state": "TO DO", "impact": "high",
                 "dependencies": [{"id": "K02", "min_state": "TEST-DONE"}],
                 "verification": {"mode": "manual", "test_id": "a", "criteria": ["c"]}},
                {"id": "K02", "title": "b", "state": "TO DO", "impact": "high",
                 "dependencies": [{"id": "K01", "min_state": "TEST-DONE"}],
                 "verification": {"mode": "manual", "test_id": "b", "criteria": ["c"]}},
            ],
        }), encoding="utf-8")
        code, data, raw = self.cli("check")
        self.assertEqual(code, 3, raw)
        self.assertTrue(any("cycle" in e.lower() for e in data["validation_errors"]), raw)

    def test_sha256_deletion_and_symlinks_not_followed(self):
        self.revalidate()
        (self.root / "src" / "a.txt").unlink()
        code, data, raw = self.cli("check")
        self.assertEqual(code, 2, raw)
        self.assertIn("src/a.txt", data["snapshot"]["removed"])
        self.revalidate("removed a.txt")

        # Symlinks (file or directory) are ignored by the snapshot walker and never followed.
        outside_file = self.tmpdir / "outside.txt"
        outside_file.write_text("outside\n", encoding="utf-8")
        outside_dir = self.tmpdir / "outside-dir"
        outside_dir.mkdir()
        (self.root / "src" / "link-file").symlink_to(outside_file)
        (self.root / "src" / "link-dir").symlink_to(outside_dir)
        tmp_dir = self.root / "governance" / ".tmp"
        tmp_dir.mkdir(exist_ok=True)
        (tmp_dir / "leftover.tmp").write_text("temp\n", encoding="utf-8")
        code, data, raw = self.cli("check")
        self.assertEqual(code, 0, raw)
        self.assertTrue(data["clean"], raw)

    def test_command_output_preview_redacts_secrets(self):
        self.set_tasks([task(
            "K01", mode="command", criteria=["echo succeeds"],
            command="printf 'Authorization: Bearer abcdefgh%s token=supersecret%s ghp_%s\\n' 12345678 value ABCDEFGHIJKLMNOPQRSTUVWX",
        )])
        self.revalidate()
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "start")[0], 0)
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "submit_test")[0], 0)
        code, data, raw = self.cli("run-test", "--task", "K01")
        self.assertEqual(code, 0, raw)
        preview = data["test"]["output_preview"]
        for leaked in ("abcdefgh12345678", "supersecretvalue", "ghp_ABCDEFGHIJKLMNOPQRSTUVWX"):
            self.assertNotIn(leaked, preview)
        self.assertIn("<redacted>", preview)
        self.assertIn("<token-redacted>", preview)
        board_text = (self.root / "governance" / "board.json").read_text(encoding="utf-8")
        events_text = (self.root / "governance" / "events.jsonl").read_text(encoding="utf-8")
        for leaked in ("abcdefgh12345678", "supersecretvalue", "ghp_ABCDEFGHIJKLMNOPQRSTUVWX"):
            self.assertNotIn(leaked, board_text)
            self.assertNotIn(leaked, events_text)

    def test_manual_evidence_rejects_secret_like_observed(self):
        criteria = ["check A"]
        self.set_tasks([task("K01", state="DO-TEST", mode="manual", criteria=criteria)])
        self.revalidate()
        evidence = self.make_evidence("K01", criteria, checks=[
            {"criterion": "check A", "expected": "ok", "observed": "token=supersecretvalue", "passed": True}
        ])
        ev_path = self.tmpdir / "leaky-evidence.json"
        ev_path.write_text(json.dumps(evidence), encoding="utf-8")
        code, data, raw = self.cli("run-test", "--task", "K01", "--evidence", str(ev_path))
        self.assertEqual(code, 3, raw)
        self.assertIn("secret-like", " ".join(data["errors"]))
        self.assertEqual(self.task_state("K01"), "DO-TEST")
        self.assertFalse((self.root / "governance" / "evidence").exists())

    def test_wip_and_dependency_invariants_reject_invalid_retry_and_reopen(self):
        self.set_tasks([
            task("K01", state="TEST-ERROR", impact="critical"),
            task("K02", state="DOING", impact="high"),
        ])
        self.revalidate()
        # While a task is DOING, gate prioritises SUBMIT_TEST; retry is not gate-allowed.
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "SUBMIT_TEST")
        self.assertEqual(gate["task_id"], "K02")
        code, data, raw = self.cli("event", "--task", "K01", "--event", "retry")
        self.assertEqual(code, 3, raw)
        self.assertEqual(self.task_state("K01"), "TEST-ERROR")

        # Reopening an upstream DONE task while a dependent is DOING violates dependency/WIP.
        self.set_tasks([
            task("K01", state="DONE", impact="critical"),
            task("K02", state="DOING", impact="high", deps=["K01"]),
        ])
        self.revalidate()
        code, data, raw = self.cli("event", "--task", "K01", "--event", "reopen", "--reason", "test")
        self.assertEqual(code, 3, raw)
        self.assertIn("reopen", " ".join(data["errors"]).lower())
        self.assertEqual(self.task_state("K01"), "DONE")
        self.assertEqual(self.task_state("K02"), "DOING")
        self.assertEqual(self.cli("check")[0], 0)

    def test_requires_task_blocks_run_test_until_dependency_tested(self):
        self.set_tasks([
            task("K01", state="DO-TEST", mode="manual", impact="critical",
                 criteria=["check A"], requires_task="K02"),
            task("K02", state="TO DO", mode="manual", impact="high", criteria=["check B"]),
        ])
        self.revalidate()
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "START")
        self.assertEqual(gate["task_id"], "K02")
        code, data, raw = self.cli("run-test", "--task", "K01")
        self.assertEqual(code, 3, raw)
        self.assertEqual(self.task_state("K01"), "DO-TEST")

        # Drive K02 through start -> submit_test -> run-test -> TEST-DONE, then K01 unlocks.
        self.assertEqual(self.cli("event", "--task", "K02", "--event", "start")[0], 0)
        self.assertEqual(self.cli("event", "--task", "K02", "--event", "submit_test")[0], 0)
        ev_path = self.tmpdir / "k02-evidence.json"
        ev_path.write_text(json.dumps(self.make_evidence("K02", ["check B"])), encoding="utf-8")
        code, data, raw = self.cli("run-test", "--task", "K02", "--evidence", str(ev_path))
        self.assertEqual(code, 0, raw)
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "RUN_TEST_MANUAL")
        self.assertEqual(gate["task_id"], "K01")

    def test_pydantic_requirement_flag_is_explicit(self):
        self.revalidate()
        code, data, raw = self.cli("check", "--require-pydantic")
        if data["pydantic"]["available"]:
            self.assertEqual(code, 0, raw)
            self.assertTrue(data["mode"].startswith("hybrid"))
        else:
            self.assertEqual(code, 3, raw)
            self.assertIn("pydantic required but unavailable", " ".join(data["validation_errors"]))

    def test_failed_dependency_is_transient_while_gate_drives_retry(self):
        self.set_tasks([
            task("K01", state="DO-TEST", mode="manual", impact="critical", criteria=["check A"]),
            task("K02", state="DONE", impact="high", deps=[{"id": "K01", "min_state": "DO-TEST"}]),
            task("K03", state="TO DO", impact="medium", deps=[{"id": "K01", "min_state": "DO-TEST"}]),
        ])
        self.revalidate()
        fail = self.make_evidence("K01", ["check A"], result="fail", checks=[
            {"criterion": "check A", "expected": "ok", "observed": "failed", "passed": False}
        ])
        ev_path = self.tmpdir / "k01-fail.json"
        ev_path.write_text(json.dumps(fail), encoding="utf-8")
        code, data, raw = self.cli("run-test", "--task", "K01", "--evidence", str(ev_path))
        self.assertEqual(code, 1, raw)
        self.assertEqual(self.task_state("K01"), "TEST-ERROR")
        self.assertEqual(self.cli("check")[0], 0)
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "RETRY")
        self.assertEqual(gate["task_id"], "K01")

        # Retry -> DOING -> submit_test -> DO-TEST keeps board valid due to failed last_test,
        # but dependents in TO DO remain blocked until a pass.
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "retry")[0], 0)
        self.assertEqual(self.cli("event", "--task", "K01", "--event", "submit_test")[0], 0)
        self.assertEqual(self.cli("check")[0], 0)
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "RUN_TEST_MANUAL")
        self.assertEqual(gate["task_id"], "K01")
        self.assertEqual(self.cli("run-test", "--task", "K03", "--evidence", str(ev_path))[0], 3)
        self.assertEqual(self.task_state("K03"), "TO DO")

        good = self.make_evidence("K01", ["check A"])
        good_path = self.tmpdir / "k01-good.json"
        good_path.write_text(json.dumps(good), encoding="utf-8")
        code, data, raw = self.cli("run-test", "--task", "K01", "--evidence", str(good_path))
        self.assertEqual(code, 0, raw)
        self.assertEqual(self.task_state("K01"), "TEST-DONE")
        gate = self.cli("gate")[1]
        self.assertEqual(gate["action"], "START")
        self.assertEqual(gate["task_id"], "K03")

    def test_render_generated_and_check(self):
        self.revalidate()
        code, data, raw = self.cli("render")
        self.assertEqual(code, 0, raw)
        board_md = self.root / "governance" / "BOARD.md"
        self.assertTrue(board_md.is_file())
        self.assertIn("Kanban", board_md.read_text(encoding="utf-8"))
        self.assertEqual(self.cli("render", "--check")[0], 0)
        # BOARD.md is excluded from snapshot; manual edit doesn't dirty snapshot but fails --check
        board_md.write_text("manual edit\n", encoding="utf-8")
        self.assertEqual(self.cli("check")[0], 0)
        self.assertEqual(self.cli("render", "--check")[0], 3)
        self.assertEqual(self.cli("render")[0], 0)
        self.assertEqual(self.cli("render", "--check")[0], 0)


if __name__ == "__main__":
    unittest.main()
