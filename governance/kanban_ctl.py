#!/usr/bin/env python3
"""Kanban governance controller for AllTrans-Next.

Hybrid validation:
  - Pydantic models validate the board when `pydantic` is importable.
  - Deterministic invariants ALWAYS run (schema, DAG, states, SHA-256 snapshot,
    state machine, falsifiable tests, gate-driven next action).

The controller is intentionally stdlib-only for its deterministic layer so it
runs in Termux and in GitHub Actions even if the optional Pydantic dependency
is not installed.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import fcntl
import hashlib
import heapq
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

SCHEMA_VERSION = 1
STATES = ["TO DO", "DOING", "DO-TEST", "TEST-DONE", "TEST-ERROR", "DONE"]
STATE_TAGS = {
    "TO DO": "[TO DO]",
    "DOING": "[DOING]",
    "DO-TEST": "[DO-TEST]",
    "TEST-DONE": "[TEST-DONE]",
    "TEST-ERROR": "[TEST-ERROR]",
    "DONE": "[DONE]",
}
# A dependency with min_state="DO-TEST" is considered satisfied by DO-TEST or
# better. TEST-ERROR intentionally ranks below DO-TEST so a failed test never
# satisfies a dependency.
STATE_RANK = {
    "TO DO": 0,
    "DOING": 1,
    "TEST-ERROR": 1,
    "DO-TEST": 2,
    "TEST-DONE": 3,
    "DONE": 4,
}
IMPACTS = ["critical", "high", "medium", "low", "optional"]
IMPACT_RANK = {name: idx for idx, name in enumerate(IMPACTS)}
MODES = ("command", "manual")
GENERATED_PREFIX = "governance/"
DEFAULT_CONFIG = {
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
        "exclude_components": [".git", ".gradle", "build", ".idea", "__pycache__"],
        "exclude_suffixes": [
            ".apk", ".aab", ".jks", ".keystore", ".so", ".dex", ".class",
            ".jar", ".pyc", ".log",
        ],
        "max_file_bytes": 5 * 1024 * 1024,
    },
}

PYDANTIC_AVAILABLE = False
PYDANTIC_VERSION = "unavailable"
PYDANTIC_IMPORT_ERROR = ""
try:  # optional hybrid layer
    import pydantic as _pydantic
    from pydantic import BaseModel
    from typing import Any as _Any

    PYDANTIC_VERSION = getattr(_pydantic, "VERSION", "unknown")

    class DependencyModel(BaseModel):  # type: ignore[misc,valid-type]
        id: str
        min_state: str = "TEST-DONE"

    class VerificationModel(BaseModel):  # type: ignore[misc,valid-type]
        mode: str
        test_id: str
        criteria: List[str]
        command: Optional[str] = None
        expected_exit: int = 0
        requires_task: Optional[str] = None
        timeout_seconds: int = 30

    class TaskModel(BaseModel):  # type: ignore[misc,valid-type]
        id: str
        title: str
        state: str
        impact: str
        dependencies: List[DependencyModel]
        notes: str = ""
        verification: VerificationModel
        last_test: Optional[Dict[str, _Any]] = None

    class BoardModel(BaseModel):  # type: ignore[misc,valid-type]
        schema_version: int
        board: str
        updated_at: str = ""
        revalidation: Dict[str, _Any] = {}
        tasks: List[TaskModel]

    PYDANTIC_AVAILABLE = True

except Exception as _exc:  # pragma: no cover - exercised when pydantic absent
    PYDANTIC_IMPORT_ERROR = "%s: %s" % (type(_exc).__name__, _exc)


class KanbanError(Exception):
    def __init__(self, message: str, exit_code: int = 3) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def utcnow() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = path.parent / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / (path.name + ".%d.tmp" % os.getpid())
    tmp.write_text(text, encoding="utf-8")
    try:
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            if tmp.exists():
                tmp.unlink()


def write_json_atomic(path: Path, data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    write_text_atomic(path, text)


def read_json(path: Path) -> Any:
    if not path.is_file():
        raise KanbanError("Missing required JSON file: %s" % path)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise KanbanError("Invalid JSON in %s: %s" % (path, exc)) from exc


class Repo:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.governance = self.root / "governance"
        self.config_path = self.governance / "config.json"
        self.board_path = self.governance / "board.json"
        self.snapshot_path = self.governance / "snapshot.json"
        self.events_path = self.governance / "events.jsonl"
        self.board_md_path = self.governance / "BOARD.md"
        self.evidence_dir = self.governance / "evidence"
        self.lock_path = self.governance / ".lock"


@contextlib.contextmanager
def repo_lock(repo: Repo, exclusive: bool = True) -> Iterator[None]:
    repo.governance.mkdir(parents=True, exist_ok=True)
    with repo.lock_path.open("a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def load_config(repo: Repo) -> Dict[str, Any]:
    if not repo.config_path.exists():
        return json.loads(json.dumps(DEFAULT_CONFIG))
    cfg = read_json(repo.config_path)
    if not isinstance(cfg, dict) or cfg.get("schema_version") != 1:
        raise KanbanError("Invalid governance/config.json schema_version")
    if not isinstance(cfg.get("watch"), dict):
        raise KanbanError("Invalid governance/config.json watch object")
    return cfg


def _rel_posix(path: Path, root: Path) -> str:
    """Lexical repo-relative path without following symlinks."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return os.path.relpath(str(path), str(root)).replace(os.sep, "/")


def _is_excluded(rel: str, watch_cfg: Dict[str, Any]) -> bool:
    rel = rel.replace(os.sep, "/")
    parts = rel.split("/")
    for comp in watch_cfg.get("exclude_components", []):
        if comp in parts:
            return True
    for raw_prefix in watch_cfg.get("exclude_prefixes", []):
        prefix = str(raw_prefix).replace(os.sep, "/").lstrip("./")
        if prefix.endswith("/"):
            candidate = rel if rel.endswith("/") else rel + "/"
            if candidate.startswith(prefix):
                return True
        elif rel == prefix or rel.startswith(prefix + "/"):
            return True
    suffixes = tuple(str(s) for s in watch_cfg.get("exclude_suffixes", []))
    if suffixes and rel.endswith(suffixes):
        return True
    return False


def iter_watch_files(repo: Repo, cfg: Dict[str, Any]) -> List[str]:
    watch_cfg = cfg["watch"]
    max_bytes = int(watch_cfg.get("max_file_bytes", 5 * 1024 * 1024))
    files: set[str] = set()
    for raw_root in watch_cfg.get("roots", ["."]):
        root = repo.root.resolve()
        item = root / str(raw_root)
        if item.is_symlink():
            continue
        try:
            item.relative_to(root)
        except ValueError:
            continue
        if item.is_file():
            rel = _rel_posix(item, root)
            if not _is_excluded(rel, watch_cfg):
                files.add(rel)
            continue
        if not item.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(item):
            current = Path(dirpath)
            kept_dirs = []
            for dname in sorted(dirnames):
                child = current / dname
                # Never traverse or hash symlinks; targets may escape the repo.
                if child.is_symlink():
                    continue
                rel_dir = _rel_posix(child, root) + "/"
                if not _is_excluded(rel_dir, watch_cfg):
                    kept_dirs.append(dname)
            dirnames[:] = kept_dirs
            for fname in sorted(filenames):
                fp = current / fname
                if fp.is_symlink():
                    continue
                rel = _rel_posix(fp, root)
                if _is_excluded(rel, watch_cfg):
                    continue
                try:
                    if fp.stat().st_size > max_bytes:
                        continue
                except OSError:
                    continue
                files.add(rel)
    return sorted(files)


def compute_live(repo: Repo, cfg: Dict[str, Any]) -> Dict[str, Any]:
    files: Dict[str, str] = {}
    for rel in iter_watch_files(repo, cfg):
        fp = repo.root / rel
        try:
            files[rel] = sha256_file(fp)
        except OSError:
            continue
    canonical = "\n".join("%s:%s" % (rel, files[rel]) for rel in sorted(files))
    board_sha = sha256_file(repo.board_path) if repo.board_path.is_file() else None
    return {
        "files": files,
        "tree_sha256": sha256_text(canonical),
        "board_sha256": board_sha,
    }


def load_snapshot(repo: Repo) -> Optional[Dict[str, Any]]:
    if not repo.snapshot_path.exists():
        return None
    snap = read_json(repo.snapshot_path)
    if not isinstance(snap, dict) or not isinstance(snap.get("files"), dict):
        raise KanbanError("Invalid governance/snapshot.json")
    return snap


def compare_snapshot(repo: Repo, cfg: Dict[str, Any]) -> Dict[str, Any]:
    live = compute_live(repo, cfg)
    snap = load_snapshot(repo)
    result: Dict[str, Any] = {
        "dirty": False,
        "snapshot_missing": False,
        "added": [],
        "removed": [],
        "modified": [],
        "board_modified": False,
        "live_tree_sha256": live["tree_sha256"],
        "recorded_tree_sha256": None,
        "board_sha256": live["board_sha256"],
        "file_count": len(live["files"]),
    }
    if snap is None:
        result["dirty"] = True
        result["snapshot_missing"] = True
        return result
    recorded = {str(k): str(v) for k, v in snap.get("files", {}).items()}
    result["recorded_tree_sha256"] = snap.get("tree_sha256")
    live_files = live["files"]
    result["added"] = sorted(set(live_files) - set(recorded))
    result["removed"] = sorted(set(recorded) - set(live_files))
    result["modified"] = sorted(
        rel for rel in (set(live_files) & set(recorded)) if live_files[rel] != recorded[rel]
    )
    result["board_modified"] = snap.get("board_sha256") != live["board_sha256"]
    result["dirty"] = bool(
        result["added"] or result["removed"] or result["modified"] or result["board_modified"]
    )
    return result


def pydantic_validate(raw: Any) -> List[str]:
    if not PYDANTIC_AVAILABLE:
        return []
    try:
        if hasattr(BoardModel, "model_validate"):
            BoardModel.model_validate(raw)  # pydantic v2
        else:
            BoardModel.parse_obj(raw)  # pydantic v1
        return []
    except Exception as exc:
        return ["pydantic validation error: %s" % exc]


def _deps_of(task: Dict[str, Any]) -> List[Dict[str, Any]]:
    deps = task.get("dependencies", [])
    if not isinstance(deps, list):
        return []
    out = []
    for dep in deps:
        if isinstance(dep, dict) and isinstance(dep.get("id"), str):
            out.append(dep)
    return out


def compute_order(raw: Dict[str, Any]) -> List[str]:
    tasks = raw.get("tasks", [])
    if not isinstance(tasks, list):
        raise KanbanError("tasks must be a list")
    by_id: Dict[str, Dict[str, Any]] = {}
    for task in tasks:
        if not isinstance(task, dict) or not isinstance(task.get("id"), str):
            raise KanbanError("Invalid task object while computing order")
        if task["id"] in by_id:
            raise KanbanError("Duplicate task id: %s" % task["id"])
        by_id[task["id"]] = task
    indegree = {tid: 0 for tid in by_id}
    successors: Dict[str, List[str]] = {tid: [] for tid in by_id}
    for tid, task in by_id.items():
        for dep in _deps_of(task):
            did = dep["id"]
            if did not in by_id:
                raise KanbanError("Unknown dependency %s referenced by %s" % (did, tid))
            indegree[tid] += 1
            successors[did].append(tid)
    heap: List[Tuple[int, int, str]] = []
    for tid, deg in indegree.items():
        if deg == 0:
            impact = str(by_id[tid].get("impact", "optional"))
            num = int(tid[1:]) if len(tid) > 1 and tid[1:].isdigit() else 9999
            heapq.heappush(heap, (IMPACT_RANK.get(impact, 99), num, tid))
    order: List[str] = []
    while heap:
        _, _, tid = heapq.heappop(heap)
        order.append(tid)
        for succ in sorted(successors[tid]):
            indegree[succ] -= 1
            if indegree[succ] == 0:
                impact = str(by_id[succ].get("impact", "optional"))
                num = int(succ[1:]) if len(succ) > 1 and succ[1:].isdigit() else 9999
                heapq.heappush(heap, (IMPACT_RANK.get(impact, 99), num, succ))
    if len(order) != len(by_id):
        raise KanbanError("Dependency graph contains a cycle")
    return order


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_board_data(raw: Any) -> List[str]:
    errors: List[str] = []
    errors.extend(pydantic_validate(raw))
    if not isinstance(raw, dict):
        errors.append("board root must be a JSON object")
        return errors
    if raw.get("schema_version") != SCHEMA_VERSION:
        errors.append("schema_version must be %d" % SCHEMA_VERSION)
    if not isinstance(raw.get("board"), str) or not raw["board"].strip():
        errors.append("board name must be a non-empty string")
    if "revalidation" in raw and not isinstance(raw.get("revalidation"), dict):
        errors.append("revalidation must be an object")
    tasks = raw.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        errors.append("tasks must be a non-empty list")
        return errors

    id_map: Dict[str, Dict[str, Any]] = {}
    dependency_refs: List[Tuple[str, str, str]] = []
    requires_refs: List[Tuple[str, str]] = []
    for idx, task in enumerate(tasks):
        prefix = "tasks[%d]" % idx
        if not isinstance(task, dict):
            errors.append("%s must be an object" % prefix)
            continue
        tid = task.get("id")
        if not isinstance(tid, str) or not re.fullmatch(r"K\d{2}", tid):
            errors.append("%s.id must match KNN" % prefix)
            continue
        if tid in id_map:
            errors.append("duplicate task id: %s" % tid)
            continue
        id_map[tid] = task
        prefix = tid
        for field in ("title", "notes"):
            if field in task and not isinstance(task.get(field), str):
                errors.append("%s.%s must be a string" % (prefix, field))
        if not isinstance(task.get("title"), str) or not task["title"].strip():
            errors.append("%s.title must be non-empty" % prefix)
        if task.get("state") not in STATES:
            errors.append("%s.state invalid: %r" % (prefix, task.get("state")))
        if task.get("impact") not in IMPACTS:
            errors.append("%s.impact invalid: %r" % (prefix, task.get("impact")))
        deps = task.get("dependencies")
        if not isinstance(deps, list):
            errors.append("%s.dependencies must be a list" % prefix)
        else:
            seen_deps = set()
            for j, dep in enumerate(deps):
                dprefix = "%s.dependencies[%d]" % (prefix, j)
                if not isinstance(dep, dict):
                    errors.append("%s must be an object" % dprefix)
                    continue
                did = dep.get("id")
                min_state = dep.get("min_state", "TEST-DONE")
                if not isinstance(did, str) or not re.fullmatch(r"K\d{2}", did):
                    errors.append("%s.id must match KNN" % dprefix)
                    continue
                if did == tid:
                    errors.append("%s self-dependency is forbidden" % dprefix)
                if did in seen_deps:
                    errors.append("%s duplicate dependency %s" % (dprefix, did))
                seen_deps.add(did)
                if min_state not in STATES:
                    errors.append("%s.min_state invalid: %r" % (dprefix, min_state))
                    continue
                dependency_refs.append((tid, did, min_state))
        ver = task.get("verification")
        if not isinstance(ver, dict):
            errors.append("%s.verification must be an object" % prefix)
        else:
            mode = ver.get("mode")
            if mode not in MODES:
                errors.append("%s.verification.mode invalid: %r" % (prefix, mode))
            if not isinstance(ver.get("test_id"), str) or not ver["test_id"].strip():
                errors.append("%s.verification.test_id must be non-empty" % prefix)
            criteria = ver.get("criteria")
            if (
                not isinstance(criteria, list)
                or not criteria
                or not all(isinstance(c, str) and c.strip() for c in criteria)
            ):
                errors.append("%s.verification.criteria must be a non-empty list of strings" % prefix)
            if mode == "command":
                if not isinstance(ver.get("command"), str) or not ver["command"].strip():
                    errors.append("%s.verification.command required for command mode" % prefix)
                if not _is_int(ver.get("expected_exit")):
                    errors.append("%s.verification.expected_exit must be int" % prefix)
            timeout = ver.get("timeout_seconds", 30)
            if not _is_int(timeout) or timeout <= 0:
                errors.append("%s.verification.timeout_seconds must be positive int" % prefix)
            req = ver.get("requires_task")
            if req is not None:
                if not isinstance(req, str) or not re.fullmatch(r"K\d{2}", req):
                    errors.append("%s.verification.requires_task must be KNN" % prefix)
                elif req == tid:
                    errors.append("%s.verification.requires_task cannot reference self" % prefix)
                else:
                    requires_refs.append((tid, req))
        if "last_test" in task and task["last_test"] is not None and not isinstance(task["last_test"], dict):
            errors.append("%s.last_test must be an object or null" % prefix)

    for owner, dep_id, _min_state in dependency_refs:
        if dep_id not in id_map:
            errors.append("%s references unknown dependency %s" % (owner, dep_id))
    for owner, req_id in requires_refs:
        if req_id not in id_map:
            errors.append("%s verification references unknown requires_task %s" % (owner, req_id))

    # DAG/cycle check
    try:
        compute_order(raw)
    except KanbanError as exc:
        errors.append(str(exc))

    # State-vs-dependency invariants for tasks that already left TO DO.
    for tid, task in id_map.items():
        state = task.get("state")
        if state not in STATE_RANK:
            continue
        if STATE_RANK[state] >= 1:
            for dep_id, dep in ((d.get("id"), d) for d in _deps_of(task)):
                if dep_id not in id_map:
                    continue
                min_state = dep.get("min_state", "TEST-DONE")
                dep_task = id_map[dep_id]
                if _is_transient_failed_dependency(dep_task):
                    continue
                dep_state = dep_task.get("state")
                if min_state in STATE_RANK and dep_state in STATE_RANK:
                    if STATE_RANK[dep_state] < STATE_RANK[min_state]:
                        errors.append(
                            "%s in state %s requires dependency %s >= %s (currently %s)"
                            % (tid, state, dep_id, min_state, dep_state)
                        )
    doing = [tid for tid, task in id_map.items() if task.get("state") == "DOING"]
    if len(doing) > 1:
        errors.append("WIP limit exceeded: DOING has %s (max 1)" % ", ".join(sorted(doing)))
    return errors


def load_board(repo: Repo) -> Tuple[Dict[str, Any], List[str]]:
    raw = read_json(repo.board_path)
    if not isinstance(raw, dict):
        return {}, ["board root must be a JSON object"]
    errors = validate_board_data(raw)
    return raw, errors


def _is_transient_failed_dependency(dep_task: Dict[str, Any]) -> bool:
    """A task retrying a failed test is transiently below min_state.

    Dependents that already advanced stay valid while the gate drives RETRY;
    new dependents are still blocked by deps_satisfied.
    """
    state = dep_task.get("state")
    if state == "TEST-ERROR":
        return True
    if state in ("DOING", "DO-TEST"):
        last_test = dep_task.get("last_test")
        return isinstance(last_test, dict) and last_test.get("result") == "fail"
    return False


def deps_satisfied(task: Dict[str, Any], by_id: Dict[str, Dict[str, Any]]) -> bool:
    for dep in _deps_of(task):
        did = dep.get("id")
        if did not in by_id:
            return False
        dep_task = by_id[did]
        if _is_transient_failed_dependency(dep_task):
            return False
        min_state = dep.get("min_state", "TEST-DONE")
        dep_state = dep_task.get("state")
        if min_state not in STATE_RANK or dep_state not in STATE_RANK:
            return False
        if STATE_RANK[dep_state] < STATE_RANK[min_state]:
            return False
    return True


def _command_hint(subcommand: str) -> str:
    return "python3 governance/kanban_ctl.py " + subcommand


def compute_gate(board: Dict[str, Any], snap: Dict[str, Any]) -> Dict[str, Any]:
    if snap.get("dirty"):
        changes = {
            "added": snap.get("added", []),
            "removed": snap.get("removed", []),
            "modified": snap.get("modified", []),
            "board_modified": snap.get("board_modified", False),
            "snapshot_missing": snap.get("snapshot_missing", False),
        }
        return {
            "action": "REVALIDATE",
            "task_id": None,
            "reason": "SHA-256 snapshot changed or was not initialised; re-evaluate order/impact/priority/status before any transition.",
            "changes": changes,
            "command": _command_hint("revalidate --reason '<motivo da reavaliacao>'"),
            "exit_condition": "revalidate grava novo snapshot SHA-256 e libera o gate.",
        }
    order = compute_order(board)
    by_id = {t["id"]: t for t in board["tasks"]}

    for tid in order:
        task = by_id[tid]
        if task["state"] == "DOING":
            return {
                "action": "SUBMIT_TEST",
                "task_id": tid,
                "reason": "Tarefa em DOING; concluir implementacao e declarar pronta para teste.",
                "command": _command_hint("event --task %s --event submit_test" % tid),
                "order": order,
            }
    for tid in order:
        task = by_id[tid]
        if task["state"] == "TEST-ERROR":
            return {
                "action": "RETRY",
                "task_id": tid,
                "reason": "Tarefa com teste falsiavel falhou; corrigir e reenviar para teste.",
                "command": _command_hint("event --task %s --event retry --reason '<correcao>'" % tid),
                "order": order,
            }

    blocked_do_test: List[Dict[str, str]] = []
    for tid in order:
        task = by_id[tid]
        if task["state"] != "DO-TEST":
            continue
        req = task.get("verification", {}).get("requires_task")
        if req and by_id.get(req, {}).get("state") not in ("TEST-DONE", "DONE"):
            blocked_do_test.append({"task_id": tid, "requires_task": req})
            continue
        mode = task["verification"]["mode"]
        action = "RUN_TEST_AUTO" if mode == "command" else "RUN_TEST_MANUAL"
        command = _command_hint("run-test --task %s" % tid)
        if mode == "manual":
            command += " --evidence governance/evidence/<preenchida>.json"
        result = {
            "action": action,
            "task_id": tid,
            "reason": "Executar teste falsiavel (%s) e deixar o evento alterar o status." % mode,
            "command": command,
            "order": order,
        }
        if blocked_do_test:
            result["blocked_do_test"] = blocked_do_test
        return result

    ready: List[str] = []
    for tid in order:
        task = by_id[tid]
        if task["state"] == "TO DO" and deps_satisfied(task, by_id):
            ready.append(tid)
    if ready:
        tid = ready[0]
        return {
            "action": "START",
            "task_id": tid,
            "reason": "Primeira tarefa TO DO pronta na ordem topologica (impacto/prioridade).",
            "command": _command_hint("event --task %s --event start" % tid),
            "ready_queue": ready,
            "order": order,
        }

    test_done = [tid for tid in order if by_id[tid]["state"] == "TEST-DONE"]
    if test_done:
        tid = test_done[0]
        return {
            "action": "ACCEPT",
            "task_id": tid,
            "reason": "Teste falsiavel aprovado; aceitar/registrar DONE reprovando o teste de aceitacao.",
            "command": _command_hint("event --task %s --event accept" % tid),
            "order": order,
        }

    if blocked_do_test:
        return {
            "action": "WAIT_BLOCKED",
            "task_id": blocked_do_test[0]["task_id"],
            "reason": "Tarefas DO-TEST aguardam requires_task; nenhuma acao gate-driven disponivel.",
            "blocked_do_test": blocked_do_test,
            "order": order,
        }

    if all(by_id[tid]["state"] == "DONE" for tid in order):
        return {
            "action": "COMPLETE",
            "task_id": None,
            "reason": "Todas as tarefas estao DONE.",
            "command": None,
            "order": order,
        }

    unmet = []
    for tid in order:
        task = by_id[tid]
        if task["state"] == "TO DO":
            missing = []
            for dep in _deps_of(task):
                did = dep.get("id")
                if did in by_id and not (
                    STATE_RANK.get(by_id[did]["state"], -1)
                    >= STATE_RANK.get(dep.get("min_state", "TEST-DONE"), 99)
                ):
                    missing.append("%s(%s)" % (did, by_id[did]["state"]))
            unmet.append({"task_id": tid, "missing": missing})
    return {
        "action": "BLOCKED",
        "task_id": unmet[0]["task_id"] if unmet else None,
        "reason": "Sem tarefa pronta; dependencias nao satisfeitas.",
        "blocked_tasks": unmet,
        "command": None,
        "order": order,
    }


def append_event(repo: Repo, event: Dict[str, Any]) -> None:
    repo.events_path.parent.mkdir(parents=True, exist_ok=True)
    seq = 0
    if repo.events_path.exists():
        with repo.events_path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    value = int(json.loads(line).get("seq", 0))
                except (json.JSONDecodeError, TypeError, ValueError):
                    value = 0
                seq = max(seq, value)
    payload = {"schema_version": 1, "seq": seq + 1, "at": utcnow()}
    payload.update(event)
    with repo.events_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")


def _count_states(board: Dict[str, Any]) -> Dict[str, int]:
    counts = {state: 0 for state in STATES}
    for task in board.get("tasks", []):
        state = task.get("state")
        if state in counts:
            counts[state] += 1
    return counts


def _state_counts_line(counts: Dict[str, int]) -> str:
    return ", ".join("%s=%d" % (STATE_TAGS[s], counts[s]) for s in STATES)


def _md_escape(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _dep_label(dep: Dict[str, Any]) -> str:
    min_state = dep.get("min_state", "TEST-DONE")
    if min_state == "TEST-DONE":
        return str(dep.get("id"))
    return "%s(%s)" % (dep.get("id"), min_state)


def render_board_content(repo: Repo, board: Dict[str, Any]) -> str:
    order = compute_order(board)
    by_id = {t["id"]: t for t in board["tasks"]}
    snap = compare_snapshot(repo, load_config(repo))
    gate = compute_gate(board, snap)
    counts = _count_states(board)
    lines: List[str] = []
    lines.append("# Kanban — AllTrans-Next")
    lines.append("")
    lines.append("> Arquivo gerado por `python3 governance/kanban_ctl.py render`. Não edite manualmente; use eventos e `revalidate`.")
    lines.append("")
    lines.append("- **Governança:** [KANBAN_GOVERNANCE.md](KANBAN_GOVERNANCE.md)")
    lines.append("- **Instruções para agentes:** [AGENTS.md](AGENTS.md)")
    lines.append("- **Validação:** híbrida (Pydantic quando disponível + camada determinística sempre ativa)")
    lines.append("- **Snapshot SHA-256:** `%s` (tree `%s`)" % ("dirty" if snap["dirty"] else "clean", (snap.get("live_tree_sha256") or "")[:16]))
    lines.append("- **Gate atual:** `%s`%s — %s" % (gate.get("action"), (" `%s`" % gate["task_id"]) if gate.get("task_id") else "", gate.get("reason", "")))
    if gate.get("command"):
        lines.append("- **Próximo comando:** `%s`" % gate["command"])
    lines.append("")
    lines.append("## Agrupamento por estado (Kanban)")
    lines.append("")
    lines.append("| Estado | Qtd | Tarefas |")
    lines.append("|---|---:|---|")
    for state in STATES:
        ids = [tid for tid in order if by_id[tid]["state"] == state]
        lines.append("| `%s` | %d | %s |" % (STATE_TAGS[state], len(ids), ", ".join(ids) if ids else "—"))
    lines.append("")
    lines.append("Resumo: " + _state_counts_line(counts))
    lines.append("")
    lines.append("## Ordem topológica sequencial (dependências + impacto)")
    lines.append("")
    lines.append("| Ordem | ID | Funcionalidade | Estado | Impacto | Depende de | Teste falsiável |")
    lines.append("|---:|---|---|---|---|---|---|")
    for idx, tid in enumerate(order, start=1):
        task = by_id[tid]
        deps = ", ".join(_dep_label(d) for d in _deps_of(task)) or "—"
        ver = task["verification"]
        test_desc = "`%s`" % ver["mode"]
        if ver.get("requires_task"):
            test_desc += " (requer `%s`)" % ver["requires_task"]
        lines.append(
            "| %d | %s | %s | `%s` | %s | %s | %s |"
            % (
                idx,
                tid,
                _md_escape(task["title"]),
                STATE_TAGS[task["state"]],
                task["impact"],
                deps,
                test_desc,
            )
        )
    lines.append("")
    return "\n".join(lines)


def render_board_file(repo: Repo, board: Dict[str, Any]) -> str:
    content = render_board_content(repo, board)
    write_text_atomic(repo.board_md_path, content)
    return content


def save_board_and_sync(repo: Repo, board: Dict[str, Any]) -> str:
    write_json_atomic(repo.board_path, board)
    board_sha = sha256_file(repo.board_path)
    snap = load_snapshot(repo)
    if snap is None:
        raise KanbanError("Missing snapshot while saving board; run revalidate")
    snap["board_sha256"] = board_sha
    snap["updated_at"] = utcnow()
    write_json_atomic(repo.snapshot_path, snap)
    render_board_file(repo, board)
    return board_sha


def _find_task(board: Dict[str, Any], tid: str) -> Dict[str, Any]:
    for task in board.get("tasks", []):
        if task.get("id") == tid:
            return task
    raise KanbanError("Unknown task id: %s" % tid)


_SECRET_LABEL_RE = re.compile(
    r"(?i)(ocp-apim-subscription-key|subscription[-_ ]?key|api[-_ ]?key|azure_translator_key|"
    r"access[-_ ]?key|authorization|bearer|token|secret|password|passwd|credential)"
    r"[\"']?\s*[:=]\s*(?:bearer\s+)?[\"']?[^\s\"',}]+"
)
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{6,}")
_LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{24,}\b")
_LONG_TOKEN_RE = re.compile(
    r"\b(?=[A-Za-z0-9_+/=-]{32,}\b)(?=[A-Za-z0-9_+/=-]*[A-Za-z])(?=[A-Za-z0-9_+/=-]*\d)[A-Za-z0-9_+/=-]+\b"
)
_COMMON_TOKEN_RE = re.compile(
    r"\b(?:"
    r"gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|"
    r"glpat-[A-Za-z0-9_-]{16,}|"
    r"sk-[A-Za-z0-9_-]{16,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"AIza[0-9A-Za-z_-]{20,}|"
    r"AKIA[0-9A-Z]{16}|"
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r")\b"
)


def find_secret_leaks(text: Any) -> List[str]:
    if not isinstance(text, str) or not text:
        return []
    hits: List[str] = []
    for name, pattern in (
        ("labeled-secret", _SECRET_LABEL_RE),
        ("bearer-token", _BEARER_RE),
        ("common-token", _COMMON_TOKEN_RE),
        ("long-hex", _LONG_HEX_RE),
        ("long-token", _LONG_TOKEN_RE),
    ):
        if pattern.search(text):
            hits.append(name)
    return hits


def sanitize_text(text: str) -> str:
    text = _SECRET_LABEL_RE.sub(r"\1=<redacted>", text)
    text = _BEARER_RE.sub("Bearer <redacted>", text)
    text = _COMMON_TOKEN_RE.sub("<token-redacted>", text)
    text = _LONG_HEX_RE.sub("<hex-redacted>", text)
    text = _LONG_TOKEN_RE.sub("<token-redacted>", text)
    return text[:600]


def run_command(repo: Repo, command: str, timeout_seconds: int) -> Dict[str, Any]:
    shell = "/bin/sh" if Path("/bin/sh").exists() else None
    try:
        proc = subprocess.run(
            command,
            shell=True,
            executable=shell,
            cwd=str(repo.root),
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout_seconds,
        )
        combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        return {
            "exit_code": proc.returncode,
            "output_sha256": sha256_text(combined),
            "output_preview": sanitize_text(combined),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        combined = "%s\n%s" % (exc.stdout or "", exc.stderr or "")
        return {
            "exit_code": 124,
            "output_sha256": sha256_text(str(combined)),
            "output_preview": sanitize_text(str(combined)),
            "timed_out": True,
        }


def parse_iso_utc(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_evidence(repo: Repo, task: Dict[str, Any], data: Any) -> List[str]:
    errors: List[str] = []
    if not isinstance(data, dict):
        return ["evidence root must be a JSON object"]
    ver = task.get("verification", {})
    if data.get("task_id") != task.get("id"):
        errors.append("evidence.task_id must equal %s" % task.get("id"))
    if data.get("test_id") != ver.get("test_id"):
        errors.append("evidence.test_id must equal %s" % ver.get("test_id"))
    result = data.get("result")
    if result not in ("pass", "fail"):
        errors.append("evidence.result must be pass or fail")
    if parse_iso_utc(data.get("tested_at")) is None:
        errors.append("evidence.tested_at must be ISO-8601")
    tester = data.get("tester")
    if not isinstance(tester, str) or not tester.strip():
        errors.append("evidence.tester must be non-empty string")
    elif find_secret_leaks(tester):
        errors.append("evidence.tester contains secret-like pattern")
    notes = data.get("notes")
    if notes is not None:
        if not isinstance(notes, str):
            errors.append("evidence.notes must be a string")
        elif find_secret_leaks(notes):
            errors.append("evidence.notes contains secret-like pattern")
    checks = data.get("checks")
    criteria = ver.get("criteria", [])
    expected_criteria = set(criteria) if isinstance(criteria, list) else set()
    if not isinstance(checks, list) or not checks:
        errors.append("evidence.checks must be a non-empty list")
        checks = []
    seen = set()
    passed_values: List[bool] = []
    for idx, check in enumerate(checks):
        prefix = "evidence.checks[%d]" % idx
        if not isinstance(check, dict):
            errors.append("%s must be object" % prefix)
            continue
        criterion = check.get("criterion")
        if not isinstance(criterion, str) or criterion not in expected_criteria:
            errors.append("%s.criterion not present in task criteria" % prefix)
            continue
        if find_secret_leaks(criterion):
            errors.append("%s.criterion contains secret-like pattern" % prefix)
        if criterion in seen:
            errors.append("%s duplicated criterion" % prefix)
        seen.add(criterion)
        expected = check.get("expected")
        observed = check.get("observed")
        if not isinstance(expected, str) or not expected.strip():
            errors.append("%s.expected must be non-empty string" % prefix)
        elif find_secret_leaks(expected):
            errors.append("%s.expected contains secret-like pattern" % prefix)
        if not isinstance(observed, str) or not observed.strip():
            errors.append("%s.observed must be non-empty string" % prefix)
        elif find_secret_leaks(observed):
            errors.append("%s.observed contains secret-like pattern" % prefix)
        if not isinstance(check.get("passed"), bool):
            errors.append("%s.passed must be boolean" % prefix)
        else:
            passed_values.append(check["passed"])
    missing = sorted(expected_criteria - seen)
    if missing:
        errors.append("evidence missing criteria: %s" % "; ".join(missing))
    if result == "pass" and passed_values and not all(passed_values):
        errors.append("evidence.result=pass requires all checks passed=true")
    if result == "fail" and passed_values and all(passed_values):
        errors.append("evidence.result=fail requires at least one check passed=false")
    artifacts = data.get("artifacts", [])
    if not isinstance(artifacts, list):
        errors.append("evidence.artifacts must be a list")
        artifacts = []
    root = repo.root.resolve()
    for idx, art in enumerate(artifacts):
        prefix = "evidence.artifacts[%d]" % idx
        if not isinstance(art, dict):
            errors.append("%s must be object" % prefix)
            continue
        rel = art.get("path")
        digest = art.get("sha256")
        if not isinstance(rel, str) or not rel.strip():
            errors.append("%s.path must be non-empty string" % prefix)
            continue
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            errors.append("%s.sha256 must be 64 hex chars" % prefix)
            continue
        candidate = (root / rel).resolve()
        if candidate != root and root not in candidate.parents:
            errors.append("%s.path escapes repo root" % prefix)
            continue
        if not candidate.is_file():
            errors.append("%s artifact file not found: %s" % (prefix, rel))
            continue
        actual = sha256_file(candidate)
        if actual.lower() != digest.lower():
            errors.append("%s sha256 mismatch for %s" % (prefix, rel))
    return errors


def verify_for_accept(repo: Repo, task: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    ver = task["verification"]
    if ver["mode"] == "command":
        res = run_command(repo, ver["command"], int(ver.get("timeout_seconds", 30)))
        ok = res["exit_code"] == int(ver.get("expected_exit", 0))
        return ok, {
            "mode": "command",
            "command": ver["command"],
            "exit_code": res["exit_code"],
            "expected_exit": int(ver.get("expected_exit", 0)),
            "timed_out": res["timed_out"],
            "output_sha256": res["output_sha256"],
            "output_preview": res["output_preview"],
        }
    last_test = task.get("last_test")
    if not isinstance(last_test, dict) or last_test.get("result") != "pass":
        return False, {"mode": "manual", "error": "no passing manual test recorded"}
    rel = last_test.get("evidence_file")
    recorded_sha = last_test.get("evidence_sha256")
    if not isinstance(rel, str) or not isinstance(recorded_sha, str):
        return False, {"mode": "manual", "error": "missing evidence reference in last_test"}
    candidate = (repo.root / rel).resolve()
    root = repo.root.resolve()
    if candidate != root and root not in candidate.parents:
        return False, {"mode": "manual", "error": "evidence path escapes repo root"}
    if not candidate.is_file():
        return False, {"mode": "manual", "error": "evidence file missing: %s" % rel}
    actual = sha256_file(candidate)
    if actual != recorded_sha:
        return False, {"mode": "manual", "error": "evidence sha256 changed since test"}
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, {"mode": "manual", "error": "cannot read evidence: %s" % exc}
    errors = validate_evidence(repo, task, data)
    if errors:
        return False, {"mode": "manual", "errors": errors}
    if data.get("result") != "pass":
        return False, {"mode": "manual", "error": "evidence result is not pass"}
    return True, {
        "mode": "manual",
        "evidence_file": rel,
        "evidence_sha256": actual,
        "test_id": ver.get("test_id"),
        "checks": len(data.get("checks", [])),
    }


def _cmd_check_impl(repo: Repo, args: argparse.Namespace) -> int:
    cfg = load_config(repo)
    try:
        board = read_json(repo.board_path)
    except KanbanError as exc:
        print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=False))
        return 3
    errors = validate_board_data(board)
    require_pydantic = bool(getattr(args, "require_pydantic", False) or getattr(args, "ci", False))
    if require_pydantic and not PYDANTIC_AVAILABLE:
        errors.append("pydantic required but unavailable: %s" % PYDANTIC_IMPORT_ERROR)
    snap = compare_snapshot(repo, cfg)
    output: Dict[str, Any] = {
        "ok": not errors,
        "clean": not errors and not snap["dirty"],
        "mode": "hybrid(pydantic+deterministic)" if PYDANTIC_AVAILABLE else "deterministic-fallback(pydantic unavailable)",
        "pydantic": {
            "available": PYDANTIC_AVAILABLE,
            "version": PYDANTIC_VERSION,
            "import_error": PYDANTIC_IMPORT_ERROR,
        },
        "validation_errors": errors,
        "snapshot": snap,
    }
    if isinstance(board, dict) and isinstance(board.get("tasks"), list):
        counts = _count_states(board)
        output["task_count"] = len(board["tasks"])
        output["states"] = counts
        if not errors:
            output["order"] = compute_order(board)
            output["gate"] = compute_gate(board, snap)
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if errors:
        return 3
    if snap["dirty"]:
        return 2
    return 0


def cmd_check(repo: Repo, args: argparse.Namespace) -> int:
    with repo_lock(repo, exclusive=False):
        return _cmd_check_impl(repo, args)


def _cmd_gate_impl(repo: Repo, args: argparse.Namespace) -> int:
    cfg = load_config(repo)
    board, errors = load_board(repo)
    if errors:
        print(json.dumps({
            "action": "FIX_BOARD",
            "task_id": None,
            "reason": "Board invalid; corrigir erros determinísticos/Pydantic.",
            "errors": errors,
            "mode": "hybrid(pydantic+deterministic)" if PYDANTIC_AVAILABLE else "deterministic-fallback(pydantic unavailable)",
        }, ensure_ascii=False, indent=2))
        return 3
    snap = compare_snapshot(repo, cfg)
    gate = compute_gate(board, snap)
    gate["mode"] = "hybrid(pydantic+deterministic)" if PYDANTIC_AVAILABLE else "deterministic-fallback(pydantic unavailable)"
    gate["pydantic_available"] = PYDANTIC_AVAILABLE
    print(json.dumps(gate, ensure_ascii=False, indent=2))
    return 0


def cmd_gate(repo: Repo, args: argparse.Namespace) -> int:
    with repo_lock(repo, exclusive=False):
        return _cmd_gate_impl(repo, args)


def _cmd_order_impl(repo: Repo, args: argparse.Namespace) -> int:
    board, errors = load_board(repo)
    if errors:
        raise KanbanError("Board invalid: " + "; ".join(errors))
    order = compute_order(board)
    by_id = {t["id"]: t for t in board["tasks"]}
    if args.format == "json":
        rows = []
        for idx, tid in enumerate(order, start=1):
            task = by_id[tid]
            rows.append({
                "order": idx,
                "id": tid,
                "title": task["title"],
                "state": task["state"],
                "impact": task["impact"],
                "dependencies": [d.get("id") for d in _deps_of(task)],
            })
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print("| Ordem | ID | Funcionalidade | Estado | Impacto | Depende de |")
        print("|---:|---|---|---|---|---|")
        for idx, tid in enumerate(order, start=1):
            task = by_id[tid]
            deps = ", ".join(_dep_label(d) for d in _deps_of(task)) or "—"
            print("| %d | %s | %s | `%s` | %s | %s |" % (
                idx, tid, _md_escape(task["title"]), STATE_TAGS[task["state"]], task["impact"], deps
            ))
    return 0


def cmd_order(repo: Repo, args: argparse.Namespace) -> int:
    with repo_lock(repo, exclusive=False):
        return _cmd_order_impl(repo, args)


def cmd_render(repo: Repo, args: argparse.Namespace) -> int:
    with repo_lock(repo, exclusive=not args.check):
        board, errors = load_board(repo)
        if errors:
            raise KanbanError("Board invalid: " + "; ".join(errors))
        content = render_board_content(repo, board)
        if args.check:
            existing = repo.board_md_path.read_text(encoding="utf-8") if repo.board_md_path.is_file() else ""
            matches = existing == content
            print(json.dumps({
                "ok": matches,
                "board_md": "governance/BOARD.md",
                "matches": matches,
                "hint": None if matches else "Run: python3 governance/kanban_ctl.py render",
            }, ensure_ascii=False, indent=2))
            return 0 if matches else 3
        write_text_atomic(repo.board_md_path, content)
        print(json.dumps({
            "ok": True,
            "board_md": "governance/BOARD.md",
            "bytes": len(content.encode("utf-8")),
            "gate": compute_gate(board, compare_snapshot(repo, load_config(repo))),
        }, ensure_ascii=False, indent=2))
        return 0


def cmd_revalidate(repo: Repo, args: argparse.Namespace) -> int:
    reason = (args.reason or "").strip()
    if not reason:
        raise KanbanError("--reason is required for revalidate")
    with repo_lock(repo):
        cfg = load_config(repo)
        raw = read_json(repo.board_path)
        errors = validate_board_data(raw)
        if errors:
            raise KanbanError("Board invalid: " + "; ".join(errors))
        old_snap = compare_snapshot(repo, cfg)
        old_order = None
        try:
            old_order = compute_order(raw)
        except KanbanError:
            old_order = None
        live = compute_live(repo, cfg)
        order = compute_order(raw)
        now = utcnow()
        raw["updated_at"] = now
        raw.setdefault("revalidation", {})
        raw["revalidation"].update({
            "last_validated_at": now,
            "last_reason": reason,
            "snapshot_tree_sha256": live["tree_sha256"],
            "file_count": len(live["files"]),
            "topological_order": order,
            "validation_mode": "hybrid(pydantic+deterministic, deterministic fallback)",
        })
        write_json_atomic(repo.board_path, raw)
        board_sha = sha256_file(repo.board_path)
        snap = {
            "schema_version": 1,
            "algorithm": "sha256",
            "created_at": (load_snapshot(repo) or {}).get("created_at") or now,
            "updated_at": now,
            "files": live["files"],
            "tree_sha256": live["tree_sha256"],
            "board_sha256": board_sha,
        }
        write_json_atomic(repo.snapshot_path, snap)
        render_board_file(repo, raw)
        changes = {
            "added": old_snap["added"],
            "removed": old_snap["removed"],
            "modified": old_snap["modified"],
            "board_modified": old_snap["board_modified"],
            "snapshot_missing": old_snap["snapshot_missing"],
        }
        event = {
            "type": "revalidate",
            "reason": reason,
            "changes": changes,
            "order_before": old_order,
            "order_after": order,
            "snapshot_tree_sha256": live["tree_sha256"],
            "board_sha256": board_sha,
            "mode": "hybrid(pydantic+deterministic)" if PYDANTIC_AVAILABLE else "deterministic-fallback(pydantic unavailable)",
        }
        append_event(repo, event)
        gate = compute_gate(raw, compare_snapshot(repo, cfg))
        print(json.dumps({
            "ok": True,
            "action": "REVALIDATED",
            "reason": reason,
            "changes": changes,
            "order_changed": old_order != order,
            "order": order,
            "files_hashed": len(live["files"]),
            "snapshot_tree_sha256": live["tree_sha256"],
            "board_sha256": board_sha,
            "gate": gate,
        }, ensure_ascii=False, indent=2))
        return 0


def cmd_event(repo: Repo, args: argparse.Namespace) -> int:
    tid = args.task
    event_name = args.event
    reason = (args.reason or "").strip()
    with repo_lock(repo):
        cfg = load_config(repo)
        board, errors = load_board(repo)
        if errors:
            raise KanbanError("Board invalid: " + "; ".join(errors))
        snap = compare_snapshot(repo, cfg)
        if snap["dirty"]:
            raise KanbanError(
                "REVALIDATE_REQUIRED: SHA-256 snapshot dirty; run revalidate before status transition",
                exit_code=2,
            )
        task = _find_task(board, tid)
        old_state = task["state"]
        gate = compute_gate(board, snap)
        details: Dict[str, Any] = {}

        if event_name == "start":
            if old_state != "TO DO":
                raise KanbanError("start requires TO DO, got %s" % old_state)
            if gate.get("action") != "START" or gate.get("task_id") != tid:
                raise KanbanError(
                    "GATE_DRIVEN: next gate action is %s %s, not start %s"
                    % (gate.get("action"), gate.get("task_id"), tid),
                    exit_code=3,
                )
            by_id = {t["id"]: t for t in board["tasks"]}
            if not deps_satisfied(task, by_id):
                raise KanbanError("Dependencies not satisfied for %s" % tid)
            if any(t["state"] == "DOING" for t in board["tasks"]):
                raise KanbanError("WIP limit: there is already a task in DOING")
            new_state = "DOING"
        elif event_name == "submit_test":
            if old_state != "DOING":
                raise KanbanError("submit_test requires DOING, got %s" % old_state)
            if gate.get("action") != "SUBMIT_TEST" or gate.get("task_id") != tid:
                raise KanbanError(
                    "GATE_DRIVEN: next gate action is %s %s, not submit_test %s"
                    % (gate.get("action"), gate.get("task_id"), tid)
                )
            new_state = "DO-TEST"
        elif event_name == "retry":
            if old_state != "TEST-ERROR":
                raise KanbanError("retry requires TEST-ERROR, got %s" % old_state)
            if gate.get("action") != "RETRY" or gate.get("task_id") != tid:
                raise KanbanError(
                    "GATE_DRIVEN: next gate action is %s %s, not retry %s"
                    % (gate.get("action"), gate.get("task_id"), tid)
                )
            new_state = "DOING"
        elif event_name == "ci_fail":
            # Falsifiable GitHub Actions failure: DO-TEST/TEST-DONE/DONE -> TEST-ERROR.
            # The pipeline controller supplies the run id/url/conclusion; never secrets.
            if old_state not in ("DO-TEST", "TEST-DONE", "DONE"):
                raise KanbanError("ci_fail requires DO-TEST, TEST-DONE or DONE, got %s" % old_state)
            if not reason:
                raise KanbanError("ci_fail requires --reason")
            ci_run_id = str(getattr(args, "ci_run_id", "") or "").strip()
            ci_url = str(getattr(args, "ci_url", "") or "").strip()
            if not ci_run_id and not ci_url:
                raise KanbanError("ci_fail requires falsifiable CI evidence (--ci-run-id or --ci-url)")
            doing = [t["id"] for t in board["tasks"] if t.get("state") == "DOING"]
            if doing:
                raise KanbanError(
                    "WIP limit: ci_fail %s blocked while DOING has %s" % (tid, ", ".join(sorted(doing)))
                )
            advanced = []
            for other in board["tasks"]:
                if other.get("id") == tid:
                    continue
                if any(d.get("id") == tid for d in _deps_of(other)) and other.get("state") != "TO DO":
                    advanced.append("%s(%s)" % (other.get("id"), other.get("state")))
            if advanced:
                raise KanbanError(
                    "ci_fail %s blocked: dependents already advanced: %s; revert dependents first"
                    % (tid, ", ".join(sorted(advanced)))
                )
            new_state = "TEST-ERROR"
            def _clean_id(value: str, limit: int) -> Optional[str]:
                cleaned = "".join(ch for ch in value if ch.isprintable() and not ch.isspace())
                return cleaned[:limit] or None
            ci_info = {
                "run_id": _clean_id(ci_run_id, 96),
                "url": _clean_id(ci_url, 500),
                "workflow": " ".join(str(getattr(args, "ci_workflow", "") or "").split())[:200] or None,
                "conclusion": _clean_id(str(getattr(args, "ci_conclusion", "") or "failure"), 40) or "failure",
                "head_sha": _clean_id(str(getattr(args, "ci_head_sha", "") or ""), 64),
            }
            clean_reason = " ".join(reason.split())[:500]
            details = {"reason": clean_reason, "ci": ci_info}
            task["last_test"] = {
                "result": "fail",
                "mode": "github_actions",
                "tested_at": utcnow(),
                "workflow": ci_info["workflow"],
                "run_id": ci_info["run_id"],
                "url": ci_info["url"],
                "conclusion": ci_info["conclusion"],
                "head_sha": ci_info["head_sha"],
                "reason": clean_reason,
            }
        elif event_name == "accept":
            if old_state != "TEST-DONE":
                raise KanbanError("accept requires TEST-DONE, got %s" % old_state)
            ok, details = verify_for_accept(repo, task)
            if not ok:
                raise KanbanError(
                    "Falsifiable verification failed for accept %s: %s"
                    % (tid, json.dumps(details, ensure_ascii=False))
                )
            new_state = "DONE"
        elif event_name == "reopen":
            if old_state not in ("TEST-DONE", "DONE"):
                raise KanbanError("reopen requires TEST-DONE or DONE, got %s" % old_state)
            if not reason:
                raise KanbanError("reopen requires --reason")
            doing = [t["id"] for t in board["tasks"] if t.get("state") == "DOING"]
            if doing:
                raise KanbanError(
                    "WIP limit: reopen %s blocked while DOING has %s" % (tid, ", ".join(sorted(doing)))
                )
            advanced = []
            for other in board["tasks"]:
                if other.get("id") == tid:
                    continue
                if any(d.get("id") == tid for d in _deps_of(other)) and other.get("state") != "TO DO":
                    advanced.append("%s(%s)" % (other.get("id"), other.get("state")))
            if advanced:
                raise KanbanError(
                    "reopen %s blocked: dependents already advanced: %s; revert dependents first"
                    % (tid, ", ".join(sorted(advanced)))
                )
            new_state = "DOING"
            details = {"reason": reason}
        else:
            raise KanbanError("Unsupported event: %s" % event_name)

        task["state"] = new_state
        mutated_errors = validate_board_data(board)
        if mutated_errors:
            raise KanbanError("Transition rejected; resulting board would be invalid: " + "; ".join(mutated_errors))
        board["updated_at"] = utcnow()
        board_sha = save_board_and_sync(repo, board)
        append_event(repo, {
            "type": "status_event",
            "event": event_name,
            "task_id": tid,
            "from_state": old_state,
            "to_state": new_state,
            "reason": reason or None,
            "details": details,
            "board_sha256": board_sha,
        })
        next_gate = compute_gate(board, compare_snapshot(repo, cfg))
        print(json.dumps({
            "ok": True,
            "action": event_name.upper(),
            "task_id": tid,
            "from_state": old_state,
            "to_state": new_state,
            "details": details,
            "board_sha256": board_sha,
            "next_gate": next_gate,
        }, ensure_ascii=False, indent=2))
        return 0


def cmd_run_test(repo: Repo, args: argparse.Namespace) -> int:
    tid = args.task
    with repo_lock(repo):
        cfg = load_config(repo)
        board, errors = load_board(repo)
        if errors:
            raise KanbanError("Board invalid: " + "; ".join(errors))
        snap = compare_snapshot(repo, cfg)
        if snap["dirty"]:
            raise KanbanError(
                "REVALIDATE_REQUIRED: SHA-256 snapshot dirty; run revalidate before running tests",
                exit_code=2,
            )
        task = _find_task(board, tid)
        if task["state"] != "DO-TEST":
            raise KanbanError("run-test requires state DO-TEST, got %s" % task["state"], exit_code=3)
        ver = task["verification"]
        req = ver.get("requires_task")
        by_id = {t["id"]: t for t in board["tasks"]}
        if req and by_id.get(req, {}).get("state") not in ("TEST-DONE", "DONE"):
            raise KanbanError(
                "requires_task %s is %s; cannot run test for %s yet"
                % (req, by_id.get(req, {}).get("state"), tid)
            )
        gate = compute_gate(board, snap)
        # A DO-TEST task may be run only if it is the first unblocked test in gate order.
        expected_action = "RUN_TEST_AUTO" if ver["mode"] == "command" else "RUN_TEST_MANUAL"
        if gate.get("action") != expected_action or gate.get("task_id") != tid:
            raise KanbanError(
                "GATE_DRIVEN: next gate action is %s %s, not run-test %s"
                % (gate.get("action"), gate.get("task_id"), tid)
            )
        now = utcnow()
        old_state = task["state"]
        if ver["mode"] == "command":
            res = run_command(repo, ver["command"], int(ver.get("timeout_seconds", 30)))
            passed = res["exit_code"] == int(ver.get("expected_exit", 0))
            last_test = {
                "result": "pass" if passed else "fail",
                "mode": "command",
                "tested_at": now,
                "command": ver["command"],
                "exit_code": res["exit_code"],
                "expected_exit": int(ver.get("expected_exit", 0)),
                "timed_out": res["timed_out"],
                "output_sha256": res["output_sha256"],
                "output_preview": res["output_preview"],
            }
            test_details = {
                "mode": "command",
                "command": ver["command"],
                "exit_code": res["exit_code"],
                "expected_exit": int(ver.get("expected_exit", 0)),
                "output_sha256": res["output_sha256"],
                "output_preview": res["output_preview"],
            }
        else:
            if not args.evidence:
                raise KanbanError("manual test requires --evidence <arquivo.json>")
            candidate = Path(args.evidence)
            if not candidate.is_absolute():
                candidate = repo.root / candidate
            if not candidate.is_file():
                raise KanbanError("Evidence file not found: %s" % args.evidence)
            try:
                evidence_data = json.loads(candidate.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise KanbanError("Invalid evidence JSON: %s" % exc)
            ev_errors = validate_evidence(repo, task, evidence_data)
            if ev_errors:
                raise KanbanError("Invalid evidence: " + "; ".join(ev_errors))
            repo.evidence_dir.mkdir(parents=True, exist_ok=True)
            digest = sha256_file(candidate)
            stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            target = repo.evidence_dir / ("%s-%s-%s.json" % (tid, stamp, digest[:8]))
            if candidate.resolve() != target.resolve():
                shutil.copy2(candidate, target)
            rel_evidence = target.resolve().relative_to(repo.root.resolve()).as_posix()
            passed = evidence_data.get("result") == "pass"
            last_test = {
                "result": "pass" if passed else "fail",
                "mode": "manual",
                "tested_at": parse_iso_utc(evidence_data.get("tested_at")),
                "test_id": evidence_data.get("test_id"),
                "evidence_file": rel_evidence,
                "evidence_sha256": digest,
                "checks": len(evidence_data.get("checks", [])),
            }
            test_details = {
                "mode": "manual",
                "evidence_file": rel_evidence,
                "evidence_sha256": digest,
                "test_id": evidence_data.get("test_id"),
                "checks": len(evidence_data.get("checks", [])),
            }
        task["last_test"] = last_test
        new_state = "TEST-DONE" if passed else "TEST-ERROR"
        task["state"] = new_state
        mutated_errors = validate_board_data(board)
        if mutated_errors:
            raise KanbanError("Test transition rejected; resulting board would be invalid: " + "; ".join(mutated_errors))
        board["updated_at"] = now
        board_sha = save_board_and_sync(repo, board)
        append_event(repo, {
            "type": "test_run",
            "event": "test_passed" if passed else "test_failed",
            "task_id": tid,
            "from_state": old_state,
            "to_state": new_state,
            "details": test_details,
            "board_sha256": board_sha,
        })
        next_gate = compute_gate(board, compare_snapshot(repo, cfg))
        print(json.dumps({
            "ok": True,
            "action": "TEST_PASSED" if passed else "TEST_FAILED",
            "passed": passed,
            "task_id": tid,
            "from_state": old_state,
            "to_state": new_state,
            "test": test_details,
            "board_sha256": board_sha,
            "next_gate": next_gate,
        }, ensure_ascii=False, indent=2))
        return 0 if passed else 1


def _cmd_template_impl(repo: Repo, args: argparse.Namespace) -> int:
    board, errors = load_board(repo)
    if errors:
        raise KanbanError("Board invalid: " + "; ".join(errors))
    task = _find_task(board, args.task)
    ver = task["verification"]
    if ver["mode"] != "manual":
        raise KanbanError("Task %s uses command verification; no manual evidence template needed" % args.task)
    template = {
        "task_id": task["id"],
        "test_id": ver["test_id"],
        "result": "pass",
        "tested_at": utcnow(),
        "tester": "<agente-ou-humano>",
        "checks": [
            {"criterion": c, "expected": "<esperado>", "observed": "<observado sem segredos>", "passed": False}
            for c in ver["criteria"]
        ],
        "artifacts": [],
    }
    print(json.dumps(template, ensure_ascii=False, indent=2))
    return 0


def cmd_template(repo: Repo, args: argparse.Namespace) -> int:
    with repo_lock(repo, exclusive=False):
        return _cmd_template_impl(repo, args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Kanban governance controller (Pydantic + deterministic hybrid)")
    parser.add_argument(
        "--root",
        default=os.environ.get("KANBAN_ROOT", str(Path(__file__).resolve().parent.parent)),
        help="Repository root (default: parent of governance/)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Validate board, hybrid schema, snapshot SHA-256 and gate readiness")
    p_check.add_argument("--ci", action="store_true", help="CI mode: require Pydantic and clean snapshot")
    p_check.add_argument("--require-pydantic", action="store_true", help="Fail if pydantic is unavailable")

    sub.add_parser("gate", help="Return the single gate-driven next action as JSON")
    p_order = sub.add_parser("order", help="Print computed topological priority order")
    p_order.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p_render = sub.add_parser("render", help="Render governance/BOARD.md")
    p_render.add_argument("--check", action="store_true", help="Verify BOARD.md is up to date without writing")
    p_reval = sub.add_parser("revalidate", help="Re-evaluate order/impact/status and refresh SHA-256 snapshot")
    p_reval.add_argument("--reason", required=True)
    p_event = sub.add_parser("event", help="Apply an event-driven status transition (non-test transitions)")
    p_event.add_argument("--task", required=True)
    p_event.add_argument("--event", required=True, choices=["start", "submit_test", "retry", "accept", "reopen", "ci_fail"])
    p_event.add_argument("--reason", default="")
    p_event.add_argument("--ci-run-id", default="")
    p_event.add_argument("--ci-url", default="")
    p_event.add_argument("--ci-workflow", default="")
    p_event.add_argument("--ci-conclusion", default="")
    p_event.add_argument("--ci-head-sha", default="")
    p_test = sub.add_parser("run-test", help="Execute falsifiable verification; state changes event-driven")
    p_test.add_argument("--task", required=True)
    p_test.add_argument("--evidence", default=None, help="Manual evidence JSON file")
    p_tpl = sub.add_parser("template", help="Print manual evidence template for a task")
    p_tpl.add_argument("--task", required=True)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    repo = Repo(Path(args.root))
    handlers = {
        "check": cmd_check,
        "gate": cmd_gate,
        "order": cmd_order,
        "render": cmd_render,
        "revalidate": cmd_revalidate,
        "event": cmd_event,
        "run-test": cmd_run_test,
        "template": cmd_template,
    }
    try:
        return handlers[args.command](repo, args)
    except KanbanError as exc:
        print(json.dumps({
            "ok": False,
            "errors": [str(exc)],
            "mode": "hybrid(pydantic+deterministic)" if PYDANTIC_AVAILABLE else "deterministic-fallback(pydantic unavailable)",
        }, ensure_ascii=False, indent=2))
        return exc.exit_code
    except Exception as exc:  # structured diagnostics instead of traceback
        print(json.dumps({
            "ok": False,
            "errors": ["%s: %s" % (type(exc).__name__, exc)],
            "mode": "hybrid(pydantic+deterministic)" if PYDANTIC_AVAILABLE else "deterministic-fallback(pydantic unavailable)",
        }, ensure_ascii=False, indent=2))
        return 3


if __name__ == "__main__":
    sys.exit(main())
