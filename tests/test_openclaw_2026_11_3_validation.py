"""Pin the committed OpenClaw 2026.11.3 validation evidence (issue #117)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_inventories  # noqa: E402

RELATIVE = "inventories/openclaw-2026.11.3-validation.json"
PATH = REPO_ROOT / RELATIVE


class OpenClaw2026113ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = PATH.read_text(encoding="utf-8")
        self.data = json.loads(self.text)

    def test_identity_and_result(self) -> None:
        self.assertEqual(self.data["version"], "2026.11.3")
        self.assertEqual(self.data["build"], "847611d")
        self.assertEqual(self.data["validated_on"], "2026-12-18")
        self.assertEqual(self.data["result"], "fail")

    def test_login_shell_mismatch_recorded(self) -> None:
        runtime = self.data["runtime"]
        self.assertIs(runtime["login_shell_resolves_target"], False)
        self.assertEqual(runtime["login_shell_version"], "2026.11.1")

    def test_rollback_rehearsal(self) -> None:
        backups = self.data["backups"]
        self.assertEqual(backups["rollback_rehearsal_entry_count"], 1747)
        self.assertEqual(backups["rollback_rehearsal_file_count"], 1318)
        self.assertIs(backups["rollback_rehearsal_verified"], True)
        self.assertIs(backups["fresh_agent_platform_checkpoint"], False)

    def test_doctor_and_security_counts(self) -> None:
        doctor = self.data["doctor"]
        security = self.data["security"]
        self.assertEqual(doctor["warnings"], 8)
        self.assertEqual(len(doctor["warning_findings"]), 8)
        self.assertEqual(doctor["lint_exit_code"], 1)
        self.assertEqual(security["critical"], 0)
        self.assertEqual(security["warnings"], 6)
        self.assertEqual(len(security["warning_titles"]), 6)

    def test_gate_failures_and_not_run(self) -> None:
        self.assertEqual(len(self.data["gate_failures"]), 4)
        self.assertEqual(len(self.data["not_run"]), 4)

    def test_passes_inventory_checker(self) -> None:
        self.assertEqual(check_inventories.check_file(PATH, RELATIVE), [])

    def test_no_absolute_home_paths(self) -> None:
        self.assertNotIn("/Users/", self.text)
        self.assertNotIn("/home/", self.text)


if __name__ == "__main__":
    unittest.main()
