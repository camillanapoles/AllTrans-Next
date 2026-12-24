#!/usr/bin/env python3
"""Tests for deterministic deny-by-default device access guard."""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
GUARD = REPO_ROOT / "governance" / "device_guard.py"
SHIMS = REPO_ROOT / "governance" / "device_shims"


def utc(delta_seconds: int = 0) -> str:
    value = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delta_seconds)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


class DeviceGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.auth = self.tmp / "authorization.json"
        self.log = self.tmp / "device_guard.log"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def env(self, task: str = "K01", auth: Path | None = None) -> dict:
        env = dict(os.environ)
        env["ALLTRANS_DEVICE_AUTH_FILE"] = str(auth or self.auth)
        env["ALLTRANS_DEVICE_LOG"] = str(self.log)
        env["PIPELINE_TASK"] = task
        env.pop("ALLTRANS_TASK", None)
        return env

    def write_auth(self, **overrides) -> Path:
        data = {
            "schema_version": 1,
            "authorized": True,
            "granted_by": "user",
            "granted_at": utc(-5),
            "expires_at": utc(600),
            "task_id": "K01",
            "scopes": ["screen", "device"],
            "reason": "test authorization",
        }
        data.update(overrides)
        self.auth.write_text(json.dumps(data), encoding="utf-8")
        return self.auth

    def guard(self, *args: str, env: dict | None = None, check: bool = False):
        proc = subprocess.run(
            [sys.executable, str(GUARD), *args],
            capture_output=True, text=True, env=env or self.env(), check=False,
        )
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            data = None
        return proc.returncode, data, proc.stdout + proc.stderr

    def test_missing_authorization_denies_and_does_not_execute(self):
        marker = self.tmp / "must-not-exist"
        code, data, raw = self.guard(
            "run", "--scope", "screen", "--", sys.executable, "-c",
            "from pathlib import Path; Path(%r).write_text('x')" % str(marker),
        )
        self.assertEqual(code, 4, raw)
        self.assertTrue(data["blocked"], raw)
        self.assertEqual(data["error"], "DEVICE_AUTHORIZATION_REQUIRED")
        self.assertFalse(marker.exists(), "command must not execute when denied")
        log = self.log.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(log), 1)
        entry = json.loads(log[0])
        self.assertFalse(entry["allowed"])
        self.assertEqual(entry["reason"], "AUTH_FILE_MISSING")

    def test_valid_authorization_allows_scoped_command(self):
        self.write_auth()
        marker = self.tmp / "allowed-marker"
        code, data, raw = self.guard(
            "run", "--scope", "screen", "--", sys.executable, "-c",
            "from pathlib import Path; Path(%r).write_text('ok')" % str(marker),
        )
        self.assertEqual(code, 0, raw)
        self.assertTrue(marker.exists(), raw)
        entry = json.loads(self.log.read_text(encoding="utf-8").strip().splitlines()[-1])
        self.assertTrue(entry["allowed"])

    def test_expired_wrong_scope_wrong_task_and_not_true_are_denied(self):
        cases = [
            ({"expires_at": utc(-1)}, "AUTH_EXPIRED"),
            ({"scopes": ["install"]}, "AUTH_SCOPE_NOT_GRANTED"),
            ({"task_id": "K02"}, "AUTH_TASK_MISMATCH"),
            ({"authorized": False}, "AUTH_NOT_TRUE"),
            ({"expires_at": "not-a-date"}, "AUTH_EXPIRES_AT_INVALID"),
            ({"authorized": "true"}, "AUTH_NOT_TRUE"),
        ]
        for overrides, expected in cases:
            with self.subTest(overrides=overrides):
                self.write_auth(**overrides)
                code, data, raw = self.guard("check", "--scope", "screen")
                self.assertEqual(code, 4, raw)
                self.assertEqual(data["reason"], expected, raw)

    def test_root_requires_root_scope_even_with_device(self):
        self.write_auth(scopes=["device", "screen"])
        code, data, raw = self.guard("check", "--tool", "su")
        self.assertEqual(code, 4, raw)
        self.assertEqual(data["reason"], "AUTH_SCOPE_NOT_GRANTED")
        self.write_auth(scopes=["root"])
        code, data, raw = self.guard("check", "--tool", "su")
        self.assertEqual(code, 0, raw)
        self.assertTrue(data["allowed"])

    def test_shim_adb_is_blocked_without_authorization(self):
        env = self.env()
        env["PATH"] = str(SHIMS) + os.pathsep + env.get("PATH", "")
        proc = subprocess.run(
            [str(SHIMS / "adb"), "devices"],
            capture_output=True, text=True, env=env, check=False,
        )
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["blocked"], proc.stdout)
        self.assertEqual(data["error"], "DEVICE_AUTHORIZATION_REQUIRED")
        self.assertEqual(data["tool"], "adb")

    def test_authorize_requires_user_confirmation_phrase(self):
        bad = subprocess.run(
            [sys.executable, str(GUARD), "authorize", "--scope", "screen", "--reason", "x", "--confirm", "sim"],
            capture_output=True, text=True, env=self.env(), check=False,
        )
        self.assertEqual(bad.returncode, 3, bad.stdout + bad.stderr)
        self.assertFalse(self.auth.exists())
        good = subprocess.run(
            [sys.executable, str(GUARD), "authorize", "--scope", "screen", "--task", "K01",
             "--minutes", "5", "--reason", "test authorized", "--confirm", "AUTORIZO_ACESSO_DISPOSITIVO"],
            capture_output=True, text=True, env=self.env(), check=False,
        )
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        self.assertTrue(self.auth.is_file())
        data = json.loads(self.auth.read_text(encoding="utf-8"))
        self.assertTrue(data["authorized"])


if __name__ == "__main__":
    unittest.main()
