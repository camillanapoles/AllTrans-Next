#!/usr/bin/env python3
"""Deterministic device/screen access guard for AllTrans-Next governance.

Default policy: DENY.  No governed handler/agent may execute device/screen
commands (adb, input, uiautomator, screencap, pm, am, cmd, settings, content,
su) without an explicit, non-expired, task-scoped authorization file.

Authorization file default (outside the repository):
  ~/.config/alltrans-next-device/authorization.json
Override: env ALLTRANS_DEVICE_AUTH_FILE or --auth-file.

Exit codes:
  0 allowed / executed successfully
  4 DENIED (DEVICE_AUTHORIZATION_REQUIRED) - no device command was executed
  3 invalid usage / invalid authorization input
  other: real tool exit code (when allowed)
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
SHIM_DIR = HERE / "device_shims"
DEFAULT_AUTH = Path.home() / ".config" / "alltrans-next-device" / "authorization.json"
DEFAULT_LOG = Path.home() / ".config" / "alltrans-next-device" / "device_guard.log"
CONFIRM_PHRASE = "AUTORIZO_ACESSO_DISPOSITIVO"
TOOL_SCOPES = {
    "input": "screen",
    "uiautomator": "screen",
    "screencap": "screen",
    "adb": "device",
    "pm": "device",
    "am": "device",
    "cmd": "device",
    "settings": "device",
    "content": "device",
    "su": "root",
}


class GuardError(Exception):
    def __init__(self, message: str, exit_code: int = 3) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def parse_time(value: Any) -> Optional[_dt.datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = _dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_dt.timezone.utc)
    return parsed.astimezone(_dt.timezone.utc)


def auth_path(explicit: Optional[str] = None) -> Path:
    raw = explicit or os.environ.get("ALLTRANS_DEVICE_AUTH_FILE") or str(DEFAULT_AUTH)
    return Path(raw).expanduser()


def log_path() -> Path:
    return Path(os.environ.get("ALLTRANS_DEVICE_LOG") or str(DEFAULT_LOG)).expanduser()


def _log(tool: str, scope: str, task: str, allowed: bool, reason: str) -> None:
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        entry = {
            "at": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "tool": tool,
            "scope": scope,
            "task": task,
            "allowed": allowed,
            "reason": reason,
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass


def scope_allowed(required: str, scopes: List[str]) -> bool:
    normalized = {str(item).strip().lower() for item in scopes if str(item).strip()}
    if "all" in normalized:
        return True
    if required == "root":
        return "root" in normalized
    if required in normalized:
        return True
    if required in ("screen", "device", "install") and "device" in normalized:
        return True
    return False


def check_authorization(auth_file: Optional[str] = None, scope: str = "device") -> Tuple[bool, str, Dict[str, Any]]:
    path = auth_path(auth_file)
    current_task = os.environ.get("PIPELINE_TASK") or os.environ.get("ALLTRANS_TASK") or ""
    details: Dict[str, Any] = {
        "auth_file": str(path),
        "scope": scope,
        "task": current_task,
    }
    if not path.is_file():
        return False, "AUTH_FILE_MISSING", details
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False, "AUTH_FILE_INVALID_JSON", details
    if not isinstance(data, dict):
        return False, "AUTH_FILE_INVALID_ROOT", details
    if data.get("authorized") is not True:
        return False, "AUTH_NOT_TRUE", details
    granted_by = data.get("granted_by")
    reason = data.get("reason")
    if not isinstance(granted_by, str) or not granted_by.strip():
        return False, "AUTH_GRANTED_BY_MISSING", details
    if not isinstance(reason, str) or not reason.strip():
        return False, "AUTH_REASON_MISSING", details
    scopes = data.get("scopes")
    if not isinstance(scopes, list) or not scopes:
        return False, "AUTH_SCOPES_MISSING", details
    if not scope_allowed(scope, scopes):
        return False, "AUTH_SCOPE_NOT_GRANTED", details
    expires = parse_time(data.get("expires_at"))
    if expires is None:
        return False, "AUTH_EXPIRES_AT_INVALID", details
    now = utcnow()
    if now > expires:
        return False, "AUTH_EXPIRED", details
    issued = parse_time(data.get("granted_at")) if data.get("granted_at") else None
    if data.get("granted_at") and issued is None:
        return False, "AUTH_GRANTED_AT_INVALID", details
    auth_task = data.get("task_id", "*")
    if auth_task is None:
        auth_task = "*"
    if not isinstance(auth_task, str):
        return False, "AUTH_TASK_INVALID", details
    auth_task = auth_task.strip()
    if auth_task not in ("", "*") and current_task != auth_task:
        return False, "AUTH_TASK_MISMATCH", details
    details.update({
        "granted_by": granted_by,
        "task_id": auth_task,
        "expires_at": data.get("expires_at"),
    })
    return True, "AUTHORIZED", details


def _clean_path() -> str:
    entries = []
    shim_resolved = str(SHIM_DIR.resolve())
    for part in os.environ.get("PATH", "").split(os.pathsep):
        if not part:
            continue
        try:
            resolved = str(Path(part).resolve())
        except OSError:
            resolved = part
        if resolved == shim_resolved or Path(part).name == "device_shims":
            continue
        entries.append(part)
    return os.pathsep.join(entries)


def _deny(tool: str, scope: str, reason: str, details: Dict[str, Any]) -> int:
    current_task = os.environ.get("PIPELINE_TASK") or os.environ.get("ALLTRANS_TASK") or ""
    _log(tool, scope, current_task, False, reason)
    print(json.dumps({
        "ok": False,
        "blocked": True,
        "error": "DEVICE_AUTHORIZATION_REQUIRED",
        "tool": tool,
        "scope": scope,
        "reason": reason,
        "authorization_file": details.get("auth_file"),
        "task": current_task,
        "hint": "Acesso a dispositivo/tela exige autorizacao explicita do usuario em ALLTRANS_DEVICE_AUTH_FILE (~/.config/alltrans-next-device/authorization.json); ver governance/DEVICE_ACCESS_POLICY.md. Nao crie a autorizacao autonomamente.",
    }, ensure_ascii=False, indent=2))
    return 4


def cmd_check(args: argparse.Namespace) -> int:
    scope = args.scope or TOOL_SCOPES.get(args.tool or "", "device")
    ok, reason, details = check_authorization(args.auth_file, scope)
    current_task = os.environ.get("PIPELINE_TASK") or os.environ.get("ALLTRANS_TASK") or ""
    if not ok:
        return _deny(args.tool or "check", scope, reason, details)
    _log(args.tool or "check", scope, current_task, True, reason)
    print(json.dumps({"ok": True, "allowed": True, "scope": scope, "reason": reason, **details}, ensure_ascii=False, indent=2))
    return 0


def cmd_tool(args: argparse.Namespace) -> int:
    tool = args.tool
    scope = TOOL_SCOPES.get(tool, "device")
    ok, reason, details = check_authorization(args.auth_file, scope)
    current_task = os.environ.get("PIPELINE_TASK") or os.environ.get("ALLTRANS_TASK") or ""
    if not ok:
        return _deny(tool, scope, reason, details)
    _log(tool, scope, current_task, True, reason)
    real = shutil.which(tool, path=_clean_path())
    if not real:
        print(json.dumps({"ok": False, "error": "REAL_TOOL_NOT_FOUND", "tool": tool}, ensure_ascii=False))
        return 127
    env = dict(os.environ)
    env["PATH"] = _clean_path()
    try:
        os.execvpe(real, [real] + list(args.rest), env)
    except OSError as exc:
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "tool": tool}, ensure_ascii=False))
        return 127
    return 127


def cmd_run(args: argparse.Namespace) -> int:
    command = list(args.rest)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise GuardError("run requires a command after --")
    ok, reason, details = check_authorization(args.auth_file, args.scope)
    current_task = os.environ.get("PIPELINE_TASK") or os.environ.get("ALLTRANS_TASK") or ""
    if not ok:
        return _deny("run", args.scope, reason, details)
    _log("run", args.scope, current_task, True, reason)
    proc = subprocess.run(command, cwd=args.cwd or None, env=dict(os.environ))
    return proc.returncode


def cmd_authorize(args: argparse.Namespace) -> int:
    if args.confirm != CONFIRM_PHRASE:
        raise GuardError("authorization requires explicit --confirm %s from the user" % CONFIRM_PHRASE)
    minutes = int(args.minutes)
    if minutes <= 0 or minutes > 1440:
        raise GuardError("minutes must be between 1 and 1440")
    scopes = []
    for item in args.scope:
        for part in str(item).split(","):
            part = part.strip().lower()
            if part and part not in scopes:
                scopes.append(part)
    valid = {"screen", "device", "root", "install", "all"}
    if not scopes or any(s not in valid for s in scopes):
        raise GuardError("scope must be one of: screen, device, root, install, all")
    now = utcnow()
    data = {
        "schema_version": 1,
        "authorized": True,
        "granted_by": args.granted_by,
        "granted_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (now + _dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "task_id": args.task,
        "scopes": scopes,
        "reason": args.reason,
    }
    path = auth_path(args.auth_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    print(json.dumps({"ok": True, "authorization_file": str(path), "expires_at": data["expires_at"], "scopes": scopes, "task_id": args.task}, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deterministic deny-by-default device/screen access guard")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check authorization without executing anything")
    p_check.add_argument("--scope", default=None)
    p_check.add_argument("--tool", default=None)
    p_check.add_argument("--auth-file", default=None)

    p_tool = sub.add_parser("tool", help="Guarded shim target for a real device tool")
    p_tool.add_argument("--tool", required=True)
    p_tool.add_argument("--auth-file", default=None)
    p_tool.add_argument("rest", nargs=argparse.REMAINDER)

    p_run = sub.add_parser("run", help="Run a command only after authorization check")
    p_run.add_argument("--scope", required=True)
    p_run.add_argument("--auth-file", default=None)
    p_run.add_argument("--cwd", default=None)
    p_run.add_argument("rest", nargs=argparse.REMAINDER)

    p_auth = sub.add_parser("authorize", help="Create an explicit user authorization file (user-only action)")
    p_auth.add_argument("--scope", action="append", required=True)
    p_auth.add_argument("--task", default="*")
    p_auth.add_argument("--minutes", type=int, default=15)
    p_auth.add_argument("--reason", required=True)
    p_auth.add_argument("--confirm", required=True)
    p_auth.add_argument("--granted-by", default="user")
    p_auth.add_argument("--auth-file", default=None)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return cmd_check(args)
        if args.command == "tool":
            return cmd_tool(args)
        if args.command == "run":
            return cmd_run(args)
        if args.command == "authorize":
            return cmd_authorize(args)
        raise GuardError("unknown command")
    except GuardError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return exc.exit_code


if __name__ == "__main__":
    sys.exit(main())
