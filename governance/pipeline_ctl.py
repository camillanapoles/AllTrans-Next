#!/usr/bin/env python3
"""Deterministic event-driven pipeline controller for AllTrans-Next.

This layer closes the loop between the local Kanban gate and GitHub Actions:

  submit -> push branch + open PR -> wait required CI runs for the exact head SHA
         -> success: merge PR -> sync base worktree -> return next gate action
         -> failure: keep worktree, mark task TEST-ERROR via falsifiable event
                     (ci_fail), persist diagnostics (sanitized), return instructions
                     -> rectification -> resubmit until success or attempt limit

All commands print a single JSON object. Exit codes:
  0 success / action completed
  1 CI or merge/rectification failure (worktree kept)
  2 SHA-256 snapshot requires revalidation before submission
  3 invalid state/config/command
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import kanban_ctl as kc  # noqa: E402

PIPELINE_CONFIG_NAME = "pipeline_config.json"
PIPELINE_STATE_NAME = "pipeline_state.json"
PIPELINE_EVENTS_NAME = "pipeline_events.jsonl"
SCHEMA_VERSION = 1

DEFAULT_CONFIG: Dict[str, Any] = {
    "schema_version": 1,
    "repo": "camillanapoles/AllTrans-Next",
    "remote": "fork",
    "base_branch": "feat/azure-region",
    "base_worktree": "../AllTrans-Next",
    "required_workflows": ["Kanban Governance"],
    "required_events": ["push", "pull_request"],
    "merge_method": "merge",
    "poll_interval_seconds": 10,
    "wait_timeout_seconds": 1800,
    "max_attempts": 5,
    "git_timeout_seconds": 120,
    "gh_timeout_seconds": 120,
    "rectify_timeout_seconds": 600,
    "merge_sync_retries": 3,
    "merge_sync_delay_seconds": 1,
    "auto_start_next": True,
    "continuous_max_cycles": 50,
    "handler_timeout_seconds": 600,
    "agent_command": "",
    "agent_timeout_seconds": 3600,
    "cleanup_worktree_on_success": False,
}


class PipelineError(Exception):
    def __init__(self, message: str, exit_code: int = 3, data: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.data = data or {}


def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanitize(text: Any, limit: int = 1200) -> str:
    value = kc.sanitize_text(str(text or ""))
    return value[:limit]


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def governance_dir(root: Path) -> Path:
    return root / "governance"


def load_pipeline_config(root: Path) -> Dict[str, Any]:
    path = governance_dir(root) / PIPELINE_CONFIG_NAME
    cfg = dict(DEFAULT_CONFIG)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise PipelineError("Invalid %s: %s" % (path, exc), 3)
        if not isinstance(raw, dict):
            raise PipelineError("%s must be a JSON object" % path, 3)
        cfg = _deep_merge(cfg, raw)
    return cfg


def state_path(root: Path) -> Path:
    return governance_dir(root) / PIPELINE_STATE_NAME


def pipeline_events_path(root: Path) -> Path:
    return governance_dir(root) / PIPELINE_EVENTS_NAME


def default_state() -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": None,
        "phase": "IDLE",
        "status": "idle",
        "task_id": None,
        "branch": None,
        "worktree": None,
        "base_branch": None,
        "attempt": 0,
        "head_sha": None,
        "last_submitted_sha": None,
        "pr_number": None,
        "pr_url": None,
        "runs": [],
        "failed_runs": [],
        "failure_preview": "",
        "board_transition_error": None,
        "next_gate": None,
        "direction": None,
        "merged_at": None,
        "base_head": None,
    }


def load_state(root: Path) -> Dict[str, Any]:
    state = default_state()
    path = state_path(root)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raw = None
        if isinstance(raw, dict):
            state.update(raw)
    return state


def save_state(root: Path, state: Dict[str, Any]) -> None:
    state["updated_at"] = utcnow()
    kc.write_json_atomic(state_path(root), state)


def append_pipeline_event(root: Path, event: Dict[str, Any]) -> None:
    path = pipeline_events_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    seq = 0
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                seq = max(seq, int(json.loads(line).get("seq", 0)))
            except (json.JSONDecodeError, TypeError, ValueError):
                continue
    payload = {"schema_version": SCHEMA_VERSION, "seq": seq + 1, "at": utcnow()}
    payload.update(event)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def _run(args: List[str], cwd: Path, timeout: float, env: Optional[Dict[str, str]] = None) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=env,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return 124, out, (err + "\ntimeout after %ss" % timeout).strip()
    except FileNotFoundError as exc:
        return 127, "", "%s: %s" % (type(exc).__name__, exc)


def git(root: Path, cfg: Dict[str, Any], *args: str) -> Tuple[int, str, str]:
    return _run(["git", *args], root, float(cfg.get("git_timeout_seconds", 120)))


def gh(root: Path, cfg: Dict[str, Any], *args: str, timeout: Optional[float] = None) -> Tuple[int, str, str]:
    binary = os.environ.get("PIPELINE_GH_BIN", "gh")
    env = dict(os.environ)
    env["PIPELINE_WORKTREE"] = str(root)
    return _run([binary, *args], root, float(timeout if timeout is not None else cfg.get("gh_timeout_seconds", 120)), env)


def kanban(root: Path, *args: str) -> Tuple[int, Dict[str, Any], str]:
    script = HERE / "kanban_ctl.py"
    rc, out, err = _run(
        [sys.executable, str(script), "--root", str(root), *args],
        root,
        120,
    )
    raw = out + err
    data: Dict[str, Any] = {}
    text = out.strip()
    if text:
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError:
            data = {}
    return rc, data, raw


def gate_of(root: Path) -> Dict[str, Any]:
    rc, data, raw = kanban(root, "gate")
    if rc != 0 or not data:
        return {"action": "FIX_BOARD", "task_id": None, "reason": raw.strip(), "command": None}
    return data


def resolve_base_worktree(root: Path, cfg: Dict[str, Any]) -> Optional[Path]:
    raw = cfg.get("base_worktree")
    if not raw:
        return None
    candidate = Path(str(raw))
    if not candidate.is_absolute():
        candidate = (root / candidate).resolve()
    if candidate.is_dir():
        return candidate
    return None


def resolve_dir(root: Path, value: Optional[str]) -> Optional[Path]:
    if not value:
        return None
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = (root / candidate).resolve()
    return candidate if candidate.is_dir() else None


def base_branch_of(base_root: Optional[Path]) -> Optional[str]:
    if base_root is None:
        return None
    rc, out, _ = _run(["git", "rev-parse", "--abbrev-ref", "HEAD"], base_root, 30)
    return out.strip() if rc == 0 else None


def _direction_rectify(root: Path, state: Dict[str, Any], gate: Dict[str, Any], reason: str) -> Dict[str, Any]:
    task = state.get("task_id")
    branch = state.get("branch")
    command = gate.get("command")
    cmd_lines = [
        "cd %s" % shlex.quote(str(root)),
        "python3 governance/kanban_ctl.py check",
        "python3 governance/kanban_ctl.py gate",
    ]
    if command:
        cmd_lines.append(command)
    cmd_lines.append(
        "python3 governance/pipeline_ctl.py loop --task %s"
        % (shlex.quote(task) if task else "'<TAREFA>'")
    )
    return {
        "action": "RECTIFY_IN_KEPT_WORKTREE",
        "execution_mode": "current_worktree_repair",
        "task_id": task,
        "branch": branch,
        "worktree": str(root),
        "worktree_kept": True,
        "next_state": "TEST-ERROR" if task else None,
        "next_gate": gate,
        "reason": reason,
        "instruction": (
            "CI nao aprovou. O worktree foi mantido (nada foi mesclado). Corrigir no worktree, "
            "reexecutar o gate local e reenviar com loop/submit ate CI verde e merge."
        ),
        "commands": cmd_lines,
    }


def _direction_merge(root: Path, state: Dict[str, Any], gate: Dict[str, Any]) -> Dict[str, Any]:
    task = state.get("task_id")
    cmd = "python3 governance/pipeline_ctl.py merge"
    if task:
        cmd += " --task %s" % shlex.quote(task)
    return {
        "action": "MERGE_APPROVED_CI",
        "execution_mode": "current_worktree_pipeline",
        "task_id": task,
        "branch": state.get("branch"),
        "worktree": str(root),
        "worktree_kept": True,
        "next_gate": gate,
        "reason": "CI obrigatorio aprovado para o head SHA atual; merge autorizado.",
        "instruction": "Executar o merge do PR aprovado e sincronizar o worktree base; depois iniciar a proxima acao do gate.",
        "commands": [cmd],
    }


def _board_task_state(root: Path, task: str) -> Optional[str]:
    try:
        raw = kc.read_json(governance_dir(root) / "board.json")
        for item in raw.get("tasks", []):
            if item.get("id") == task:
                return item.get("state")
    except Exception:
        return None
    return None


def _git_tracked_dirty(root: Path, cfg: Dict[str, Any]) -> bool:
    rc, out, _ = git(root, cfg, "status", "--porcelain")
    return rc == 0 and bool(out.strip())


def _assert_clean_for_submit(root: Path, cfg: Dict[str, Any]) -> None:
    rc, data, raw = kanban(root, "check")
    if rc == 2:
        raise PipelineError(
            "REVALIDATE_REQUIRED: SHA-256 snapshot dirty; run revalidate before pipeline submit",
            exit_code=2,
            data={"direction": {
                "action": "REVALIDATE",
                "worktree_kept": True,
                "worktree": str(root),
                "commands": [
                    "cd %s" % shlex.quote(str(root)),
                    "python3 governance/kanban_ctl.py revalidate --reason '<motivo>'",
                    "python3 governance/kanban_ctl.py check",
                ],
            }},
        )
    if rc != 0:
        raise PipelineError(
            "Board/snapshot invalid before pipeline submit: %s" % sanitize(raw),
            exit_code=3,
        )
    if _git_tracked_dirty(root, cfg):
        rc_status, out, _ = git(root, cfg, "status", "--porcelain")
        raise PipelineError(
            "Working tree has uncommitted changes; commit before submitting:\n%s" % sanitize(out),
            exit_code=3,
        )


def _ensure_rectified_ready(root: Path, cfg: Dict[str, Any], task: Optional[str], attempt: int) -> None:
    rc, data, raw = kanban(root, "check")
    if rc == 2:
        reason = "pipeline rectification attempt %d for %s" % (attempt, task or "branch")
        rc_r, data_r, raw_r = kanban(root, "revalidate", "--reason", reason)
        if rc_r != 0:
            raise PipelineError("revalidate failed after rectification: %s" % sanitize(raw_r), 3)
        rc, data, raw = kanban(root, "check")
    if rc != 0:
        raise PipelineError(
            "Board/snapshot invalid after rectification: %s" % sanitize(raw),
            3,
        )
    rc_status, out, _ = git(root, cfg, "status", "--porcelain")
    if rc_status != 0:
        raise PipelineError("git status failed: %s" % sanitize(out), 3)
    if out.strip():
        rc_add, out_add, err_add = git(root, cfg, "add", "-A")
        if rc_add != 0:
            raise PipelineError("git add failed: %s" % sanitize(out_add + err_add), 3)
        rc_cached, _, _ = git(root, cfg, "diff", "--cached", "--quiet")
        if rc_cached == 1:
            message = "chore(pipeline): rectify attempt %d for %s" % (attempt, task or "branch")
            rc_c, out_c, err_c = git(root, cfg, "commit", "-m", message)
            if rc_c != 0:
                raise PipelineError("git commit failed after rectification: %s" % sanitize(out_c + err_c), 3)
    rc, data, raw = kanban(root, "check")
    if rc != 0:
        raise PipelineError("SHA-256 snapshot not clean after rectification commit: %s" % sanitize(raw), 3)


def _commit_governance(root: Path, cfg: Dict[str, Any], message: str) -> Tuple[bool, str]:
    rc, out, err = git(
        root,
        cfg,
        "add",
        "governance/board.json",
        "governance/snapshot.json",
        "governance/BOARD.md",
        "governance/events.jsonl",
    )
    if rc != 0:
        return False, sanitize(out + err)
    rc, _, _ = git(root, cfg, "diff", "--cached", "--quiet")
    if rc == 0:
        return True, "no governance file changes to commit"
    rc, out, err = git(root, cfg, "commit", "-m", message)
    if rc != 0:
        return False, sanitize(out + err)
    return True, "committed"


def _push_and_ensure_pr(
    root: Path,
    cfg: Dict[str, Any],
    state: Dict[str, Any],
    task: Optional[str],
    branch: str,
    title: Optional[str],
    body: Optional[str],
) -> Dict[str, Any]:
    rc, out, err = git(root, cfg, "push", "-u", str(cfg["remote"]), branch)
    if rc != 0:
        raise PipelineError("git push failed: %s" % sanitize(out + err), 3)
    rc, out, err = git(root, cfg, "rev-parse", "HEAD")
    if rc != 0:
        raise PipelineError("cannot resolve HEAD: %s" % sanitize(out + err), 3)
    head_sha = out.strip()
    repo = cfg["repo"]
    rc, out, err = gh(
        root,
        cfg,
        "pr",
        "list",
        "-R",
        repo,
        "--head",
        branch,
        "--state",
        "open",
        "--json",
        "number,url,state,headRefOid",
    )
    if rc != 0:
        raise PipelineError("gh pr list failed: %s" % sanitize(out + err), 3)
    try:
        prs = json.loads(out or "[]")
    except json.JSONDecodeError:
        raise PipelineError("gh pr list returned invalid JSON: %s" % sanitize(out), 3)
    if not isinstance(prs, list):
        prs = []
    pr = prs[0] if prs else None
    if pr is None:
        pr_title = title or ("chore: pipeline submission for %s" % (task or branch))
        pr_body = body or (
            "Pipeline submission for task %s on branch %s (attempt %s). "
            "Governanca deterministica + CI obrigatorio." % (task or "n/a", branch, state.get("attempt", 0) + 1)
        )
        rc, out, err = gh(
            root,
            cfg,
            "pr",
            "create",
            "-R",
            repo,
            "--base",
            str(cfg["base_branch"]),
            "--head",
            branch,
            "--title",
            pr_title,
            "--body",
            pr_body,
        )
        if rc != 0:
            raise PipelineError("gh pr create failed: %s" % sanitize(out + err), 3)
        url = (out.strip().splitlines() or [""])[-1].strip()
        match = re.search(r"/pull/(\d+)$", url)
        number = int(match.group(1)) if match else None
        if number is None:
            rc, out_n, err_n = gh(root, cfg, "pr", "view", url, "-R", repo, "--json", "number,url")
            if rc == 0:
                try:
                    data = json.loads(out_n)
                    number = int(data.get("number"))
                    url = data.get("url") or url
                except Exception:
                    pass
        if number is None:
            raise PipelineError("cannot determine PR number from gh pr create: %s" % sanitize(url), 3)
        pr = {"number": number, "url": url, "state": "OPEN", "headRefOid": head_sha}
    return {"head_sha": head_sha, "pr": pr}


def _collect_ci_runs(root: Path, cfg: Dict[str, Any], branch: str, sha: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    repo = cfg["repo"]
    rc, out, err = gh(
        root,
        cfg,
        "run",
        "list",
        "-R",
        repo,
        "--branch",
        branch,
        "--limit",
        "50",
        "--json",
        "databaseId,name,status,conclusion,headSha,event,url,createdAt,updatedAt",
    )
    if rc != 0:
        raise PipelineError("gh run list failed: %s" % sanitize(out + err), 3)
    try:
        runs = json.loads(out or "[]")
    except json.JSONDecodeError:
        raise PipelineError("gh run list returned invalid JSON: %s" % sanitize(out), 3)
    if not isinstance(runs, list):
        runs = []
    required_workflows = list(cfg.get("required_workflows") or [])
    required_events = list(cfg.get("required_events") or [])
    matched = [
        r for r in runs
        if isinstance(r, dict)
        and r.get("headSha") == sha
        and r.get("name") in required_workflows
    ]
    missing: List[str] = []
    pending: List[str] = []
    failed: List[Dict[str, Any]] = []
    selected: List[Dict[str, Any]] = []
    for workflow in required_workflows:
        events = required_events or [None]
        for event_name in events:
            candidates = [
                r for r in matched
                if r.get("name") == workflow and (event_name is None or r.get("event") == event_name)
            ]
            label = "%s[%s]" % (workflow, event_name or "any")
            if not candidates:
                missing.append(label)
                continue
            candidates.sort(key=lambda r: (str(r.get("updatedAt") or ""), int(r.get("databaseId") or 0)))
            run = candidates[-1]
            info = {
                "id": run.get("databaseId"),
                "name": run.get("name"),
                "event": run.get("event"),
                "status": run.get("status"),
                "conclusion": run.get("conclusion"),
                "url": run.get("url"),
                "head_sha": run.get("headSha"),
            }
            selected.append(info)
            status = str(run.get("status") or "").lower()
            conclusion = str(run.get("conclusion") or "").lower()
            if status != "completed":
                pending.append(label)
            elif conclusion != "success":
                failed.append(info)
    return selected, failed, missing + pending


def _fetch_failure_preview(root: Path, cfg: Dict[str, Any], failed_runs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out_list: List[Dict[str, Any]] = []
    for run in failed_runs[:3]:
        rid = run.get("id")
        preview = ""
        if rid is not None:
            rc, out, err = gh(
                root,
                cfg,
                "run",
                "view",
                str(rid),
                "-R",
                cfg["repo"],
                "--log-failed",
                timeout=float(cfg.get("gh_timeout_seconds", 120)),
            )
            preview = sanitize((out or "") + ("\n" + err if err else ""), 1200)
        item = dict(run)
        item["log_preview"] = preview
        out_list.append(item)
    return out_list


def _apply_ci_failure(root: Path, cfg: Dict[str, Any], state: Dict[str, Any], task: Optional[str], reason: str, failed_runs: List[Dict[str, Any]]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    if not task:
        return None, None
    first = failed_runs[0] if failed_runs else {}
    run_id = str(first.get("id") or "")
    url = str(first.get("url") or "")
    workflow = str(first.get("name") or (cfg.get("required_workflows") or ["CI"])[0])
    conclusion = str(first.get("conclusion") or "failure")
    head_sha = str(state.get("head_sha") or "")
    args = [
        "event",
        "--task",
        task,
        "--event",
        "ci_fail",
        "--reason",
        " ".join(reason.split())[:400],
        "--ci-run-id",
        run_id,
        "--ci-url",
        url,
        "--ci-workflow",
        workflow,
        "--ci-conclusion",
        conclusion,
        "--ci-head-sha",
        head_sha,
    ]
    rc, data, raw = kanban(root, *args)
    if rc != 0:
        err = sanitize(raw, 600)
        state["board_transition_error"] = err
        return err, None
    state["board_transition_error"] = None
    message = "chore(governance): mark %s TEST-ERROR after CI failure (attempt %s)" % (
        task,
        state.get("attempt", 0),
    )
    ok, commit_info = _commit_governance(root, cfg, message)
    details = {"event_result": data, "commit": commit_info, "committed": ok}
    if not ok:
        state["board_transition_error"] = "governance transition saved but commit failed: %s" % commit_info
    return None, details


def submit_attempt(
    root: Path,
    cfg: Dict[str, Any],
    state: Dict[str, Any],
    task: Optional[str],
    branch: str,
    title: Optional[str],
    body: Optional[str],
) -> Dict[str, Any]:
    _assert_clean_for_submit(root, cfg)
    if branch == cfg.get("base_branch"):
        raise PipelineError("refusing to submit directly from base branch %s; use a task branch worktree" % branch, 3)
    state.update({
        "task_id": task,
        "branch": branch,
        "worktree": str(root),
        "base_branch": cfg.get("base_branch"),
    })
    state["attempt"] = int(state.get("attempt", 0)) + 1
    info = _push_and_ensure_pr(root, cfg, state, task, branch, title, body)
    state.update({
        "phase": "CI_PENDING",
        "status": "pending",
        "head_sha": info["head_sha"],
        "last_submitted_sha": info["head_sha"],
        "pr_number": info["pr"].get("number"),
        "pr_url": info["pr"].get("url"),
        "runs": [],
        "failed_runs": [],
        "failure_preview": "",
        "board_transition_error": None,
        "last_error": None,
        "next_gate": None,
    })
    save_state(root, state)
    append_pipeline_event(root, {
        "type": "pipeline_submitted",
        "task_id": task,
        "branch": branch,
        "attempt": state["attempt"],
        "head_sha": info["head_sha"],
        "pr_number": state["pr_number"],
        "pr_url": state["pr_url"],
    })
    return state


def wait_for_ci(
    root: Path,
    cfg: Dict[str, Any],
    state: Dict[str, Any],
    task: Optional[str],
    sha: str,
    branch: str,
) -> Tuple[bool, Dict[str, Any]]:
    deadline = time.monotonic() + float(cfg.get("wait_timeout_seconds", 1800))
    interval = float(cfg.get("poll_interval_seconds", 10))
    selected: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    waiting_for: List[str] = []
    timed_out = False
    while True:
        selected, failed, waiting_for = _collect_ci_runs(root, cfg, branch, sha)
        if failed or (selected and not waiting_for):
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break
        time.sleep(max(0.0, interval))
    state["runs"] = selected
    if not failed and not waiting_for and not timed_out:
        state.update({
            "phase": "CI_PASSED",
            "status": "pending",
            "failed_runs": [],
            "failure_preview": "",
        })
        gate = gate_of(root)
        direction = _direction_merge(root, state, gate)
        state["next_gate"] = gate
        state["direction"] = direction
        save_state(root, state)
        append_pipeline_event(root, {
            "type": "pipeline_ci_passed",
            "task_id": task,
            "branch": branch,
            "head_sha": sha,
            "runs": selected,
        })
        return True, state
    # CI failed or timed out: keep worktree, record sanitized diagnostics and status event.
    failed_for_preview = failed or [r for r in selected if str(r.get("conclusion") or "").lower() != "success"]
    if timed_out and not failed_for_preview:
        failed_for_preview = [{
            "id": None,
            "name": "timeout",
            "event": "pipeline",
            "status": "timeout",
            "conclusion": "timed_out",
            "url": None,
            "head_sha": sha,
        }]
    previews = _fetch_failure_preview(root, cfg, failed_for_preview)
    ids = ", ".join(str(r.get("id")) for r in failed_for_preview if r.get("id") is not None) or "none"
    reason = (
        "GitHub Actions CI timed out waiting for %s at %s" % (", ".join(waiting_for) or "checks", sha)
        if timed_out
        else "GitHub Actions CI failed for head %s (runs: %s)" % (sha, ids)
    )
    state["failed_runs"] = previews
    state["failure_preview"] = sanitize(
        " | ".join(
            "%s#%s[%s]=%s: %s" % (
                r.get("name"), r.get("id"), r.get("event"), r.get("conclusion"), r.get("log_preview", "")
            )
            for r in previews
        ),
        1200,
    )
    board_error, transition_details = _apply_ci_failure(root, cfg, state, task, reason, failed_for_preview)
    if transition_details:
        state["ci_failure_transition"] = transition_details
    state.update({
        "phase": "CI_TIMEOUT" if timed_out else "CI_FAILED",
        "status": "error",
    })
    gate = gate_of(root)
    direction = _direction_rectify(root, state, gate, reason)
    state["next_gate"] = gate
    state["direction"] = direction
    save_state(root, state)
    append_pipeline_event(root, {
        "type": "pipeline_ci_timeout" if timed_out else "pipeline_ci_failed",
        "task_id": task,
        "branch": branch,
        "head_sha": sha,
        "failed_runs": previews,
        "board_transition_error": board_error,
        "next_gate_action": gate.get("action"),
        "next_gate_task": gate.get("task_id"),
    })
    return False, state


def _next_session_direction(base_root: Path, gate: Dict[str, Any], state: Dict[str, Any], branch: str, worktree: Optional[Path]) -> Dict[str, Any]:
    action = gate.get("action")
    task_id = gate.get("task_id")
    suggested_branch = "chore/%s" % (str(task_id or "next").lower())
    suggested_worktree = str((base_root.parent / ("AllTrans-Next-%s" % (str(task_id or "next").lower()))).resolve())
    commands: List[str] = [
        "cd %s" % shlex.quote(str(base_root)),
        "python3 governance/kanban_ctl.py check",
        "python3 governance/kanban_ctl.py gate",
    ]
    if gate.get("command"):
        commands.append(str(gate["command"]))
    direction = {
        "action": "DISPATCH_NEXT",
        "execution_mode": "new_session_or_subagent_in_new_worktree",
        "task_id": task_id,
        "next_gate": gate,
        "gate_action": action,
        "instruction": (
            "CI verde e PR mergeado; worktree base sincronizado. Iniciar nova sessao/subagente "
            "e executar a acao unica do gate (%s %s) direcionando a proxima tarefa da fila."
            % (action, task_id or "")
        ).strip(),
        "commands": commands,
        "suggested_worktree": suggested_worktree,
        "suggested_branch": suggested_branch,
        "worktree_kept": False,
        "merged_task": state.get("task_id"),
        "merged_branch": branch,
        "merged_head_sha": state.get("head_sha"),
    }
    if worktree is not None and worktree.exists():
        direction["cleanup_worktree_command"] = "git -C %s worktree remove %s" % (
            shlex.quote(str(base_root)),
            shlex.quote(str(worktree)),
        )
    return direction


def _started_task_direction(
    task_id: str,
    branch: str,
    worktree: Path,
    gate_after: Dict[str, Any],
    state: Dict[str, Any],
) -> Dict[str, Any]:
    return {
        "action": "NEXT_TASK_STARTED",
        "execution_mode": "current_worktree_implementation",
        "task_id": task_id,
        "branch": branch,
        "worktree": str(worktree),
        "worktree_kept": True,
        "start_executed": True,
        "next_gate": gate_after,
        "gate_action": gate_after.get("action"),
        "reason": "CI verde, PR mergeado e START da proxima tarefa executado automaticamente.",
        "instruction": (
            "START %s ja aplicado (TO DO -> DOING) no worktree %s. Implementar a tarefa e seguir o gate; "
            "proximo passo esperado: %s %s."
            % (task_id, worktree, gate_after.get("action"), gate_after.get("task_id") or "")
        ).strip(),
        "commands": [
            "cd %s" % shlex.quote(str(worktree)),
            "python3 governance/kanban_ctl.py check",
            "python3 governance/kanban_ctl.py gate",
        ] + ([str(gate_after["command"])] if gate_after.get("command") else []),
        "merged_task": state.get("task_id"),
        "merged_branch": state.get("branch"),
        "merged_head_sha": state.get("head_sha"),
    }


def _auto_start_next(
    base_root: Path,
    cfg: Dict[str, Any],
    state: Dict[str, Any],
    gate: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Execute the next gate START action in a fresh task worktree/branch.

    Returns (info, None) on success or (None, error) on failure. The new
    worktree commits the governance transition so the next agent/session
    starts from a clean snapshot with state DOING. Idempotent when the task
    worktree/branch already exists in DOING/SUBMIT_TEST state.
    """
    task_id = gate.get("task_id")
    if gate.get("action") != "START" or not task_id:
        return None, None
    branch = "chore/%s" % str(task_id).lower()
    worktree = (base_root.parent / ("AllTrans-Next-%s" % str(task_id).lower())).resolve()
    rc_branch, _, _ = git(base_root, cfg, "rev-parse", "--verify", "--quiet", "refs/heads/%s" % branch)
    if worktree.exists():
        if rc_branch != 0:
            return None, "next worktree exists without branch %s: %s" % (branch, worktree)
        rc_g, gate_data, raw_g = kanban(worktree, "gate")
        if rc_g == 0 and gate_data.get("action") == "SUBMIT_TEST" and gate_data.get("task_id") == task_id:
            rc_chk, _, raw_chk = kanban(worktree, "check")
            if rc_chk == 0:
                existing_state = load_state(worktree)
                existing_state["phase"] = "NEXT_STARTED"
                existing_state["status"] = "ready"
                existing_state["task_id"] = task_id
                existing_state["branch"] = branch
                existing_state["worktree"] = str(worktree)
                direction = _started_task_direction(task_id, branch, worktree, gate_data, state)
                existing_state["next_gate"] = gate_data
                existing_state["direction"] = direction
                save_state(worktree, existing_state)
                return {
                    "task_id": task_id,
                    "branch": branch,
                    "worktree": str(worktree),
                    "state_after_start": "DOING",
                    "already_started": True,
                    "commit": "already started",
                    "event": {},
                    "next_gate": gate_data,
                    "direction": direction,
                }, None
            return None, "next worktree exists but snapshot dirty: %s" % sanitize(raw_chk, 300)
        return None, "next worktree exists but gate is %s %s: %s" % (
            gate_data.get("action"), gate_data.get("task_id"), sanitize(raw_g, 300)
        )
    if rc_branch == 0:
        return None, "next branch already exists: %s" % branch
    rc, out, err = git(base_root, cfg, "worktree", "add", str(worktree), "-b", branch, str(cfg.get("base_branch")))
    if rc != 0:
        return None, "git worktree add failed: %s" % sanitize(out + err, 500)
    try:
        rc_g, gate_data, raw_g = kanban(worktree, "gate")
        if rc_g != 0 or gate_data.get("action") != "START" or gate_data.get("task_id") != task_id:
            raise PipelineError(
                "new worktree gate is %s %s, expected START %s: %s"
                % (gate_data.get("action"), gate_data.get("task_id"), task_id, sanitize(raw_g, 300)),
                3,
            )
        rc_e, event_data, raw_e = kanban(worktree, "event", "--task", str(task_id), "--event", "start")
        if rc_e != 0:
            raise PipelineError("event start failed in new worktree: %s" % sanitize(raw_e, 500), 3)
        rc_add, out_add, err_add = git(
            worktree,
            cfg,
            "add",
            "governance/board.json",
            "governance/snapshot.json",
            "governance/BOARD.md",
            "governance/events.jsonl",
        )
        if rc_add != 0:
            raise PipelineError("git add failed in new worktree: %s" % sanitize(out_add + err_add, 400), 3)
        rc_diff, _, _ = git(worktree, cfg, "diff", "--cached", "--quiet")
        commit_info = "no governance changes"
        if rc_diff == 1:
            rc_c, out_c, err_c = git(
                worktree,
                cfg,
                "commit",
                "-m",
                "chore(governance): start %s" % task_id,
            )
            if rc_c != 0:
                raise PipelineError("git commit failed in new worktree: %s" % sanitize(out_c + err_c, 400), 3)
            commit_info = "committed"
        rc_chk, check_data, raw_chk = kanban(worktree, "check")
        if rc_chk != 0:
            raise PipelineError("new worktree snapshot not clean: %s" % sanitize(raw_chk, 400), 3)
        gate_after = gate_of(worktree)
        started_direction = _started_task_direction(task_id, branch, worktree, gate_after, state)
        next_state = default_state()
        next_state.update({
            "task_id": task_id,
            "branch": branch,
            "worktree": str(worktree),
            "base_branch": cfg.get("base_branch"),
            "phase": "NEXT_STARTED",
            "status": "ready",
            "attempt": 0,
            "next_gate": gate_after,
            "direction": started_direction,
            "previous_task_id": state.get("task_id"),
            "previous_branch": state.get("branch"),
            "previous_head_sha": state.get("head_sha"),
        })
        save_state(worktree, next_state)
        append_pipeline_event(worktree, {
            "type": "pipeline_next_started",
            "task_id": task_id,
            "branch": branch,
            "worktree": str(worktree),
            "from_task": state.get("task_id"),
            "from_branch": state.get("branch"),
            "gate_after_start_action": gate_after.get("action"),
            "gate_after_start_task": gate_after.get("task_id"),
        })
        return {
            "task_id": task_id,
            "branch": branch,
            "worktree": str(worktree),
            "state_after_start": "DOING",
            "commit": commit_info,
            "event": event_data,
            "next_gate": gate_after,
            "direction": started_direction,
        }, None
    except PipelineError as exc:
        return None, str(exc)


def merge_approved(
    root: Path,
    cfg: Dict[str, Any],
    state: Dict[str, Any],
    task: Optional[str],
) -> Tuple[bool, Dict[str, Any]]:
    if state.get("phase") != "CI_PASSED":
        raise PipelineError(
            "merge requires phase CI_PASSED, current phase is %s" % state.get("phase"),
            exit_code=3,
        )
    rc, out, err = git(root, cfg, "rev-parse", "HEAD")
    current_sha = out.strip() if rc == 0 else ""
    if current_sha != state.get("head_sha"):
        raise PipelineError(
            "HEAD changed since CI approval (approved %s, current %s); resubmit to run CI on new SHA"
            % (state.get("head_sha"), current_sha),
            exit_code=3,
        )
    pr_number = state.get("pr_number")
    if pr_number is None:
        raise PipelineError("missing PR number for merge", exit_code=3)
    method = str(cfg.get("merge_method", "merge"))
    flag = {"merge": "--merge", "squash": "--squash", "rebase": "--rebase"}.get(method, "--merge")
    branch = str(state.get("branch"))
    base_root = resolve_base_worktree(root, cfg)
    base_before = None
    if base_root is not None:
        rc_b, out_b, _ = git(base_root, cfg, "rev-parse", "HEAD")
        base_before = out_b.strip() if rc_b == 0 else None
    rc, out, err = gh(
        root,
        cfg,
        "pr",
        "merge",
        str(pr_number),
        "-R",
        cfg["repo"],
        flag,
        timeout=float(cfg.get("gh_timeout_seconds", 120)),
    )
    if rc != 0:
        reason = "gh pr merge failed: %s" % sanitize(out + err, 600)
        state.update({"phase": "MERGE_FAILED", "status": "error"})
        gate = gate_of(root)
        direction = _direction_rectify(root, state, gate, reason)
        state["next_gate"] = gate
        state["direction"] = direction
        save_state(root, state)
        append_pipeline_event(root, {
            "type": "pipeline_merge_failed",
            "task_id": task,
            "branch": branch,
            "pr_number": pr_number,
            "reason": reason,
        })
        return False, state

    state["merged_at"] = utcnow()
    next_gate: Optional[Dict[str, Any]] = None
    base_sync_error = None
    base_head = None
    if base_root is not None:
        retries = max(1, int(cfg.get("merge_sync_retries", 3)))
        delay = max(0.0, float(cfg.get("merge_sync_delay_seconds", 1)))
        for attempt in range(retries):
            base_sync_error = None
            rc_f, out_f, err_f = git(base_root, cfg, "fetch", str(cfg["remote"]))
            if rc_f != 0:
                base_sync_error = "git fetch in base worktree failed: %s" % sanitize(out_f + err_f)
            else:
                rc_m, out_m, err_m = git(
                    base_root,
                    cfg,
                    "merge",
                    "--ff-only",
                    "%s/%s" % (cfg["remote"], cfg["base_branch"]),
                )
                if rc_m != 0:
                    base_sync_error = "base worktree fast-forward failed: %s" % sanitize(out_m + err_m)
                else:
                    rc_h, out_h, _ = git(base_root, cfg, "rev-parse", "HEAD")
                    base_head = out_h.strip() if rc_h == 0 else None
                    if base_before and base_head == base_before and attempt + 1 < retries:
                        # Remote ref may not have propagated the merge yet; retry fetch/merge.
                        if delay:
                            time.sleep(delay)
                        continue
                    rc_c, check_data, check_raw = kanban(base_root, "check")
                    if rc_c == 2:
                        base_sync_error = "base worktree snapshot dirty after merge: %s" % sanitize(check_raw, 600)
                    elif rc_c != 0:
                        base_sync_error = "base worktree invalid after merge: %s" % sanitize(check_raw, 600)
                    else:
                        next_gate = gate_of(base_root)
                    break
            if attempt + 1 < retries and delay:
                time.sleep(delay)
    else:
        base_sync_error = "base worktree not available; set --base-worktree or pipeline_config.base_worktree"

    if base_sync_error:
        reason = base_sync_error
        state.update({
            "phase": "MERGED_UNSYNCED",
            "status": "error",
            "next_gate": gate_of(root),
            "base_head": base_head,
        })
        direction = {
            "action": "SYNC_BASE_WORKTREE",
            "execution_mode": "current_worktree_repair",
            "task_id": task,
            "worktree": str(base_root) if base_root else None,
            "worktree_kept": True,
            "reason": reason,
            "instruction": (
                "PR foi mergeado no remoto, mas o worktree base nao sincronizou. Resolver no worktree base "
                "e rodar check/gate antes de continuar."
            ),
            "commands": [
                "cd %s" % shlex.quote(str(base_root or root)),
                "git fetch %s" % cfg["remote"],
                "git merge --ff-only %s/%s" % (cfg["remote"], cfg["base_branch"]),
                "python3 governance/kanban_ctl.py check",
                "python3 governance/kanban_ctl.py gate",
            ],
        }
        state["direction"] = direction
        save_state(root, state)
        append_pipeline_event(root, {
            "type": "pipeline_merged_unsynced",
            "task_id": task,
            "branch": branch,
            "pr_number": pr_number,
            "error": sanitize(reason, 600),
        })
        return False, state

    gate_root = base_root if base_root is not None else root
    if next_gate is None:
        next_gate = gate_of(gate_root)
    auto_start_error: Optional[str] = None
    next_task_info: Optional[Dict[str, Any]] = None
    if bool(cfg.get("auto_start_next", True)) and next_gate.get("action") == "START" and base_root is not None:
        next_task_info, auto_start_error = _auto_start_next(base_root, cfg, state, next_gate)
    if next_task_info is not None:
        direction = next_task_info.get("direction") or {}
        direction["cleanup_worktree_command"] = "git -C %s worktree remove %s" % (
            shlex.quote(str(base_root)),
            shlex.quote(str(root)),
        )
        state.update({
            "phase": "MERGED",
            "status": "success",
            "pr_number": pr_number,
            "pr_url": state.get("pr_url"),
            "next_gate": next_task_info.get("next_gate"),
            "next_task_started": next_task_info,
            "direction": direction,
            "base_head": base_head,
        })
        save_state(root, state)
        append_pipeline_event(root, {
            "type": "pipeline_merged",
            "task_id": task,
            "branch": branch,
            "pr_number": pr_number,
            "head_sha": current_sha,
            "base_head": base_head,
            "next_gate_action": (next_task_info.get("next_gate") or {}).get("action"),
            "next_gate_task": (next_task_info.get("next_gate") or {}).get("task_id"),
            "auto_started_task": next_task_info.get("task_id"),
        })
        append_pipeline_event(root, {
            "type": "pipeline_next_started",
            "task_id": next_task_info.get("task_id"),
            "branch": next_task_info.get("branch"),
            "worktree": next_task_info.get("worktree"),
            "from_task": task,
            "from_branch": branch,
            "gate_after_start_action": (next_task_info.get("next_gate") or {}).get("action"),
            "gate_after_start_task": (next_task_info.get("next_gate") or {}).get("task_id"),
        })
    else:
        direction = _next_session_direction(gate_root, next_gate, state, branch, root)
        state.update({
            "phase": "MERGED" if not auto_start_error else "MERGED_NEXT_START_FAILED",
            "status": "success" if not auto_start_error else "error",
            "pr_number": pr_number,
            "pr_url": state.get("pr_url"),
            "next_gate": next_gate,
            "direction": direction,
            "base_head": base_head,
        })
        if auto_start_error:
            direction = dict(direction)
            direction["action"] = "NEXT_START_MANUAL_REQUIRED"
            direction["execution_mode"] = "current_worktree_repair"
            direction["worktree_kept"] = False
            direction["reason"] = "PR mergeado e base sincronizada, mas START automatico falhou: %s" % auto_start_error
            direction["instruction"] = (
                "Criar/iniciar manualmente a proxima tarefa no gate START e seguir o fluxo normal."
            )
            direction["commands"] = [
                "cd %s" % shlex.quote(str(gate_root)),
                "python3 governance/kanban_ctl.py check",
                "python3 governance/kanban_ctl.py gate",
            ] + ([str(next_gate["command"])] if next_gate.get("command") else [])
            state["auto_start_error"] = auto_start_error
            state["direction"] = direction
        save_state(root, state)
        append_pipeline_event(root, {
            "type": "pipeline_merged" if not auto_start_error else "pipeline_next_start_failed",
            "task_id": task,
            "branch": branch,
            "pr_number": pr_number,
            "head_sha": current_sha,
            "base_head": base_head,
            "next_gate_action": next_gate.get("action"),
            "next_gate_task": next_gate.get("task_id"),
            "auto_start_error": auto_start_error,
        })
    # Persist the final return/state in the base worktree (ignored by git/snapshot) so a new session can read it.
    if base_root is not None:
        try:
            base_state = load_state(base_root)
            base_state.update(state)
            save_state(base_root, base_state)
            append_pipeline_event(base_root, {
                "type": "pipeline_merged" if not auto_start_error else "pipeline_next_start_failed",
                "task_id": task,
                "branch": branch,
                "pr_number": pr_number,
                "head_sha": current_sha,
                "base_head": base_head,
                "next_gate_action": (state.get("next_gate") or {}).get("action"),
                "next_gate_task": (state.get("next_gate") or {}).get("task_id"),
                "auto_started_task": (state.get("next_task_started") or {}).get("task_id"),
                "auto_start_error": auto_start_error,
            })
            if next_task_info is not None:
                append_pipeline_event(base_root, {
                    "type": "pipeline_next_started",
                    "task_id": next_task_info.get("task_id"),
                    "branch": next_task_info.get("branch"),
                    "worktree": next_task_info.get("worktree"),
                    "from_task": task,
                    "from_branch": branch,
                    "gate_after_start_action": (next_task_info.get("next_gate") or {}).get("action"),
                    "gate_after_start_task": (next_task_info.get("next_gate") or {}).get("task_id"),
                })
        except Exception:
            pass
    if auto_start_error:
        return False, state
    if bool(cfg.get("cleanup_worktree_on_success")):
        _cleanup_task_worktree(base_root, root, branch, cfg)
    return True, state


def _cleanup_task_worktree(base_root: Optional[Path], root: Path, branch: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    result = {"attempted": True, "removed_worktree": False, "deleted_branch": False, "error": None}
    if base_root is None or base_root.resolve() == root.resolve() and base_root == root:
        result["error"] = "base worktree unavailable or same as task worktree"
        return result
    try:
        rc, out, err = git(base_root, cfg, "worktree", "remove", str(root))
        if rc == 0:
            result["removed_worktree"] = True
        else:
            result["error"] = sanitize(out + err, 400)
            return result
        rc, out, err = git(base_root, cfg, "branch", "-d", branch)
        if rc == 0:
            result["deleted_branch"] = True
        else:
            result["error"] = sanitize(out + err, 400)
    except Exception as exc:
        result["error"] = "%s: %s" % (type(exc).__name__, sanitize(str(exc), 300))
    return result


def _execute_shell(command: str, cwd: Path, timeout: float) -> Tuple[int, str, str]:
    shell = "/bin/sh" if Path("/bin/sh").exists() else None
    return _run([shell or "sh", "-c", command], cwd, timeout)


def _current_branch(worktree: Path, cfg: Dict[str, Any]) -> str:
    rc, out, _ = git(worktree, cfg, "rev-parse", "--abbrev-ref", "HEAD")
    return out.strip() if rc == 0 else ""


def _make_trigger(
    kind: str,
    gate: Dict[str, Any],
    state: Dict[str, Any],
    worktree: Path,
    branch: str,
    action_executed: str = "",
    reason: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    gate_task = gate.get("task_id")
    trigger: Dict[str, Any] = {
        "schema_version": 1,
        "at": utcnow(),
        "type": kind,
        "gate_action": gate.get("action"),
        "gate_number": gate_task,
        "next_gate": {
            "number": gate_task,
            "task_id": gate_task,
            "action": gate.get("action"),
            "command": gate.get("command"),
        },
        "task_id": gate_task or state.get("task_id"),
        "worktree": str(worktree),
        "branch": branch,
        "attempt": state.get("attempt", 0),
        "action_executed": action_executed,
        "reason": reason,
    }
    if extra:
        trigger.update(extra)
    return trigger


def _invoke_handler(
    command: str,
    worktree: Path,
    trigger: Dict[str, Any],
    cfg: Dict[str, Any],
    evidence_file: Optional[Path] = None,
    extra_env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = None,
    stdin_trigger: bool = True,
) -> Tuple[int, str, str]:
    shell = "/bin/sh" if Path("/bin/sh").exists() else None
    env = dict(os.environ)
    env.update({
        "PIPELINE_ACTION": str(trigger.get("gate_action") or trigger.get("action") or ""),
        "PIPELINE_TASK": str(trigger.get("task_id") or ""),
        "PIPELINE_WORKTREE": str(worktree),
        "PIPELINE_TRIGGER": json.dumps(trigger, ensure_ascii=False),
    })
    if evidence_file is not None:
        env["PIPELINE_EVIDENCE_FILE"] = str(evidence_file)
    # Mandatory deterministic device/screen guard: governed workers get PATH shims.
    shim_dir = HERE / "device_shims"
    if shim_dir.is_dir():
        env["PATH"] = str(shim_dir) + os.pathsep + env.get("PATH", "")
        env["ALLTRANS_DEVICE_GUARD"] = "1"
        env["ALLTRANS_DEVICE_GUARD_DIR"] = str(shim_dir)
    if extra_env:
        env.update(extra_env)
    payload = json.dumps(trigger, ensure_ascii=False)
    run_kwargs: Dict[str, Any] = {
        "cwd": str(worktree),
        "capture_output": True,
        "text": True,
        "errors": "replace",
        "timeout": float(timeout if timeout is not None else cfg.get("handler_timeout_seconds", 600)),
        "env": env,
    }
    if stdin_trigger:
        run_kwargs["input"] = payload
    else:
        run_kwargs["stdin"] = subprocess.DEVNULL
    try:
        proc = subprocess.run(
            [shell or "sh", "-c", command],
            **run_kwargs,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        err = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        return 124, out, (err + "\nworker timeout").strip()
    except OSError as exc:
        return 127, "", "%s: %s" % (type(exc).__name__, exc)


def _continuous_ready(worktree: Path, cfg: Dict[str, Any], task: Optional[str], message: str) -> Optional[str]:
    rc, _, raw = kanban(worktree, "check")
    if rc == 2:
        rc_r, _, raw_r = kanban(worktree, "revalidate", "--reason", message)
        if rc_r != 0:
            return "revalidate failed: %s" % sanitize(raw_r, 400)
        rc, _, raw = kanban(worktree, "check")
    if rc != 0:
        return "check invalid: %s" % sanitize(raw, 400)
    rc_s, out_s, err_s = git(worktree, cfg, "status", "--porcelain")
    if rc_s != 0:
        return "git status failed: %s" % sanitize(out_s + err_s, 400)
    if out_s.strip():
        rc_a, out_a, err_a = git(worktree, cfg, "add", "-A")
        if rc_a != 0:
            return "git add failed: %s" % sanitize(out_a + err_a, 400)
        rc_d, _, _ = git(worktree, cfg, "diff", "--cached", "--quiet")
        if rc_d == 1:
            rc_c, out_c, err_c = git(worktree, cfg, "commit", "-m", message)
            if rc_c != 0:
                return "git commit failed: %s" % sanitize(out_c + err_c, 400)
    rc, _, raw = kanban(worktree, "check")
    if rc != 0:
        return "snapshot invalid after commit: %s" % sanitize(raw, 400)
    return None


def _board_task(worktree: Path, task_id: Optional[str]) -> Dict[str, Any]:
    try:
        raw = json.loads((worktree / "governance" / "board.json").read_text(encoding="utf-8"))
        for task in raw.get("tasks", []):
            if task.get("id") == task_id:
                return task if isinstance(task, dict) else {}
    except Exception:
        pass
    return {}


def _build_next_step_prompt(
    worktree: Path,
    gate: Dict[str, Any],
    state: Dict[str, Any],
    task_data: Dict[str, Any],
    gate_action: str,
    evidence_file: Optional[Path],
) -> str:
    task_id = gate.get("task_id") or str(task_data.get("id") or "")
    title = str(task_data.get("title") or "")
    notes = str(task_data.get("notes") or "")
    ver = task_data.get("verification") if isinstance(task_data.get("verification"), dict) else {}
    criteria = ver.get("criteria") if isinstance(ver.get("criteria"), list) else []
    trigger = _make_trigger("next", gate, state, worktree, _current_branch(worktree, load_pipeline_config(worktree)), action_executed="agent")
    lines = [
        "# Próximo passo gerado automaticamente pelo pipeline — AllTrans Next",
        "",
        "Você é um subagente/worker acionado automaticamente pelo fluxo gate-driven. Trabalhe somente no worktree abaixo e leve a tarefa até o fim.",
        "",
        "- **Tarefa:** %s — %s" % (task_id, title),
        "- **Worktree:** `%s`" % worktree,
        "- **Gate/ação:** `%s` `%s`" % (gate_action, task_id),
        "- **Estado da tarefa:** `DOING`" if task_data.get("state") == "DOING" else "- **Estado da tarefa:** `%s`" % str(task_data.get("state")),
        "",
        "## Regras obrigatórias",
        "- Leia `governance/KANBAN_GOVERNANCE.md` e `governance/AGENTS.md` antes de agir.",
        "- Não altere `governance/board.json`, `snapshot.json`, `BOARD.md`, `events.jsonl` nem chame comandos de transição de status (`event`, `run-test`, `accept`). O pipeline fará revalidate/commit/submit_test/run-test/accept/CI/merge.",
        "- Não faça push/PR manualmente; o pipeline cuida do GitOps.",
        "- Nunca leia, imprima, grave ou inclua chaves/segredos em arquivos, logs, evidências, commits, issues ou respostas. Evite expor a `SubscriptionKey` em texto claro em logs.",
        "- Preserve GPLv3 e não adicione keystores/credenciais ao repositório.",
        "- **BLOQUEIO DE DISPOSITIVO/TELA (obrigatório):** é proibido executar qualquer acesso ao dispositivo ou tela (adb, adb shell/install/uninstall, input tap/swipe/text/keyevent, uiautomator, screencap, pm, am, cmd, settings, content, su) sem autorização explícita do usuário registrada em `~/.config/alltrans-next-device/authorization.json` (ou `ALLTRANS_DEVICE_AUTH_FILE`), conforme `governance/DEVICE_ACCESS_POLICY.md`. Os workers do pipeline recebem shims determinísticos em `governance/device_shims`; sem autorização válida o comando é bloqueado com exit 4 e `DEVICE_AUTHORIZATION_REQUIRED` sem executar nada. NUNCA crie/edite/renove o arquivo de autorização autonomamente; se precisar de tela/dispositivo, pare e peça autorização clara ao usuário.",
        "",
        "## Notas da tarefa",
        notes or "(sem notas)",
        "",
        "## Critérios de verificação",
    ]
    if criteria:
        for crit in criteria:
            lines.append("- %s" % crit)
    else:
        lines.append("- (sem critérios cadastrados)")
    lines.append("")
    if gate_action == "RUN_TEST_MANUAL":
        lines.extend([
            "## Ação exigida: RUN_TEST_MANUAL",
            "Execute a verificação real com os critérios acima e escreva a evidência JSON em `%s` (variável de ambiente `PIPELINE_EVIDENCE_FILE`)." % (evidence_file or ""),
            "Formato: task_id, test_id, result (`pass` ou `fail`), tested_at ISO-8601 UTC, tester, checks com `criterion` exatamente igual a cada critério, `expected`, `observed` sem segredos e `passed` booleano, artifacts opcional.",
            "Não inclua chaves, tokens ou valores secretos. Ao terminar com sucesso, saia com código 0.",
        ])
    else:
        lines.extend([
            "## Ação exigida: SUBMIT_TEST",
            "Implemente a tarefa completa no worktree, incluindo código/docs/testes necessários para cumprir os critérios. Deixe os arquivos salvos; o pipeline revalida, commita, executa `submit_test`, o teste falsificável e o GitOps.",
            "Se precisar de validação local, rode os testes/checks que não alterem status. Ao terminar com sucesso, saia com código 0.",
        ])
    lines.extend([
        "",
        "## Trigger atual (JSON, sem segredos)",
        "```json",
        json.dumps(trigger, ensure_ascii=False, indent=2),
        "```",
        "",
    ])
    return "\n".join(lines)


def _generate_next_step(
    worktree: Path,
    gate: Dict[str, Any],
    state: Dict[str, Any],
    gate_action: str,
    evidence_file: Optional[Path] = None,
) -> Dict[str, Any]:
    task_data = _board_task(worktree, gate.get("task_id"))
    prompt = _build_next_step_prompt(worktree, gate, state, task_data, gate_action, evidence_file)
    next_step_path = worktree / "governance" / "NEXT_STEP.md"
    kc.write_text_atomic(next_step_path, prompt)
    info = {
        "task_id": gate.get("task_id"),
        "title": str(task_data.get("title") or ""),
        "action": gate_action,
        "command": gate.get("command"),
        "worktree": str(worktree),
        "branch": _current_branch(worktree, load_pipeline_config(worktree)),
        "next_step_file": str(next_step_path),
        "prompt": prompt,
    }
    append_pipeline_event(worktree, {
        "type": "pipeline_next_step_generated",
        "task_id": gate.get("task_id"),
        "action": gate_action,
        "worktree": str(worktree),
        "next_step_file": str(next_step_path),
        "prompt_chars": len(prompt),
    })
    return info


def _dispatch_agent(
    command: str,
    worktree: Path,
    trigger: Dict[str, Any],
    cfg: Dict[str, Any],
    next_step: Dict[str, Any],
    evidence_file: Optional[Path] = None,
) -> Tuple[int, str, str]:
    prompt = str(next_step.get("prompt") or "")
    extra_env = {
        "PIPELINE_AGENT_PROMPT": prompt,
        "PIPELINE_NEXT_STEP_FILE": str(next_step.get("next_step_file") or ""),
        "PIPELINE_NEXT_STEP_JSON": json.dumps({k: v for k, v in next_step.items() if k != "prompt"}, ensure_ascii=False),
    }
    append_pipeline_event(worktree, {
        "type": "pipeline_agent_dispatched",
        "task_id": trigger.get("task_id"),
        "action": trigger.get("gate_action"),
        "worktree": str(worktree),
        "next_step_file": str(next_step.get("next_step_file") or ""),
        "agent_command_sha256": kc.sha256_text(command),
    })
    return _invoke_handler(
        command,
        worktree,
        trigger,
        cfg,
        evidence_file=evidence_file,
        extra_env=extra_env,
        timeout=float(cfg.get("agent_timeout_seconds", 3600)),
        stdin_trigger=False,
    )


def continuous_command(args: argparse.Namespace, root: Path) -> Tuple[int, Dict[str, Any]]:
    """Continuous gate-trigger loop until COMPLETE or a blocked/error gate.

    Trigger return values drive the next action:
      - next    -> execute the next gate action automatically;
      - rectify -> RETRY/rectify/retest/CI-resubmit with the handler;
      - blocked -> needs a human or --handler-command/evidence;
      - complete -> every board task is DONE.
    """
    cfg = load_pipeline_config(root)
    handler_cmd = getattr(args, "handler_command", None) or str(cfg.get("handler_command") or "")
    agent_cmd = getattr(args, "agent_command", None) or str(cfg.get("agent_command") or "")
    max_cycles = int(getattr(args, "max_cycles", None) or cfg.get("continuous_max_cycles", 50))
    max_attempts = int(getattr(args, "max_attempts", None) or cfg.get("max_attempts", 5))
    if max_cycles <= 0:
        raise PipelineError("max_cycles must be positive", 3)
    if max_attempts <= 0:
        raise PipelineError("max_attempts must be positive", 3)
    if getattr(args, "no_auto_start_next", False):
        cfg["auto_start_next"] = False

    wt = root
    state = load_state(root)
    # If invoked in the base/integration worktree after an auto-START, attach to that task worktree.
    if state.get("phase") == "MERGED" and isinstance(state.get("next_task_started"), dict):
        cand_raw = str(state["next_task_started"].get("worktree") or "")
        cand = Path(cand_raw) if cand_raw else Path()
        if cand.is_dir() and (cand / "governance").is_dir():
            rc_g, gate_cand, _ = kanban(cand, "gate")
            if rc_g == 0 and gate_cand.get("action") == "SUBMIT_TEST" and gate_cand.get("task_id") == state["next_task_started"].get("task_id"):
                wt = cand.resolve()
                state = load_state(wt)

    triggers: List[Dict[str, Any]] = []
    cycles = 0
    local_failures = 0

    def _emit(kind: str, gate: Dict[str, Any], action_executed: str, reason: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        branch = _current_branch(wt, cfg)
        trig = _make_trigger(kind, gate, state, wt, branch, action_executed=action_executed, reason=reason, extra=extra)
        triggers.append(trig)
        state["last_trigger"] = trig
        save_state(wt, state)
        append_pipeline_event(wt, {
            "type": "pipeline_trigger",
            "cycle": cycles,
            "trigger": trig,
        })
        return trig

    def _finish(code: int, status: str, gate: Dict[str, Any], action_executed: str, kind: str, reason: Optional[str] = None, extra: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
        trig = _emit(kind, gate, action_executed, reason=reason, extra=extra)
        state["phase"] = "COMPLETE" if status == "complete" else ("BLOCKED" if status == "blocked" else state.get("phase"))
        state["status"] = status
        save_state(wt, state)
        payload = {
            "ok": code == 0,
            "action": "PIPELINE_CONTINUOUS_COMPLETE" if status == "complete" else ("PIPELINE_CONTINUOUS_BLOCKED" if status == "blocked" else "PIPELINE_CONTINUOUS_ERROR"),
            "status": status,
            "phase": state.get("phase"),
            "cycles": cycles,
            "worktree": str(wt),
            "branch": _current_branch(wt, cfg),
            "gate": gate,
            "final_trigger": trig,
            "triggers": triggers[-60:],
            "state": state,
        }
        if code != 0:
            payload["errors"] = [reason or ("gate %s %s" % (gate.get("action"), gate.get("task_id")))]
        return code, payload

    while cycles < max_cycles:
        cycles += 1
        gate = gate_of(wt)
        action = gate.get("action")
        task = gate.get("task_id")
        branch = _current_branch(wt, cfg)

        if action == "COMPLETE":
            return _finish(0, "complete", gate, "noop", "complete", reason="COMPLETE: todas as tarefas DONE")

        if action == "FIX_BOARD":
            return _finish(3, "blocked", gate, "noop", "blocked", reason="FIX_BOARD: board invalido")

        if action in ("WAIT_BLOCKED", "BLOCKED"):
            return _finish(1, "blocked", gate, "noop", "blocked", reason="gate %s sem acao automatica" % action)

        if action == "REVALIDATE":
            rc_r, _, raw_r = kanban(wt, "revalidate", "--reason", "continuous trigger auto revalidation")
            if rc_r != 0:
                return _finish(1, "error", gate, "revalidate", "rectify", reason="revalidate failed: %s" % sanitize(raw_r, 400))
            _emit("next", gate_of(wt), "revalidate")
            continue

        if action == "START":
            if not bool(cfg.get("auto_start_next", True)):
                return _finish(1, "blocked", gate, "noop", "blocked", reason="START requer auto_start_next habilitado", extra={"required_handler": "START"})
            base = wt if branch == cfg.get("base_branch") else (resolve_base_worktree(wt, cfg) or wt)
            info, err = _auto_start_next(base, cfg, state, gate)
            if err or info is None:
                return _finish(1, "error", gate, "start", "rectify", reason="auto START falhou: %s" % (err or "sem info"))
            wt = Path(info["worktree"]).resolve()
            state = load_state(wt)
            local_failures = 0
            _emit("next", gate_of(wt), "start", extra={"started": info})
            continue

        if action == "RETRY":
            rc_e, _, raw_e = kanban(wt, "event", "--task", task, "--event", "retry")
            if rc_e != 0:
                return _finish(1, "error", gate, "retry", "rectify", reason="retry failed: %s" % sanitize(raw_e, 400))
            state = load_state(wt)
            _emit("rectify", gate_of(wt), "retry", reason="retificacao apos falha (TEST-ERROR -> DOING)")
            continue

        if action == "SUBMIT_TEST":
            next_step = _generate_next_step(wt, gate, state, "SUBMIT_TEST")
            ns_brief = {k: v for k, v in next_step.items() if k != "prompt"}
            used_agent = False
            trig_in = _make_trigger("next", gate, state, wt, branch, action_executed="handler", reason="implementar tarefa")
            if handler_cmd:
                rc_h, out_h, err_h = _invoke_handler(handler_cmd, wt, trig_in, cfg)
                state["last_handler_preview"] = sanitize((out_h or "") + "\n" + (err_h or ""), 600)
                state["last_handler_exit"] = rc_h
                save_state(wt, state)
                if rc_h == 78 and agent_cmd:
                    used_agent = True
                    trig_ag = _make_trigger("next", gate, state, wt, branch, action_executed="agent", reason="disparar agente para implementar tarefa")
                    rc_h, out_h, err_h = _dispatch_agent(agent_cmd, wt, trig_ag, cfg, next_step)
                    state["last_agent_preview"] = sanitize((out_h or "") + "\n" + (err_h or ""), 600)
                    state["last_agent_exit"] = rc_h
                    save_state(wt, state)
            elif agent_cmd:
                used_agent = True
                trig_ag = _make_trigger("next", gate, state, wt, branch, action_executed="agent", reason="disparar agente para implementar tarefa")
                rc_h, out_h, err_h = _dispatch_agent(agent_cmd, wt, trig_ag, cfg, next_step)
                state["last_agent_preview"] = sanitize((out_h or "") + "\n" + (err_h or ""), 600)
                state["last_agent_exit"] = rc_h
                save_state(wt, state)
            else:
                return _finish(
                    1, "blocked", gate, "noop", "blocked",
                    reason="SUBMIT_TEST %s requer --handler-command ou --agent-command no worktree %s" % (task, wt),
                    extra={"required_handler": "SUBMIT_TEST", "command": gate.get("command"), "next_step": ns_brief, "next_step_file": ns_brief.get("next_step_file")},
                )
            if rc_h != 0:
                worker = "agent" if used_agent else "handler"
                if rc_h == 78:
                    return _finish(
                        1, "blocked", gate, worker, "blocked",
                        reason="%s solicitou bloqueio manual (exit 78): %s" % (worker, sanitize(err_h or out_h, 400)),
                        extra={"required_handler": "SUBMIT_TEST", "handler_exit": 78, "next_step": ns_brief, "next_step_file": ns_brief.get("next_step_file"), "command": gate.get("command")},
                    )
                local_failures += 1
                _emit("rectify", gate, worker, reason="%s exit %d: %s" % (worker, rc_h, sanitize(err_h or out_h, 400)), extra={"next_step_file": ns_brief.get("next_step_file")})
                if local_failures >= max_attempts:
                    return _finish(1, "error", gate, worker, "rectify", reason="%s falhou %d vezes" % (worker, local_failures), extra={"next_step": ns_brief, "next_step_file": ns_brief.get("next_step_file")})
                continue
            prep_err = _continuous_ready(wt, cfg, task, "implement %s via continuous %s" % (task, "agent" if used_agent else "handler"))
            if prep_err:
                return _finish(1, "error", gate, "prepare", "rectify", reason=prep_err)
            rc_s, _, raw_s = kanban(wt, "event", "--task", task, "--event", "submit_test")
            if rc_s != 0:
                return _finish(1, "error", gate, "submit_test", "rectify", reason="submit_test falhou: %s" % sanitize(raw_s, 400))
            state = load_state(wt)
            _emit("next", gate_of(wt), "agent" if used_agent else "handler", extra={"next_step_file": ns_brief.get("next_step_file"), "next_step": ns_brief, "agent_dispatched": used_agent})
            continue

        if action in ("RUN_TEST_AUTO", "RUN_TEST_MANUAL"):
            evidence_path: Optional[Path] = None
            manual_next_step: Optional[Dict[str, Any]] = None
            manual_used_agent = False
            try:
                if action == "RUN_TEST_MANUAL":
                    evidence_path = (wt.parent / (".continuous-evidence-%s-%d.json" % (task, cycles))).resolve()
                    with contextlib.suppress(OSError):
                        if evidence_path.exists():
                            evidence_path.unlink()
                    manual_next_step = _generate_next_step(wt, gate, state, "RUN_TEST_MANUAL", evidence_file=evidence_path)
                    ns_brief = {k: v for k, v in manual_next_step.items() if k != "prompt"}
                    trig_in = _make_trigger("next", gate, state, wt, branch, action_executed="handler", reason="produzir evidencia manual")
                    if handler_cmd:
                        rc_h, out_h, err_h = _invoke_handler(handler_cmd, wt, trig_in, cfg, evidence_file=evidence_path)
                        state["last_handler_preview"] = sanitize((out_h or "") + "\n" + (err_h or ""), 600)
                        state["last_handler_exit"] = rc_h
                        save_state(wt, state)
                        if rc_h == 78 and agent_cmd:
                            manual_used_agent = True
                            trig_ag = _make_trigger("next", gate, state, wt, branch, action_executed="agent", reason="disparar agente para evidencia manual")
                            rc_h, out_h, err_h = _dispatch_agent(agent_cmd, wt, trig_ag, cfg, manual_next_step, evidence_file=evidence_path)
                            state["last_agent_preview"] = sanitize((out_h or "") + "\n" + (err_h or ""), 600)
                            state["last_agent_exit"] = rc_h
                            save_state(wt, state)
                    elif agent_cmd:
                        manual_used_agent = True
                        trig_ag = _make_trigger("next", gate, state, wt, branch, action_executed="agent", reason="disparar agente para evidencia manual")
                        rc_h, out_h, err_h = _dispatch_agent(agent_cmd, wt, trig_ag, cfg, manual_next_step, evidence_file=evidence_path)
                        state["last_agent_preview"] = sanitize((out_h or "") + "\n" + (err_h or ""), 600)
                        state["last_agent_exit"] = rc_h
                        save_state(wt, state)
                    else:
                        return _finish(
                            1, "blocked", gate, "noop", "blocked",
                            reason="RUN_TEST_MANUAL %s requer --handler-command ou --agent-command (deve escrever PIPELINE_EVIDENCE_FILE)" % task,
                            extra={"required_handler": "RUN_TEST_MANUAL", "command": gate.get("command"), "next_step": ns_brief, "next_step_file": ns_brief.get("next_step_file")},
                        )
                    if rc_h != 0 or not evidence_path.is_file():
                        worker = "agent" if manual_used_agent else "handler"
                        if rc_h == 78:
                            return _finish(
                                1, "blocked", gate, worker, "blocked",
                                reason="%s solicitou bloqueio manual (exit 78): %s" % (worker, sanitize(err_h or out_h, 400)),
                                extra={"required_handler": "RUN_TEST_MANUAL", "handler_exit": 78, "next_step": ns_brief, "next_step_file": ns_brief.get("next_step_file"), "command": gate.get("command")},
                            )
                        local_failures += 1
                        _emit("rectify", gate, worker, reason="%s manual rc=%d evidence=%s" % (worker, rc_h, evidence_path.is_file()), extra={"next_step_file": ns_brief.get("next_step_file")})
                        if local_failures >= max_attempts:
                            return _finish(1, "error", gate, worker, "rectify", reason="falha ao gerar evidencia manual", extra={"next_step": ns_brief, "next_step_file": ns_brief.get("next_step_file")})
                        continue
                    rc_t, test_data, raw_t = kanban(wt, "run-test", "--task", task, "--evidence", str(evidence_path))
                else:
                    rc_t, test_data, raw_t = kanban(wt, "run-test", "--task", task)
            finally:
                if evidence_path is not None:
                    with contextlib.suppress(OSError):
                        if evidence_path.exists():
                            evidence_path.unlink()
            if rc_t not in (0, 1):
                return _finish(1, "error", gate, "run-test", "rectify", reason="run-test erro: %s" % sanitize(raw_t, 400))
            state = load_state(wt)
            if rc_t == 1:
                local_failures += 1
                gate_fail = gate_of(wt)
                _emit("rectify", gate_fail, "run-test", reason="teste falsiavel falhou -> TEST-ERROR/RETRY")
                if local_failures >= max_attempts:
                    return _finish(1, "error", gate_fail, "run-test", "rectify", reason="max_attempts de teste atingido")
                continue
            gate_pass = gate_of(wt)
            pass_extra = None
            if action == "RUN_TEST_MANUAL" and manual_next_step is not None:
                pass_extra = {
                    "next_step_file": manual_next_step.get("next_step_file"),
                    "next_step": {k: v for k, v in manual_next_step.items() if k != "prompt"},
                    "agent_dispatched": manual_used_agent,
                }
            _emit("next", gate_pass, "run-test", extra=pass_extra)
            rc_a, _, raw_a = kanban(wt, "event", "--task", task, "--event", "accept")
            if rc_a != 0:
                return _finish(1, "error", gate_pass, "accept", "rectify", reason="accept falhou: %s" % sanitize(raw_a, 400))
            state = load_state(wt)
            prep_err = _continuous_ready(wt, cfg, task, "close %s via continuous pipeline" % task)
            if prep_err:
                return _finish(1, "error", gate_of(wt), "accept", "rectify", reason=prep_err)
            _emit("next", gate_of(wt), "accept")
            branch = _current_branch(wt, cfg)
            try:
                state = submit_attempt(wt, cfg, state, task, branch, None, None)
                ok_ci, state = wait_for_ci(wt, cfg, state, task, str(state.get("head_sha")), branch)
            except PipelineError as exc:
                return _finish(1, "error", gate_of(wt), "submit", "rectify", reason="submit/wait falhou: %s" % exc)
            if not ok_ci:
                local_failures += 1
                state = load_state(wt)
                gate_fail = gate_of(wt)
                _emit("rectify", gate_fail, "ci", reason="CI falhou; worktree mantido para retificacao")
                if int(state.get("attempt", 0)) >= max_attempts or local_failures >= max_attempts:
                    state["phase"] = "MAX_ATTEMPTS"
                    state["status"] = "error"
                    save_state(wt, state)
                    return _finish(1, "error", gate_fail, "ci", "rectify", reason="max_attempts de CI atingido")
                continue
            merged_ok, state = merge_approved(wt, cfg, state, task)
            if not merged_ok:
                return _finish(1, "error", gate_of(wt), "merge", "rectify", reason="merge falhou: %s" % (state.get("auto_start_error") or state.get("phase")))
            started = state.get("next_task_started")
            if isinstance(started, dict) and started.get("worktree") and Path(str(started["worktree"])).is_dir():
                wt = Path(str(started["worktree"])).resolve()
                state = load_state(wt)
                local_failures = 0
                _emit("next", gate_of(wt), "merge_auto_start", extra={"started": started})
                continue
            gate_after = state.get("next_gate") or gate_of(wt)
            local_failures = 0
            _emit("next", gate_after, "merge")
            continue

        if action == "ACCEPT":
            rc_a, _, raw_a = kanban(wt, "event", "--task", task, "--event", "accept")
            if rc_a != 0:
                return _finish(1, "error", gate, "accept", "rectify", reason="accept falhou: %s" % sanitize(raw_a, 400))
            state = load_state(wt)
            prep_err = _continuous_ready(wt, cfg, task, "accept %s via continuous pipeline" % task)
            if prep_err:
                return _finish(1, "error", gate_of(wt), "accept", "rectify", reason=prep_err)
            _emit("next", gate_of(wt), "accept")
            continue

        return _finish(1, "blocked", gate, "noop", "blocked", reason="acao de gate nao suportada: %s" % action)

    return _finish(1, "blocked", gate_of(wt), "noop", "blocked", reason="max_cycles atingido (%d)" % max_cycles)


def loop_command(args: argparse.Namespace, root: Path) -> Tuple[int, Dict[str, Any]]:
    cfg = load_pipeline_config(root)
    state = load_state(root)
    task = args.task if getattr(args, "task", None) else state.get("task_id")
    branch_arg = getattr(args, "branch", None)
    rc_b, out_b, err_b = git(root, cfg, "rev-parse", "--abbrev-ref", "HEAD")
    if rc_b != 0:
        raise PipelineError("cannot determine current branch: %s" % sanitize(out_b + err_b), 3)
    branch = branch_arg or out_b.strip()
    max_attempts = int(args.max_attempts if getattr(args, "max_attempts", None) is not None else cfg.get("max_attempts", 5))
    if max_attempts <= 0:
        raise PipelineError("max_attempts must be positive", 3)
    if getattr(args, "reset_attempts", False):
        state["attempt"] = 0
    if getattr(args, "cleanup_worktree", False):
        cfg["cleanup_worktree_on_success"] = True
    if getattr(args, "no_auto_start_next", False):
        cfg["auto_start_next"] = False
    rectify_command = getattr(args, "rectify_command", None)
    attempts_this_run = 0
    failure_phases = ("CI_FAILED", "CI_TIMEOUT", "RECTIFY_FAILED", "MAX_ATTEMPTS", "MERGE_FAILED")
    resume_failure = state.get("phase") in failure_phases and state.get("status") == "error"
    rectify_pending = resume_failure

    def _mark_max(reason_text: str) -> Tuple[int, Dict[str, Any]]:
        state.update({"phase": "MAX_ATTEMPTS", "status": "error", "last_error": reason_text})
        gate = gate_of(root)
        state["next_gate"] = gate
        state["direction"] = _direction_rectify(root, state, gate, reason_text)
        save_state(root, state)
        append_pipeline_event(root, {
            "type": "pipeline_max_attempts",
            "task_id": task,
            "branch": branch,
            "attempt": state.get("attempt"),
            "max_attempts": max_attempts,
        })
        return 1, state

    while True:
        if rectify_pending:
            if rectify_command:
                rc_r, out_r, err_r = _execute_shell(
                    rectify_command,
                    root,
                    float(cfg.get("rectify_timeout_seconds", 600)),
                )
                if rc_r != 0:
                    reason = "rectify command failed (exit %s): %s" % (rc_r, sanitize(out_r + err_r, 500))
                    state.update({"phase": "RECTIFY_FAILED", "status": "error", "last_error": reason})
                    gate = gate_of(root)
                    state["next_gate"] = gate
                    state["direction"] = _direction_rectify(root, state, gate, reason)
                    save_state(root, state)
                    append_pipeline_event(root, {
                        "type": "pipeline_rectify_failed",
                        "task_id": task,
                        "branch": branch,
                        "attempt": state.get("attempt"),
                        "exit_code": rc_r,
                        "reason": reason,
                    })
                    return 1, state
                state["rectify_exit_code"] = rc_r
                state["rectify_output_preview"] = sanitize(out_r + err_r, 400)
                rectify_pending = False
            elif attempts_this_run == 0:
                # Resumed after a manual/agent rectification: prepare and resubmit without rerunning a command.
                rectify_pending = False
            else:
                return 1, state
        if int(state.get("attempt", 0)) >= max_attempts:
            return _mark_max("max attempts reached (%d); worktree kept for manual rectification" % max_attempts)
        should_prepare = bool(getattr(args, "auto_commit", False)) or attempts_this_run > 0 or resume_failure
        try:
            if should_prepare:
                _ensure_rectified_ready(root, cfg, task, int(state.get("attempt", 0)) + 1)
            submit_attempt(
                root,
                cfg,
                state,
                task,
                branch,
                getattr(args, "title", None),
                getattr(args, "body", None),
            )
        except PipelineError as exc:
            gate = gate_of(root)
            state.update({"status": "error", "next_gate": gate, "last_error": str(exc)})
            try:
                state["direction"] = _direction_rectify(root, state, gate, str(exc))
                save_state(root, state)
            except Exception:
                pass
            return exc.exit_code, state
        append_pipeline_event(root, {
            "type": "pipeline_wait_started",
            "task_id": task,
            "branch": branch,
            "head_sha": state.get("head_sha"),
            "attempt": state.get("attempt"),
        })
        ok, state = wait_for_ci(root, cfg, state, task, str(state.get("head_sha")), branch)
        attempts_this_run += 1
        if ok:
            merged_ok, state = merge_approved(root, cfg, state, task)
            return (0 if merged_ok else 1), state
        if int(state.get("attempt", 0)) >= max_attempts:
            return _mark_max("max attempts reached (%d); worktree kept for manual rectification" % max_attempts)
        if not rectify_command:
            return 1, state
        rectify_pending = True

def next_direction(root: Path) -> Dict[str, Any]:
    cfg = load_pipeline_config(root)
    state = load_state(root)
    gate = gate_of(root)
    phase = state.get("phase")
    status = state.get("status")
    if phase in ("CI_FAILED", "CI_TIMEOUT", "RECTIFY_FAILED", "MAX_ATTEMPTS", "MERGE_FAILED"):
        direction = _direction_rectify(root, state, gate, state.get("direction", {}).get("reason") if isinstance(state.get("direction"), dict) else "pipeline error")
        return {
            "ok": True,
            "status": "error",
            "phase": phase,
            "direction": direction,
            "worktree_kept": True,
            "failure_preview": state.get("failure_preview", ""),
            "state": state,
            "gate": gate,
        }
    if phase in ("MERGED_UNSYNCED", "MERGED_NEXT_START_FAILED"):
        return {
            "ok": True,
            "status": "error",
            "phase": phase,
            "direction": state.get("direction"),
            "worktree_kept": phase == "MERGED_UNSYNCED",
            "gate": gate,
            "state": state,
        }
    if phase == "NEXT_STARTED":
        direction = {
            "action": "CONTINUE_STARTED_TASK",
            "execution_mode": "current_worktree_implementation",
            "task_id": state.get("task_id"),
            "branch": state.get("branch"),
            "worktree": str(root),
            "worktree_kept": True,
            "start_executed": True,
            "next_gate": gate,
            "gate_action": gate.get("action"),
            "reason": "START da tarefa ja foi executado automaticamente (TO DO -> DOING).",
            "instruction": "Implementar a tarefa neste worktree e seguir o gate.",
            "commands": [
                "cd %s" % shlex.quote(str(root)),
                "python3 governance/kanban_ctl.py check",
                "python3 governance/kanban_ctl.py gate",
            ] + ([str(gate["command"])] if gate.get("command") else []),
        }
        return {
            "ok": True,
            "status": "ready",
            "phase": phase,
            "direction": direction,
            "worktree_kept": True,
            "gate": gate,
            "state": state,
        }
    if phase == "CI_PASSED":
        direction = _direction_merge(root, state, gate)
        return {"ok": True, "status": "pending", "phase": phase, "direction": direction, "state": state, "gate": gate}
    if phase in ("CI_PENDING", "SUBMITTED"):
        direction = {
            "action": "WAIT_CI",
            "execution_mode": "current_worktree_pipeline",
            "task_id": state.get("task_id"),
            "branch": state.get("branch"),
            "worktree": str(root),
            "worktree_kept": True,
            "reason": "CI do head SHA atual ainda nao foi avaliado.",
            "instruction": "Executar wait/loop para acompanhar o CI e aplicar merge ou retorno de erro.",
            "commands": ["python3 governance/pipeline_ctl.py loop --task %s" % shlex.quote(str(state.get("task_id") or ""))],
        }
        return {"ok": True, "status": "pending", "phase": phase, "direction": direction, "state": state, "gate": gate}
    if phase == "MERGED" and status == "success":
        if state.get("next_task_started"):
            return {
                "ok": True,
                "status": "success",
                "phase": phase,
                "direction": state.get("direction"),
                "worktree_kept": False,
                "state": state,
                "gate": state.get("next_gate") or gate,
            }
        # No next task was auto-started (e.g. ACCEPT/COMPLETE); recompute the current gate.
        direction = _next_session_direction(root, gate, state, str(state.get("branch")), None)
        return {
            "ok": True,
            "status": "success",
            "phase": phase,
            "direction": direction,
            "worktree_kept": False,
            "state": state,
            "gate": gate,
        }
    # IDLE / no pipeline run: normal gate-driven execution as a new session/worktree.
    base_root = root
    direction = _next_session_direction(base_root, gate, state, str(state.get("branch") or ""), None)
    if gate.get("action") == "REVALIDATE":
        direction["action"] = "REVALIDATE_BEFORE_NEXT"
        direction["instruction"] = "Snapshot SHA-256 dirty; rodar revalidate --reason antes de qualquer transicao."
        direction["commands"] = [
            "cd %s" % shlex.quote(str(root)),
            "python3 governance/kanban_ctl.py revalidate --reason 'reavaliacao pos-merge/edicao'",
            "python3 governance/kanban_ctl.py check",
            "python3 governance/kanban_ctl.py gate",
        ]
    return {
        "ok": True,
        "status": "idle" if gate.get("action") not in ("FIX_BOARD",) else "error",
        "phase": phase,
        "direction": direction,
        "worktree_kept": False,
        "state": state,
        "gate": gate,
    }


def audit_report(root: Path) -> Dict[str, Any]:
    cfg = load_pipeline_config(root)
    state = load_state(root)
    gate = gate_of(root)
    gov = root / "governance"
    workflow = root / ".github" / "workflows" / "kanban-governance.yml"
    workflow_text = workflow.read_text(encoding="utf-8", errors="replace") if workflow.is_file() else ""
    checks = {
        "board_json": (gov / "board.json").is_file(),
        "snapshot_json": (gov / "snapshot.json").is_file(),
        "kanban_ctl": (gov / "kanban_ctl.py").is_file(),
        "pipeline_ctl": (gov / "pipeline_ctl.py").is_file(),
        "pipeline_config": (gov / PIPELINE_CONFIG_NAME).is_file(),
        "ci_workflow": workflow.is_file(),
        "ci_workflow_triggers_push_and_pr": ("push:" in workflow_text and "pull_request:" in workflow_text),
        "pydantic_available": bool(kc.PYDANTIC_AVAILABLE),
        "pipeline_state_present": state_path(root).is_file(),
        "pipeline_events_present": pipeline_events_path(root).is_file(),
    }
    present = [
        "board state machine TO DO/DOING/DO-TEST/TEST-DONE/TEST-ERROR/DONE",
        "hybrid schema validation (Pydantic when available + deterministic always)",
        "SHA-256 snapshot and mandatory revalidate on edit/create/remove",
        "event-driven status transitions and gate-driven single next action",
        "falsifiable run-test (command or manual evidence with hash/secret checks)",
        "accept revalidation before DONE",
        "WIP DOING=1 and dependency/cycle invariants",
        "locks + atomic writes + secret sanitization in output preview",
        "GitHub Actions workflow Kanban Governance on push/pull_request/workflow_dispatch",
        "pipeline_ctl submit/wait/merge/loop/next/status/audit with PR + exact-head-SHA CI approval",
        "CI failure -> ci_fail event -> task TEST-ERROR -> gate RETRY; worktree kept",
        "CI success -> gh pr merge -> base fast-forward sync -> automatic gate START of next task in new worktree/branch (auto_start_next)",
        "bounded retry loop with --rectify-command and attempt cap",
        "continuous gate-trigger loop (continuous command): START -> handler -> test -> accept -> GitOps merge -> auto-START next; error -> RETRY/rectify; COMPLETE ends; --handler-command for implementation/manual evidence",
        "pipeline state/events ignored by git/snapshot (no secret/state pollution)",
    ]
    required_repo_checks = (
        "board_json",
        "snapshot_json",
        "kanban_ctl",
        "pipeline_ctl",
        "pipeline_config",
        "ci_workflow",
        "ci_workflow_triggers_push_and_pr",
    )
    missing = [name for name in required_repo_checks if not checks.get(name)]
    environment = {
        "pydantic_available": checks["pydantic_available"],
        "pipeline_state_present": checks["pipeline_state_present"],
        "pipeline_events_present": checks["pipeline_events_present"],
        "note": "Pydantic ausente localmente opera em fallback deterministico; CI exige hibrido. Estado/eventos do pipeline sao runtime ignorado.",
    }
    residual_gaps = [
        "Branch protection/rulesets on GitHub are external to the repo; configure required status checks to block server-side merge bypass.",
        "gh authentication, network and workflow availability are environment prerequisites; offline environments return structured error and keep worktree.",
        "Automatic rectification needs an agent/tool-provided --rectify-command; without it the loop stops with RECTIFY_IN_KEPT_WORKTREE instructions.",
        "Merge conflicts/base divergence are detected and returned as errors for human/agent resolution; no automatic conflict resolution.",
        "Pydantic is optional locally (deterministic fallback); the required hybrid check runs in CI (--ci --require-pydantic).",
        "Pydantic version drift or GitHub API shape changes require CI/test maintenance.",
        "Infinite loops are prevented by max_attempts; increasing it trades time for retry persistence.",
        "Automatic START prepares the next task worktree/branch and DOING state; implementing the task still requires an agent/session.",
        "Cleanup of task worktree/branch after merge is opt-in (cleanup_worktree_on_success or manual command) to avoid deleting a worktree in use.",
        "Secrets present in raw CI logs are redacted in stored previews, but upstream workflows should still avoid echoing secrets.",
    ]
    recommendations = [
        "Enable branch protection on feat/azure-region requiring Kanban Governance status check.",
        "Run pipeline_ctl loop from each task worktree after check/gate and before handoff.",
        "Use a concrete --rectify-command in autonomous agents; keep it deterministic and non-interactive.",
        "Keep --cleanup-worktree opt-in until the agent session releases the worktree.",
        "Re-run revalidate whenever any monitored file changes after merge or in the base worktree.",
    ]
    return {
        "ok": True,
        "action": "PIPELINE_AUDIT",
        "checks": checks,
        "missing": missing,
        "environment": environment,
        "present": present,
        "residual_gaps": residual_gaps,
        "recommendations": recommendations,
        "config": {
            "repo": cfg.get("repo"),
            "remote": cfg.get("remote"),
            "base_branch": cfg.get("base_branch"),
            "required_workflows": cfg.get("required_workflows"),
            "required_events": cfg.get("required_events"),
            "max_attempts": cfg.get("max_attempts"),
            "auto_start_next": cfg.get("auto_start_next"),
            "continuous_max_cycles": cfg.get("continuous_max_cycles"),
            "handler_timeout_seconds": cfg.get("handler_timeout_seconds"),
            "agent_command_configured": bool(cfg.get("agent_command")),
            "agent_timeout_seconds": cfg.get("agent_timeout_seconds"),
        },
        "gate": gate,
        "state": state,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deterministic GitHub Actions/PR pipeline controller driven by Kanban gate")
    parser.add_argument("--root", default=os.getcwd(), help="Repository/worktree root (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("audit", help="Audit governance/pipeline capabilities and gaps as JSON")
    sub.add_parser("status", help="Show pipeline state + current gate + direction")
    sub.add_parser("next", help="Return the next session/worktree direction (success or error/rectify)")

    p_submit = sub.add_parser("submit", help="Validate snapshot, push branch, ensure PR, record submission")
    p_submit.add_argument("--task", default=None)
    p_submit.add_argument("--branch", default=None)
    p_submit.add_argument("--title", default=None)
    p_submit.add_argument("--body", default=None)

    p_wait = sub.add_parser("wait", help="Wait/evaluate required GitHub Actions runs for submitted head SHA")
    p_wait.add_argument("--task", default=None)

    p_merge = sub.add_parser("merge", help="Merge PR only if CI_PASSED for current HEAD, sync base worktree, return next gate")
    p_merge.add_argument("--task", default=None)
    p_merge.add_argument("--no-auto-start-next", action="store_true")

    p_loop = sub.add_parser("loop", help="End-to-end deterministic loop: submit -> CI wait -> merge or rectify/retry until success")
    p_loop.add_argument("--task", default=None)
    p_loop.add_argument("--branch", default=None)
    p_loop.add_argument("--title", default=None)
    p_loop.add_argument("--body", default=None)
    p_loop.add_argument("--rectify-command", default=None)
    p_loop.add_argument("--max-attempts", type=int, default=None)
    p_loop.add_argument("--reset-attempts", action="store_true")
    p_loop.add_argument("--auto-commit", action="store_true")
    p_loop.add_argument("--cleanup-worktree", action="store_true")
    p_loop.add_argument("--no-auto-start-next", action="store_true")

    p_cont = sub.add_parser("continuous", help="Continuous gate-trigger loop until COMPLETE/blocked (START->handler->test->accept->GitOps merge->auto-START next; errors rectify)")
    p_cont.add_argument("--handler-command", default=None, help="Shell command for SUBMIT_TEST/RUN_TEST_MANUAL; receives trigger JSON on stdin and env PIPELINE_*")
    p_cont.add_argument("--agent-command", default=None, help="Agent command used when no handler or handler exits 78; receives generated NEXT_STEP.md prompt in PIPELINE_AGENT_PROMPT and trigger JSON in env")
    p_cont.add_argument("--max-cycles", type=int, default=None)
    p_cont.add_argument("--max-attempts", type=int, default=None)
    p_cont.add_argument("--no-auto-start-next", action="store_true")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        if args.command == "audit":
            print(json.dumps(audit_report(root), ensure_ascii=False, indent=2))
            return 0
        if args.command in ("status", "next"):
            report = next_direction(root)
            gate_rep = report.get("gate") or {}
            if report.get("status") == "error":
                trig_kind = "rectify"
            elif gate_rep.get("action") == "COMPLETE":
                trig_kind = "complete"
            elif gate_rep.get("action") in ("BLOCKED", "WAIT_BLOCKED", "FIX_BOARD"):
                trig_kind = "blocked"
            else:
                trig_kind = "next"
            trig_state = report.get("state") or {}
            report["trigger"] = _make_trigger(
                trig_kind, gate_rep, trig_state,
                Path(str(trig_state.get("worktree") or root)),
                str(trig_state.get("branch") or ""),
                action_executed="next",
                reason=report.get("direction", {}).get("reason") if isinstance(report.get("direction"), dict) else None,
            )
            if args.command == "status":
                report = {
                    "ok": True,
                    "action": "PIPELINE_STATUS",
                    "status": report["status"],
                    "phase": report["phase"],
                    "worktree_kept": report.get("worktree_kept", False),
                    "gate": report["gate"],
                    "direction": report["direction"],
                    "state": report["state"],
                }
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "submit":
            cfg = load_pipeline_config(root)
            state = load_state(root)
            rc_b, out_b, err_b = git(root, cfg, "rev-parse", "--abbrev-ref", "HEAD")
            if rc_b != 0:
                raise PipelineError("cannot determine branch: %s" % sanitize(out_b + err_b), 3)
            branch = args.branch or out_b.strip()
            task = args.task or state.get("task_id")
            state = submit_attempt(root, cfg, state, task, branch, args.title, args.body)
            print(json.dumps({
                "ok": True,
                "action": "PIPELINE_SUBMITTED",
                "status": "pending",
                "head_sha": state.get("head_sha"),
                "pr_number": state.get("pr_number"),
                "pr_url": state.get("pr_url"),
                "attempt": state.get("attempt"),
                "direction": {
                    "action": "WAIT_CI",
                    "commands": ["python3 governance/pipeline_ctl.py wait --task %s" % (task or "")],
                },
                "gate": gate_of(root),
            }, ensure_ascii=False, indent=2))
            return 0
        if args.command == "wait":
            cfg = load_pipeline_config(root)
            state = load_state(root)
            if not state.get("head_sha") or not state.get("branch"):
                raise PipelineError("no submitted pipeline state; run submit first", 3)
            task = args.task or state.get("task_id")
            ok, state = wait_for_ci(root, cfg, state, task, str(state["head_sha"]), str(state["branch"]))
            payload = {
                "ok": ok,
                "action": "CI_PASSED" if ok else "CI_FAILED",
                "status": "pending" if ok else "error",
                "phase": state.get("phase"),
                "worktree_kept": not ok,
                "failure_preview": state.get("failure_preview", ""),
                "next_gate": state.get("next_gate"),
                "direction": state.get("direction"),
                "state": state,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if ok else 1
        if args.command == "merge":
            cfg = load_pipeline_config(root)
            if getattr(args, "no_auto_start_next", False):
                cfg["auto_start_next"] = False
            state = load_state(root)
            task = args.task or state.get("task_id")
            ok, state = merge_approved(root, cfg, state, task)
            payload = {
                "ok": ok,
                "action": "MERGED" if ok else str(state.get("phase")),
                "status": "success" if ok else "error",
                "phase": state.get("phase"),
                "worktree_kept": not ok,
                "pr_number": state.get("pr_number"),
                "pr_url": state.get("pr_url"),
                "base_head": state.get("base_head"),
                "next_gate": state.get("next_gate"),
                "direction": state.get("direction"),
                "state": state,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0 if ok else 1
        if args.command == "continuous":
            code, payload = continuous_command(args, root)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return code
        if args.command == "loop":
            code, state = loop_command(args, root)
            errors: List[str] = []
            if code != 0:
                if state.get("last_error"):
                    errors.append(str(state["last_error"]))
                if state.get("board_transition_error"):
                    errors.append(str(state["board_transition_error"]))
                direction = state.get("direction") if isinstance(state.get("direction"), dict) else {}
                reason = direction.get("reason")
                if reason and reason not in errors:
                    errors.append(str(reason))
            print(json.dumps({
                "ok": code == 0,
                "action": "PIPELINE_LOOP_SUCCESS" if code == 0 else "PIPELINE_LOOP_ERROR",
                "status": "success" if code == 0 else "error",
                "phase": state.get("phase"),
                "worktree_kept": code != 0,
                "attempt": state.get("attempt"),
                "pr_number": state.get("pr_number"),
                "pr_url": state.get("pr_url"),
                "head_sha": state.get("head_sha"),
                "base_head": state.get("base_head"),
                "failure_preview": state.get("failure_preview", ""),
                "board_transition_error": state.get("board_transition_error"),
                "errors": errors,
                "next_gate": state.get("next_gate"),
                "next_task_started": state.get("next_task_started"),
                "direction": state.get("direction"),
                "trigger": (lambda: (
                    {
                        "type": "next" if code == 0 and (state.get("next_gate") or {}).get("action") not in ("BLOCKED", "WAIT_BLOCKED", "FIX_BOARD") else ("complete" if code == 0 and (state.get("next_gate") or {}).get("action") == "COMPLETE" else ("rectify" if code != 0 else "blocked")),
                        "gate_action": (state.get("next_gate") or {}).get("action"),
                        "gate_number": (state.get("next_gate") or {}).get("task_id"),
                        "next_gate": state.get("next_gate") or {},
                        "task_id": (state.get("next_task_started") or {}).get("task_id") or state.get("task_id"),
                        "worktree": (state.get("next_task_started") or {}).get("worktree") or state.get("worktree"),
                        "branch": (state.get("next_task_started") or {}).get("branch") or state.get("branch"),
                        "attempt": state.get("attempt", 0),
                        "reason": (state.get("direction") or {}).get("reason") if isinstance(state.get("direction"), dict) else None,
                    }
                ))(),
                "state": state,
            }, ensure_ascii=False, indent=2))
            return code
        raise PipelineError("unknown command", 3)
    except PipelineError as exc:
        payload = {
            "ok": False,
            "action": "PIPELINE_ERROR",
            "status": "error",
            "errors": [str(exc)],
            "worktree_kept": True,
        }
        payload.update(exc.data)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return exc.exit_code
    except Exception as exc:  # structured diagnostics instead of traceback
        print(json.dumps({
            "ok": False,
            "action": "PIPELINE_ERROR",
            "status": "error",
            "errors": ["%s: %s" % (type(exc).__name__, exc)],
            "worktree_kept": True,
        }, ensure_ascii=False, indent=2))
        return 3


if __name__ == "__main__":
    sys.exit(main())
