#!/usr/bin/env python3
"""Regression tests for the Doctor Jetpack Compose detection check."""
from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCTOR = (
    REPO_ROOT
    / "app/src/main/java/io/github/camillanapoles/alltransnext/DoctorFragment.java"
)
STRINGS = REPO_ROOT / "app/src/main/res/values/strings.xml"
STRINGS_PT = REPO_ROOT / "app/src/main/res/values-pt/strings.xml"


class DoctorComposeCheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.source = DOCTOR.read_text(encoding="utf-8")
        self.strings = STRINGS.read_text(encoding="utf-8")
        self.strings_pt = STRINGS_PT.read_text(encoding="utf-8")

    def test_detects_compose_marker_in_target_dex(self) -> None:
        self.assertIn(
            "Landroidx/compose/ui/platform/AndroidComposeView;", self.source
        )
        self.assertIn("detectJetpackCompose(pm, targetPkg)", self.source)
        self.assertIn("classes", self.source)
        self.assertIn(".dex", self.source)
        self.assertIn("streamContains(in, COMPOSE_UI_MARKER)", self.source)

    def test_compose_check_has_warning_and_guidance(self) -> None:
        self.assertIn("buildTargetComposeCheck(pm, targetPkg)", self.source)
        self.assertIn("doctor_check_target_ui_compose", self.source)
        self.assertIn("doctor_fix_target_ui_compose", self.source)
        self.assertIn("Jetpack Compose detected", self.strings)
        self.assertIn("Jetpack Compose detectado", self.strings_pt)
        self.assertIn("Modo Agressivo", self.strings_pt)

    def test_compose_check_runs_off_main_thread(self) -> None:
        self.assertIn("new Thread(() ->", self.source)
        self.assertIn("AllTrans-ComposeCheck", self.source)
        self.assertIn("mainHandler.post(() ->", self.source)


if __name__ == "__main__":
    unittest.main()
