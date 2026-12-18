"""Checks the 2026-12-18 ECC scope re-check evidence and its Phase 2 ledger entry (issue #118)."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE_NAME = "inventories/ecc-2.2.2-verification-2026-12-18.json"
EVIDENCE = ROOT / EVIDENCE_NAME
TODO = ROOT / "TODO.md"
INSTALL_PATH = "~/.claude/plugins/cache/ecc/ecc/2.2.2"


def _load() -> dict[str, Any]:
    data = json.loads(EVIDENCE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _phase2() -> str:
    text = TODO.read_text(encoding="utf-8")
    match = re.search(r"^## Phase 2 .*?(?=^## )", text, re.M | re.S)
    assert match is not None
    return match.group(0)


class EccScopeRecheckEvidenceTest(unittest.TestCase):
    def test_formatting_is_canonical(self) -> None:
        raw = EVIDENCE.read_text(encoding="utf-8")
        self.assertEqual(raw, json.dumps(json.loads(raw), indent=2, sort_keys=True) + "\n")

    def test_provenance(self) -> None:
        data = _load()
        self.assertEqual(data["schema_version"], "1.0")
        self.assertEqual(data["collected_on"], "2026-12-18")
        self.assertEqual(data["working_directory"], "~")
        self.assertEqual(data["claude_version"], "2.1.345 (Claude Code)")
        source = data["source"]
        self.assertEqual(source["issue"], "kennylhilljr/agent-control-plane-infra#118")
        self.assertEqual(source["author"], "openclaw-ops-assist[bot]")
        self.assertEqual(source["comment_created_at"], "2026-12-18T14:41:28Z")

    def test_registrations(self) -> None:
        data = _load()
        regs = {r["scope"]: r for r in data["registrations"]}
        self.assertEqual(set(regs), {"project", "user"})
        self.assertEqual(len(data["registrations"]), 2)
        for reg in regs.values():
            self.assertEqual(reg["id"], "ecc@ecc")
            self.assertEqual(reg["version"], "2.2.2")
            self.assertIs(reg["enabled"], True)
            self.assertEqual(reg["installPath"], INSTALL_PATH)
            self.assertEqual(reg["gitCommitSha"], "bf70150e")
        self.assertEqual(regs["project"]["projectPath"], "~")
        self.assertEqual(regs["project"]["installedAt"], "2026-09-24T07:16:28Z")
        self.assertEqual(regs["project"]["lastUpdated"], "2026-10-24T02:04:32Z")
        self.assertIsNone(regs["user"]["projectPath"])
        self.assertEqual(regs["user"]["installedAt"], "2026-10-24T02:10:33Z")
        self.assertEqual(regs["user"]["lastUpdated"], "2026-10-24T02:10:33Z")

    def test_settings_and_counts(self) -> None:
        data = _load()
        self.assertEqual(data["registration_source"], "~/.claude/plugins/installed_plugins.json")
        self.assertEqual(data["cache_version_directories"], ["2.2.2"])
        settings = {s["path"]: s["ecc_enabled_plugins"] for s in data["settings"]}
        self.assertEqual(settings["~/.claude/settings.json"], {"ecc@ecc": True})
        self.assertEqual(settings["~/.claude/settings.local.json"], {})
        self.assertEqual(data["registration_count"], 2)
        self.assertEqual(data["distinct_install_path_count"], 1)
        self.assertEqual(data["chosen_action"], "explain_without_removal")

    def test_runtime_load_count_not_claimed(self) -> None:
        data = _load()
        self.assertIsNone(data["runtime_load_count"])
        self.assertIs(data["runtime_load_count_observed"], False)
        self.assertIn("not observed", data["explanation"])
        self.assertNotIn("exit_code", json.dumps(data))

    def test_no_absolute_home_paths(self) -> None:
        raw = EVIDENCE.read_text(encoding="utf-8")
        self.assertNotRegex(raw, r"/(Users|home)/")


class EccScopeRecheckLedgerTest(unittest.TestCase):
    def test_phase2_links_evidence_and_explains(self) -> None:
        phase2 = _phase2()
        self.assertIn(EVIDENCE_NAME, phase2)
        self.assertIn("inventories/ecc-2.2.2-verification.json", phase2)
        self.assertIn("`project`", phase2)
        self.assertIn("`user`", phase2)
        self.assertIn("one installation listed twice", phase2)
        self.assertIn("runtime load count was not observed", phase2)
        self.assertNotIn("under re-check", phase2)


if __name__ == "__main__":
    unittest.main()
