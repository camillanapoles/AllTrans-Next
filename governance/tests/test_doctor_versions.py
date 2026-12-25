#!/usr/bin/env python3
"""Regression tests that the Doctor displays app versions."""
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


class DoctorAppVersionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.source = DOCTOR.read_text(encoding="utf-8")
        self.strings = STRINGS.read_text(encoding="utf-8")
        self.strings_pt = STRINGS_PT.read_text(encoding="utf-8")

    def test_enabled_apps_include_version(self) -> None:
        self.assertIn("PackageInfo info = pm.getPackageInfo(pkg, 0);", self.source)
        self.assertIn('entry += " v" + version;', self.source)

    def test_target_app_summary_and_report_include_version(self) -> None:
        self.assertIn("currentTargetVersion", self.source)
        self.assertIn('summary += " v" + currentTargetVersion;', self.source)
        self.assertIn("BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE",
                      self.source)

    def test_report_header_formats_module_version_code(self) -> None:
        self.assertIn(
            "Generated: %1$s • App v%2$s (%3$d)", self.strings
        )
        self.assertIn(
            "Gerado em: %1$s • App v%2$s (%3$d)", self.strings_pt
        )


if __name__ == "__main__":
    unittest.main()
