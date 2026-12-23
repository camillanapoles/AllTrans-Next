#!/usr/bin/env python3
"""Tests for the deterministic GitHub Actions pipeline controller."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
KANBAN_SCRIPT = REPO_ROOT / "governance" / "kanban_ctl.py"
PIPELINE_SCRIPT = REPO_ROOT / "governance" / "pipeline_ctl.py"

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys
from pathlib import Path

STATE = Path(os.environ["FAKE_GH_STATE"])
WORKTREE = Path(os.environ.get("PIPELINE_WORKTREE") or os.getcwd())
REAL_GH = os.environ.get("FAKE_GH_REAL_BIN")  # unused placeholder

def load():
    return json.loads(STATE.read_text(encoding="utf-8"))

def save(st):
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")

def git_head():
    try:
        return subprocess.check_output(["git", "-C", str(WORKTREE), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return ""

def git_branch():
    try:
        return subprocess.check_output(["git", "-C", str(WORKTREE), "rev-parse", "--abbrev-ref", "HEAD"], text=True).strip()
    except Exception:
        return ""

def opt(args, name, default=None):
    if name in args:
        i = args.index(name)
        if i + 1 < len(args):
            return args[i + 1]
    return default

args = sys.argv[1:]
st = load()
if len(args) >= 2 and args[0] == "pr" and args[1] == "list":
    head = opt(args, "--head")
    prs = []
    for pr in st.get("prs", []):
        if pr.get("state") == "OPEN" and (head is None or pr.get("headRefName") == head):
            pr = dict(pr)
            pr["headRefOid"] = git_head()
            prs.append({"number": pr["number"], "url": pr["url"], "state": pr["state"], "headRefOid": pr["headRefOid"]})
    save(st)
    print(json.dumps(prs))
    sys.exit(0)
if len(args) >= 2 and args[0] == "pr" and args[1] == "create":
    sha = git_head()
    number = max([int(p.get("number", 0)) for p in st.get("prs", [])] + [0]) + 1
    repo = opt(args, "-R", "camillanapoles/AllTrans-Next")
    url = "https://github.com/%s/pull/%d" % (repo, number)
    pr = {
        "number": number,
        "url": url,
        "state": "OPEN",
        "headRefName": opt(args, "--head"),
        "baseRefName": opt(args, "--base"),
        "headRefOid": sha,
        "title": opt(args, "--title"),
    }
    st.setdefault("prs", []).append(pr)
    save(st)
    print(url)
    sys.exit(0)
if len(args) >= 2 and args[0] == "pr" and args[1] == "merge":
    number = int(args[2])
    pr = None
    for p in st.get("prs", []):
        if int(p.get("number", -1)) == number:
            pr = p
            break
    if pr is None:
        print("PR not found", file=sys.stderr)
        sys.exit(1)
    base = pr.get("baseRefName") or st.get("base_branch") or "feat/azure-region"
    proc = subprocess.run(
        ["git", "-C", str(WORKTREE), "push", "fork", "HEAD:refs/heads/%s" % base],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        print(proc.stdout + proc.stderr, file=sys.stderr)
        sys.exit(1)
    pr["state"] = "MERGED"
    pr["merged"] = True
    save(st)
    print("Merged pull request #%d" % number)
    sys.exit(0)
if len(args) >= 2 and args[0] == "pr" and args[1] == "view":
    ref = args[2]
    for p in st.get("prs", []):
        if p.get("url") == ref or str(p.get("number")) == str(ref):
            print(json.dumps({"number": p["number"], "url": p["url"]}))
            sys.exit(0)
    print("{}")
    sys.exit(0)
if len(args) >= 2 and args[0] == "run" and args[1] == "list":
    sha = git_head()
    outcomes = st.setdefault("outcomes_by_sha", {})
    if sha not in outcomes:
        seq = st.get("outcome_sequence", [])
        outcome = seq.pop(0) if seq else "success"
        st["outcome_sequence"] = seq
        outcomes[sha] = outcome
    pending_left = st.setdefault("pending_left", {})
    if sha not in pending_left:
        pending_left[sha] = int(st.get("pending_polls", 0))
    if pending_left[sha] > 0:
        pending_left[sha] -= 1
        status = "in_progress"
        conclusion = ""
    else:
        status = "completed"
        outcome = outcomes[sha]
        conclusion = "success" if outcome == "success" else ("cancelled" if outcome == "cancelled" else "failure")
    runs = []
    idx = 0
    for wf in st.get("required_workflows", ["Kanban Governance"]):
        for ev in st.get("required_events", ["push", "pull_request"]):
            idx += 1
            runs.append({
                "databaseId": 700000 + idx,
                "name": wf,
                "status": status,
                "conclusion": conclusion,
                "headSha": sha,
                "event": ev,
                "url": "https://github.com/camillanapoles/AllTrans-Next/actions/runs/%d" % (700000 + idx),
                "createdAt": "2026-12-23T00:00:00Z",
                "updatedAt": "2026-12-23T00:00:0%dZ" % idx,
            })
    save(st)
    print(json.dumps(runs))
    sys.exit(0)
if len(args) >= 2 and args[0] == "run" and args[1] == "view":
    print(st.get("log_failed", "log failure"), end="")
    sys.exit(0)
if args[:2] == ["auth", "status"]:
    print("logged in")
    sys.exit(0)
print("unsupported fake gh command: %r" % (args,), file=sys.stderr)
sys.exit(2)
'''


def run(cmd, cwd, env=None, check=True):
    proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise AssertionError("command failed (%s): %s\nstdout:\n%s\nstderr:\n%s" % (
            proc.returncode, " ".join(cmd), proc.stdout, proc.stderr
        ))
    return proc


def git(cwd, *args, check=True):
    return run(["git", *args], cwd, check=check)


class PipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.fake_gh = self.tmp / "fake_gh.py"
        self.fake_gh.write_text(FAKE_GH, encoding="utf-8")
        self.fake_gh.chmod(self.fake_gh.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_fixture(self, outcomes, *, pending_polls=0, max_attempts=3, required_events=None, k02_manual=False):
        required_events = required_events or ["push", "pull_request"]
        bare = self.tmp / "remote.git"
        run(["git", "init", "--bare", str(bare)], self.tmp)
        base = self.tmp / "base"
        base.mkdir()
        git(base, "init")
        git(base, "checkout", "-b", "feat/azure-region")
        git(base, "config", "user.email", "test@example.com")
        git(base, "config", "user.name", "test")
        git(base, "remote", "add", "fork", str(bare))
        (base / "src").mkdir()
        (base / "src" / "feature.txt").write_text("v1\n", encoding="utf-8")
        (base / ".gitignore").write_text((REPO_ROOT / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8")
        gov = base / "governance"
        gov.mkdir()
        config = json.loads((REPO_ROOT / "governance" / "config.json").read_text(encoding="utf-8"))
        (gov / "config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        board = {
            "schema_version": 1,
            "board": "pipeline-test",
            "updated_at": "2026-01-01T00:00:00Z",
            "revalidation": {},
            "tasks": [
                {
                    "id": "K01",
                    "title": "Tarefa concluida",
                    "state": "DONE",
                    "impact": "high",
                    "dependencies": [],
                    "notes": "fixture",
                    "verification": {
                        "mode": "command",
                        "test_id": "K01-cmd",
                        "criteria": ["feature exists"],
                        "command": "python3 -c \"import pathlib; assert pathlib.Path('src/feature.txt').read_text().strip() in ('v1','v2')\"",
                        "expected_exit": 0,
                        "requires_task": None,
                        "timeout_seconds": 20,
                    },
                },
                {
                    "id": "K02",
                    "title": "Proxima tarefa",
                    "state": "TO DO",
                    "impact": "medium",
                    "dependencies": [{"id": "K01", "min_state": "DONE"}],
                    "notes": "fixture",
                    "verification": (
                        {
                            "mode": "manual",
                            "test_id": "K02-cmd",
                            "criteria": ["auto check"],
                            "requires_task": None,
                            "timeout_seconds": 20,
                        }
                        if k02_manual
                        else {
                            "mode": "command",
                            "test_id": "K02-cmd",
                            "criteria": ["always ok"],
                            "command": "true",
                            "expected_exit": 0,
                            "requires_task": None,
                            "timeout_seconds": 20,
                        }
                    ),
                },
            ],
        }
        (gov / "board.json").write_text(json.dumps(board, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pipeline_cfg = {
            "schema_version": 1,
            "repo": "camillanapoles/AllTrans-Next",
            "remote": "fork",
            "base_branch": "feat/azure-region",
            "base_worktree": str(base),
            "required_workflows": ["Kanban Governance"],
            "required_events": required_events,
            "merge_method": "merge",
            "poll_interval_seconds": 0,
            "wait_timeout_seconds": 5,
            "max_attempts": max_attempts,
            "git_timeout_seconds": 20,
            "gh_timeout_seconds": 20,
            "rectify_timeout_seconds": 20,
            "cleanup_worktree_on_success": False,
        }
        (gov / "pipeline_config.json").write_text(json.dumps(pipeline_cfg, indent=2) + "\n", encoding="utf-8")
        run([sys.executable, str(KANBAN_SCRIPT), "--root", str(base), "revalidate", "--reason", "pipeline test fixture"], base)
        git(base, "add", "-A")
        git(base, "commit", "-m", "init fixture")
        git(base, "push", "-u", "fork", "feat/azure-region")

        task = self.tmp / "task"
        run(["git", "clone", "--branch", "feat/azure-region", str(bare), str(task)], self.tmp)
        git(task, "config", "user.email", "test@example.com")
        git(task, "config", "user.name", "test")
        git(task, "remote", "add", "fork", str(bare))
        git(task, "checkout", "-b", "chore/k01-pipeline")
        (task / "src" / "change.txt").write_text("task branch change\n", encoding="utf-8")
        run([sys.executable, str(KANBAN_SCRIPT), "--root", str(task), "revalidate", "--reason", "task branch change"], task)
        git(task, "add", "-A")
        git(task, "commit", "-m", "feat: task branch change")

        gh_state = self.tmp / "gh_state.json"
        gh_state.write_text(json.dumps({
            "prs": [],
            "outcome_sequence": list(outcomes),
            "outcomes_by_sha": {},
            "pending_left": {},
            "pending_polls": pending_polls,
            "required_workflows": ["Kanban Governance"],
            "required_events": required_events,
            "base_branch": "feat/azure-region",
            "log_failed": "boom\nAuthorization: Bearer abcdefgh12345678\nghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789\n",
        }), encoding="utf-8")
        env = dict(os.environ)
        env["PIPELINE_GH_BIN"] = str(self.fake_gh)
        env["FAKE_GH_STATE"] = str(gh_state)
        return {
            "bare": bare,
            "base": base,
            "task": task,
            "gh_state": gh_state,
            "env": env,
            "pipeline_cfg": pipeline_cfg,
        }

    def pipe(self, fx, *args, root=None):
        proc = subprocess.run(
            [sys.executable, str(PIPELINE_SCRIPT), "--root", str(root or fx["task"]), *args],
            cwd=str(root or fx["task"]),
            env=fx["env"],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = None
        return proc.returncode, data, proc.stdout + proc.stderr

    def test_loop_success_merges_syncs_base_and_returns_next_gate(self):
        fx = self.make_fixture(["success"], pending_polls=1)
        code, data, raw = self.pipe(fx, "loop", "--task", "K01")
        self.assertEqual(code, 0, raw)
        self.assertTrue(data["ok"], raw)
        self.assertEqual(data["phase"], "MERGED")
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["next_gate"]["action"], "SUBMIT_TEST")
        self.assertEqual(data["next_gate"]["task_id"], "K02")
        self.assertEqual(data["direction"]["action"], "NEXT_TASK_STARTED")
        self.assertEqual(data["direction"]["execution_mode"], "current_worktree_implementation")
        self.assertTrue(data["direction"]["start_executed"])
        self.assertEqual(data["direction"]["next_gate"]["action"], "SUBMIT_TEST")
        self.assertIn("cleanup_worktree_command", data["direction"])
        self.assertFalse(data["worktree_kept"])
        started = data["next_task_started"]
        self.assertEqual(started["task_id"], "K02")
        self.assertEqual(started["branch"], "chore/k02")
        self.assertEqual(started["state_after_start"], "DOING")
        next_wt = Path(started["worktree"])
        self.assertTrue(next_wt.is_dir())
        next_board = json.loads((next_wt / "governance" / "board.json").read_text(encoding="utf-8"))
        k02 = [t for t in next_board["tasks"] if t["id"] == "K02"][0]
        self.assertEqual(k02["state"], "DOING")
        next_check = run([sys.executable, str(KANBAN_SCRIPT), "--root", str(next_wt), "check"], next_wt, check=False)
        self.assertEqual(next_check.returncode, 0, next_check.stdout + next_check.stderr)
        git_log = git(next_wt, "log", "--oneline", "-1").stdout
        self.assertIn("start K02", git_log)
        # New task worktree reports NEXT_STARTED / ready with gate SUBMIT_TEST
        ncode, ndata, nraw = self.pipe(fx, "next", root=next_wt)
        self.assertEqual(ncode, 0, nraw)
        self.assertEqual(ndata["phase"], "NEXT_STARTED")
        self.assertEqual(ndata["status"], "ready")
        self.assertEqual(ndata["direction"]["action"], "CONTINUE_STARTED_TASK")
        self.assertEqual(ndata["gate"]["action"], "SUBMIT_TEST")
        # base worktree was fast-forwarded and contains the task change
        self.assertEqual(git(fx["base"], "rev-parse", "HEAD").stdout.strip(), data["base_head"])
        self.assertTrue((fx["base"] / "src" / "change.txt").is_file())
        check = run([sys.executable, str(KANBAN_SCRIPT), "--root", str(fx["base"]), "check"], fx["base"], check=False)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        # state/events persisted (ignored by git/snapshot) and PR merged in fake state
        self.assertTrue((fx["base"] / "governance" / "pipeline_state.json").is_file())
        self.assertTrue((fx["base"] / "governance" / "pipeline_events.jsonl").is_file())
        st = json.loads(fx["gh_state"].read_text(encoding="utf-8"))
        self.assertEqual(st["prs"][0]["state"], "MERGED")
        # next command in base reports merged success / next gate
        code2, data2, raw2 = self.pipe(fx, "next", root=fx["base"])
        self.assertEqual(code2, 0, raw2)
        self.assertEqual(data2["status"], "success")
        self.assertEqual(data2["direction"]["action"], "NEXT_TASK_STARTED")
        self.assertEqual(data2["direction"]["gate_action"], "SUBMIT_TEST")

    def test_loop_failure_marks_test_error_keeps_worktree_and_rectifies_to_success(self):
        fx = self.make_fixture(["failure", "success"], max_attempts=3)
        rectify = self.tmp / "rectify.py"
        rectify.write_text(textwrap.dedent("""\
            import subprocess, sys
            from pathlib import Path
            root = Path(sys.argv[1])
            kanban = Path(sys.argv[2])
            def k(*args):
                p = subprocess.run([sys.executable, str(kanban), "--root", str(root), *args], capture_output=True, text=True)
                if p.returncode != 0:
                    raise SystemExit("kanban failed %r: %s %s" % (args, p.stdout, p.stderr))
            (root / "src" / "feature.txt").write_text("v2\\n", encoding="utf-8")
            k("revalidate", "--reason", "rectify code fix for K01")
            k("event", "--task", "K01", "--event", "retry")
            k("event", "--task", "K01", "--event", "submit_test")
            k("run-test", "--task", "K01")
            k("event", "--task", "K01", "--event", "accept")
        """), encoding="utf-8")
        cmd = "%s %s %s %s" % (sys.executable, rectify, fx["task"], KANBAN_SCRIPT)
        code, data, raw = self.pipe(fx, "loop", "--task", "K01", "--rectify-command", cmd)
        self.assertEqual(code, 0, raw)
        self.assertTrue(data["ok"], raw)
        self.assertEqual(data["phase"], "MERGED")
        self.assertEqual(data["attempt"], 2)
        self.assertEqual(data["next_gate"]["action"], "SUBMIT_TEST")
        self.assertEqual(data["next_gate"]["task_id"], "K02")
        self.assertEqual(data["next_task_started"]["task_id"], "K02")
        self.assertTrue(Path(data["next_task_started"]["worktree"]).is_dir())
        # secrets from failed log must not leak anywhere in returned JSON/state/events
        for leaked in ("abcdefgh12345678", "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):
            self.assertNotIn(leaked, raw)
            self.assertNotIn(leaked, (fx["task"] / "governance" / "pipeline_state.json").read_text(encoding="utf-8"))
            self.assertNotIn(leaked, (fx["base"] / "governance" / "pipeline_events.jsonl").read_text(encoding="utf-8"))
        previews = (fx["task"] / "governance" / "pipeline_events.jsonl").read_text(encoding="utf-8")
        self.assertIn("<redacted>", previews)
        # merged base has rectified code and K01 DONE; history records the CI-failure status event commit
        self.assertEqual((fx["base"] / "src" / "feature.txt").read_text(encoding="utf-8"), "v2\n")
        board = json.loads((fx["base"] / "governance" / "board.json").read_text(encoding="utf-8"))
        k01 = [t for t in board["tasks"] if t["id"] == "K01"][0]
        self.assertEqual(k01["state"], "DONE")
        log = git(fx["base"], "log", "--oneline").stdout
        self.assertIn("mark K01 TEST-ERROR after CI failure", log)
        events = (fx["task"] / "governance" / "pipeline_events.jsonl").read_text(encoding="utf-8")
        self.assertIn("pipeline_ci_failed", events)
        self.assertIn("pipeline_ci_passed", events)
        self.assertIn("pipeline_merged", events)

    def test_loop_failure_without_rectify_keeps_worktree_and_returns_direction(self):
        fx = self.make_fixture(["failure"], max_attempts=3)
        before_base = git(fx["base"], "rev-parse", "HEAD").stdout.strip()
        code, data, raw = self.pipe(fx, "loop", "--task", "K01")
        self.assertEqual(code, 1, raw)
        self.assertFalse(data["ok"], raw)
        self.assertEqual(data["phase"], "CI_FAILED")
        self.assertTrue(data["worktree_kept"])
        self.assertEqual(data["direction"]["action"], "RECTIFY_IN_KEPT_WORKTREE")
        self.assertEqual(data["direction"]["next_gate"]["action"], "RETRY")
        self.assertEqual(data["direction"]["next_gate"]["task_id"], "K01")
        self.assertTrue(fx["task"].is_dir())
        self.assertEqual(git(fx["base"], "rev-parse", "HEAD").stdout.strip(), before_base)
        board = json.loads((fx["task"] / "governance" / "board.json").read_text(encoding="utf-8"))
        k01 = [t for t in board["tasks"] if t["id"] == "K01"][0]
        self.assertEqual(k01["state"], "TEST-ERROR")
        self.assertEqual(k01["last_test"]["mode"], "github_actions")
        # secrets must be redacted from the returned payload too
        for leaked in ("abcdefgh12345678", "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):
            self.assertNotIn(leaked, raw)
            self.assertNotIn(leaked, json.dumps(data))
        # next command in same worktree returns the same error/rectify direction
        code2, data2, raw2 = self.pipe(fx, "next")
        self.assertEqual(code2, 0, raw2)
        self.assertEqual(data2["status"], "error")
        self.assertTrue(data2["worktree_kept"])
        self.assertEqual(data2["direction"]["action"], "RECTIFY_IN_KEPT_WORKTREE")

    def test_loop_resume_after_manual_rectification_without_rectify_command(self):
        fx = self.make_fixture(["failure", "success"], max_attempts=3)
        code, data, raw = self.pipe(fx, "loop", "--task", "K01")
        self.assertEqual(code, 1, raw)
        self.assertEqual(data["phase"], "CI_FAILED")
        self.assertTrue(fx["task"].is_dir())
        # A human/agent fixes the worktree manually (revalidate + gate events), then reruns loop.
        rectify = self.tmp / "manual_rectify.py"
        rectify.write_text(textwrap.dedent("""\
            import subprocess, sys
            from pathlib import Path
            root = Path(sys.argv[1])
            kanban = Path(sys.argv[2])
            def k(*args):
                p = subprocess.run([sys.executable, str(kanban), "--root", str(root), *args], capture_output=True, text=True)
                if p.returncode != 0:
                    raise SystemExit("kanban failed %r: %s %s" % (args, p.stdout, p.stderr))
            (root / "src" / "feature.txt").write_text("v2\\n", encoding="utf-8")
            k("revalidate", "--reason", "manual fix for K01")
            k("event", "--task", "K01", "--event", "retry")
            k("event", "--task", "K01", "--event", "submit_test")
            k("run-test", "--task", "K01")
            k("event", "--task", "K01", "--event", "accept")
        """), encoding="utf-8")
        run([sys.executable, str(rectify), str(fx["task"]), str(KANBAN_SCRIPT)], fx["task"])
        code2, data2, raw2 = self.pipe(fx, "loop", "--task", "K01")
        self.assertEqual(code2, 0, raw2)
        self.assertEqual(data2["phase"], "MERGED")
        self.assertEqual(data2["attempt"], 2)
        self.assertEqual(data2["next_gate"]["action"], "SUBMIT_TEST")
        self.assertEqual(data2["next_gate"]["task_id"], "K02")
        self.assertEqual(data2["next_task_started"]["task_id"], "K02")
        self.assertTrue(Path(data2["next_task_started"]["worktree"]).is_dir())

    def test_loop_max_attempts_keeps_worktree_without_merge(self):
        fx = self.make_fixture(["failure", "failure"], max_attempts=2)
        before_base = git(fx["base"], "rev-parse", "HEAD").stdout.strip()
        code, data, raw = self.pipe(fx, "loop", "--task", "K01", "--rectify-command", "true")
        self.assertEqual(code, 1, raw)
        self.assertEqual(data["phase"], "MAX_ATTEMPTS")
        self.assertTrue(data["worktree_kept"])
        self.assertEqual(data["attempt"], 2)
        self.assertEqual(git(fx["base"], "rev-parse", "HEAD").stdout.strip(), before_base)
        self.assertTrue(fx["task"].is_dir())

    def test_loop_can_disable_auto_start_next(self):
        fx = self.make_fixture(["success"])
        code, data, raw = self.pipe(fx, "loop", "--task", "K01", "--no-auto-start-next")
        self.assertEqual(code, 0, raw)
        self.assertEqual(data["phase"], "MERGED")
        self.assertEqual(data["next_gate"]["action"], "START")
        self.assertEqual(data["next_gate"]["task_id"], "K02")
        self.assertEqual(data["direction"]["action"], "DISPATCH_NEXT")
        self.assertIsNone(data["next_task_started"])
        self.assertFalse((self.tmp / "AllTrans-Next-k02").exists())

    def _write_continuous_handler(self, name="continuous_handler.py", manual=False):
        script = self.tmp / name
        counter = self.tmp / (name + ".count")
        script.write_text(textwrap.dedent("""
            import json, os, sys
            from pathlib import Path
            root = Path(os.environ["PIPELINE_WORKTREE"])
            action = os.environ.get("PIPELINE_ACTION", "")
            task = os.environ.get("PIPELINE_TASK", "")
            trigger = json.loads(sys.stdin.read() or "{}")
            counter = Path(sys.argv[1])
            n = int(counter.read_text()) if counter.exists() else 0
            counter.write_text(str(n + 1))
            ev = os.environ.get("PIPELINE_EVIDENCE_FILE")
            manual = sys.argv[2] == "manual"
            if action == "SUBMIT_TEST":
                (root / "src" / "impl.txt").write_text("attempt %d\\n" % (n + 1))
            elif action == "RUN_TEST_MANUAL" and ev:
                Path(ev).write_text(json.dumps({
                    "task_id": task,
                    "test_id": "K02-cmd",
                    "result": "pass",
                    "tested_at": "2026-12-23T18:00:00Z",
                    "tester": "continuous-handler",
                    "checks": [{"criterion": "auto check", "expected": "ok", "observed": "ok via continuous handler", "passed": True}],
                    "artifacts": [],
                }))
        """).lstrip(), encoding="utf-8")
        cmd = "%s %s %s %s" % (sys.executable, script, counter, "manual" if manual else "command")
        return cmd, counter

    def test_continuous_until_complete_auto_starts_next_task(self):
        fx = self.make_fixture(["success"], max_attempts=3)
        handler_cmd, counter = self._write_continuous_handler()
        code, data, raw = self.pipe(fx, "continuous", "--handler-command", handler_cmd, "--max-cycles", "20")
        self.assertEqual(code, 0, raw)
        self.assertTrue(data["ok"], raw)
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["gate"]["action"], "COMPLETE")
        self.assertEqual(data["final_trigger"]["type"], "complete")
        self.assertEqual(counter.read_text(), "1")
        # auto-started K02, handler implemented, G02 merged, base complete and clean
        self.assertTrue((fx["base"] / "src" / "impl.txt").is_file())
        self.assertEqual((fx["base"] / "src" / "impl.txt").read_text(), "attempt 1\n")
        board = json.loads((fx["base"] / "governance" / "board.json").read_text(encoding="utf-8"))
        self.assertEqual([t["state"] for t in board["tasks"] if t["id"] == "K02"][0], "DONE")
        check = run([sys.executable, str(KANBAN_SCRIPT), "--root", str(fx["base"]), "check"], fx["base"], check=False)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        types = [t["type"] for t in data["triggers"]]
        self.assertIn("next", types)
        self.assertIn("complete", types)
        self.assertTrue(any(t.get("action_executed") == "merge_auto_start" or t.get("action_executed") == "merge" for t in data["triggers"]))

    def test_continuous_error_rectifies_and_resubmits_until_success(self):
        fx = self.make_fixture(["failure", "success"], max_attempts=3)
        handler_cmd, counter = self._write_continuous_handler(name="rectify_handler.py")
        code, data, raw = self.pipe(fx, "continuous", "--handler-command", handler_cmd, "--max-cycles", "30")
        self.assertEqual(code, 0, raw)
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["gate"]["action"], "COMPLETE")
        self.assertEqual(counter.read_text(), "2")
        self.assertEqual((fx["base"] / "src" / "impl.txt").read_text(), "attempt 2\n")
        self.assertGreaterEqual(int(data["state"].get("attempt", 0)), 2)
        types = [t["type"] for t in data["triggers"]]
        self.assertIn("rectify", types)
        self.assertEqual(types[-1], "complete")
        check = run([sys.executable, str(KANBAN_SCRIPT), "--root", str(fx["base"]), "check"], fx["base"], check=False)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_continuous_manual_evidence_handler_completes(self):
        fx = self.make_fixture(["success"], max_attempts=3, k02_manual=True)
        handler_cmd, counter = self._write_continuous_handler(name="manual_handler.py", manual=True)
        code, data, raw = self.pipe(fx, "continuous", "--handler-command", handler_cmd, "--max-cycles", "20")
        self.assertEqual(code, 0, raw)
        self.assertEqual(data["status"], "complete")
        self.assertEqual(counter.read_text(), "2")  # SUBMIT_TEST + RUN_TEST_MANUAL
        ev = list((fx["base"] / "governance" / "evidence").glob("K02-*.json"))
        self.assertTrue(ev, "manual evidence should be committed/merged")
        board = json.loads((fx["base"] / "governance" / "board.json").read_text(encoding="utf-8"))
        self.assertEqual([t["state"] for t in board["tasks"] if t["id"] == "K02"][0], "DONE")

    def test_continuous_blocks_without_handler(self):
        fx = self.make_fixture(["success"], max_attempts=3)
        code, data, raw = self.pipe(fx, "continuous", "--max-cycles", "5")
        self.assertEqual(code, 1, raw)
        self.assertEqual(data["status"], "blocked")
        self.assertEqual(data["final_trigger"]["type"], "blocked")
        self.assertEqual(data["gate"]["action"], "SUBMIT_TEST")
        self.assertEqual(data["gate"]["task_id"], "K02")

    def test_continuous_handler_exit_78_blocks_cleanly(self):
        fx = self.make_fixture(["success"], max_attempts=3)
        handler = self.tmp / "blocked_handler.py"
        handler.write_text("import sys\nsys.exit(78)\n", encoding="utf-8")
        cmd = "%s %s" % (sys.executable, handler)
        code, data, raw = self.pipe(fx, "continuous", "--handler-command", cmd, "--max-cycles", "10")
        self.assertEqual(code, 1, raw)
        self.assertEqual(data["status"], "blocked")
        self.assertEqual(data["final_trigger"]["type"], "blocked")
        self.assertEqual(data["final_trigger"]["required_handler"], "SUBMIT_TEST")
        self.assertEqual(data["final_trigger"]["handler_exit"], 78)
        self.assertEqual(data["gate"]["action"], "SUBMIT_TEST")
        self.assertEqual(data["gate"]["task_id"], "K02")
        next_wt = Path(data["worktree"])
        board = json.loads((next_wt / "governance" / "board.json").read_text(encoding="utf-8"))
        self.assertEqual([t["state"] for t in board["tasks"] if t["id"] == "K02"][0], "DOING")
        st = json.loads(fx["gh_state"].read_text(encoding="utf-8"))
        self.assertEqual(st.get("prs", []), [])

    def _write_agent_script(self, name="agent_dispatch.py"):
        script = self.tmp / name
        log = self.tmp / (name + ".log")
        script.write_text(textwrap.dedent("""
            import json, os, sys
            from pathlib import Path
            wt = Path(os.environ["PIPELINE_WORKTREE"])
            action = os.environ.get("PIPELINE_ACTION", "")
            task = os.environ.get("PIPELINE_TASK", "")
            prompt = os.environ.get("PIPELINE_AGENT_PROMPT", "")
            ns = os.environ.get("PIPELINE_NEXT_STEP_FILE", "")
            log = Path(sys.argv[1])
            with log.open("a") as fh:
                fh.write(json.dumps({
                    "action": action,
                    "task": task,
                    "prompt_has_task": task in prompt,
                    "prompt_len": len(prompt),
                    "next_step_exists": Path(ns).is_file() if ns else False,
                }) + chr(10))
            if action == "SUBMIT_TEST":
                (wt / "src" / "impl.txt").write_text("agent " + task)
            elif action == "RUN_TEST_MANUAL":
                ev = os.environ.get("PIPELINE_EVIDENCE_FILE")
                Path(ev).write_text(json.dumps({
                    "task_id": task,
                    "test_id": "K02-cmd",
                    "result": "pass",
                    "tested_at": "2026-12-23T18:00:00Z",
                    "tester": "dispatched-agent",
                    "checks": [{"criterion": "auto check", "expected": "ok", "observed": "ok via dispatched agent", "passed": True}],
                    "artifacts": [],
                }))
        """).lstrip(), encoding="utf-8")
        cmd = "%s %s %s" % (sys.executable, script, log)
        return cmd, log

    def test_continuous_generates_and_dispatches_next_step_agent(self):
        fx = self.make_fixture(["success"], max_attempts=3, k02_manual=True)
        agent_cmd, log = self._write_agent_script()
        code, data, raw = self.pipe(fx, "continuous", "--agent-command", agent_cmd, "--max-cycles", "20")
        self.assertEqual(code, 0, raw)
        self.assertEqual(data["status"], "complete")
        calls = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
        self.assertEqual([c["action"] for c in calls], ["SUBMIT_TEST", "RUN_TEST_MANUAL"])
        for c in calls:
            self.assertTrue(c["prompt_has_task"], c)
            self.assertTrue(c["next_step_exists"], c)
            self.assertGreater(c["prompt_len"], 300)
        self.assertEqual((fx["base"] / "src" / "impl.txt").read_text(), "agent K02")
        ev = list((fx["base"] / "governance" / "evidence").glob("K02-*.json"))
        self.assertTrue(ev)
        self.assertTrue(any(t.get("agent_dispatched") for t in data["triggers"]))
        self.assertTrue(any(t.get("next_step_file") for t in data["triggers"]))

    def test_continuous_handler_exit_78_falls_back_to_agent(self):
        fx = self.make_fixture(["success"], max_attempts=3)
        handler = self.tmp / "exit78_handler.py"
        handler.write_text("import sys\nsys.exit(78)\n", encoding="utf-8")
        agent_cmd, log = self._write_agent_script(name="fallback_agent.py")
        cmd = "%s %s" % (sys.executable, handler)
        code, data, raw = self.pipe(fx, "continuous", "--handler-command", cmd, "--agent-command", agent_cmd, "--max-cycles", "20")
        self.assertEqual(code, 0, raw)
        self.assertEqual(data["status"], "complete")
        calls = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
        self.assertEqual(calls[0]["action"], "SUBMIT_TEST")
        self.assertTrue(calls[0]["next_step_exists"])
        self.assertEqual((fx["base"] / "src" / "impl.txt").read_text(), "agent K02")
        self.assertTrue(any(t.get("agent_dispatched") for t in data["triggers"]))

    def test_submit_requires_clean_snapshot(self):
        fx = self.make_fixture(["success"])
        (fx["task"] / "src" / "feature.txt").write_text("dirty\n", encoding="utf-8")
        code, data, raw = self.pipe(fx, "submit", "--task", "K01")
        self.assertEqual(code, 2, raw)
        self.assertIn("REVALIDATE_REQUIRED", " ".join(data.get("errors", [])))

    def test_ci_fail_event_requires_evidence_and_allows_retry_cycle(self):
        fx = self.make_fixture(["success"])
        base = fx["base"]
        # missing falsifiable evidence -> exit 3, state unchanged
        p_bad = run(
            [sys.executable, str(KANBAN_SCRIPT), "--root", str(base), "event", "--task", "K01", "--event", "ci_fail", "--reason", "no evidence"],
            base, check=False,
        )
        self.assertEqual(p_bad.returncode, 3, p_bad.stdout + p_bad.stderr)
        board = json.loads((base / "governance" / "board.json").read_text(encoding="utf-8"))
        self.assertEqual([t for t in board["tasks"] if t["id"] == "K01"][0]["state"], "DONE")
        # with CI run evidence -> TEST-ERROR, gate RETRY
        p_ok = run(
            [sys.executable, str(KANBAN_SCRIPT), "--root", str(base), "event", "--task", "K01", "--event", "ci_fail",
             "--reason", "run 123 failed", "--ci-run-id", "123", "--ci-url", "https://example.invalid/run/123",
             "--ci-workflow", "Kanban Governance", "--ci-conclusion", "failure", "--ci-head-sha", "abc"],
            base, check=False,
        )
        self.assertEqual(p_ok.returncode, 0, p_ok.stdout + p_ok.stderr)
        gate = json.loads(run([sys.executable, str(KANBAN_SCRIPT), "--root", str(base), "gate"], base).stdout)
        self.assertEqual(gate["action"], "RETRY")
        self.assertEqual(gate["task_id"], "K01")
        # retry -> DOING -> submit_test -> DO-TEST -> run-test -> TEST-DONE -> accept -> DONE
        for ev in ("retry", "submit_test"):
            run([sys.executable, str(KANBAN_SCRIPT), "--root", str(base), "event", "--task", "K01", "--event", ev], base)
        run([sys.executable, str(KANBAN_SCRIPT), "--root", str(base), "run-test", "--task", "K01"], base)
        run([sys.executable, str(KANBAN_SCRIPT), "--root", str(base), "event", "--task", "K01", "--event", "accept"], base)
        board = json.loads((base / "governance" / "board.json").read_text(encoding="utf-8"))
        self.assertEqual([t for t in board["tasks"] if t["id"] == "K01"][0]["state"], "DONE")


if __name__ == "__main__":
    unittest.main()
