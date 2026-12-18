"""Checks the committed Agent-Engineers dependency evidence (reads committed files only)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

REQUIRED_SOURCES = [
    "legacy-identifiers",
    "launchd-user-agents",
    "launchd-global-agents",
    "launchd-daemons",
    "launchctl-list",
    "launchctl-system-domain",
    "user-crontab",
    "system-crontab",
    "root-crontab",
    "login-items",
    "background-task-management",
    "processes",
    "openclaw-files",
    "openclaw-cron",
    "repositories",
    "orchestrator-checkout",
    "github-repository",
    "github-workflows",
    "github-webhooks",
    "github-deploy-keys",
    "github-apps",
]
ROOT_GAPS = {"launchctl-system-domain", "root-crontab", "background-task-management"}
ADMIN_GAPS = {"github-webhooks", "github-deploy-keys", "github-apps"}
TOP_LEVEL = {
    "schema_version",
    "collected_at",
    "repository",
    "search_terms",
    "dropped_term_count",
    "commands",
    "notes",
    "excluded",
    "scanned_sources",
    "consumers",
    "active_consumer_count",
    "possibly_active_consumer_count",
    "permitted_gaps",
    "coverage_complete",
    "github_repository",
}
CONSUMER_KEYS = {
    "kind",
    "identifier",
    "source",
    "matched_terms",
    "activity",
    "evidence",
    "description",
    "proposed_action",
    "undo",
    "checkpoint",
}


def latest_evidence() -> Path:
    found = sorted((REPO_ROOT / "inventories").glob("agent-engineers-dependencies-*.json"))
    if not found:
        raise AssertionError("no committed agent-engineers-dependencies-*.json evidence")
    return found[-1]


class DependencyEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = latest_evidence()
        self.report: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))

    def statuses(self) -> dict[str, str]:
        return {record["source"]: record["status"] for record in self.report["scanned_sources"]}

    def test_top_level_shape(self) -> None:
        self.assertTrue(TOP_LEVEL <= set(self.report))
        self.assertEqual(self.report["repository"], "kennylhilljr/Agent-Engineers")
        self.assertIn("agent-engineers", {entry["term"] for entry in self.report["search_terms"]})
        self.assertTrue(self.report["commands"])
        self.assertTrue(all(isinstance(command, str) for command in self.report["commands"]))

    def test_every_source_once_with_allowed_status(self) -> None:
        names = [record["source"] for record in self.report["scanned_sources"]]
        self.assertEqual(names, REQUIRED_SOURCES)
        for name, status in self.statuses().items():
            self.assertNotIn(status, ("partial", "not scanned (unavailable)", "not scanned (skipped by flag)"), name)
            if status == "not scanned (needs root)":
                self.assertIn(name, ROOT_GAPS)
            if status == "not scanned (needs admin)":
                self.assertIn(name, ADMIN_GAPS)
        self.assertEqual(self.statuses()["github-apps"], "not scanned (needs admin)")
        self.assertEqual(self.statuses()["orchestrator-checkout"], "scanned")
        self.assertEqual(self.statuses()["repositories"], "scanned")
        gaps = sorted(name for name, status in self.statuses().items() if status.startswith("not scanned"))
        self.assertEqual(self.report["permitted_gaps"], gaps)
        self.assertIs(self.report["coverage_complete"], True)

    def test_consumers(self) -> None:
        active = possibly = 0
        for consumer in self.report["consumers"]:
            self.assertEqual(set(consumer), CONSUMER_KEYS)
            for key in ("identifier", "description", "undo", "checkpoint"):
                self.assertTrue(consumer[key], key)
            self.assertIn(consumer["activity"], ("active", "possibly-active", "inactive", "reference"))
            if consumer["activity"] in ("inactive", "reference"):
                self.assertEqual(consumer["proposed_action"], "leave")
            else:
                self.assertIn(consumer["proposed_action"], ("disable", "remove-reference"))
            active += consumer["activity"] == "active"
            possibly += consumer["activity"] == "possibly-active"
        self.assertEqual(self.report["active_consumer_count"], active)
        self.assertEqual(self.report["possibly_active_consumer_count"], possibly)

    def test_passes_inventory_checker(self) -> None:
        scripts = str(REPO_ROOT / "scripts")
        sys.path.insert(0, scripts)
        self.addCleanup(sys.path.remove, scripts)
        import check_inventories

        self.assertEqual(check_inventories.check_file(self.path, self.path.name), [])

    def test_todo_records_the_report(self) -> None:
        todo = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8")
        self.assertIn("- [x] **AUTO** Produce active-dependency report.", todo)
        self.assertIn("checked by #80", todo)


if __name__ == "__main__":
    unittest.main()
