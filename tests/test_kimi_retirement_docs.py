"""Kimi retirement is recorded consistently in TODO.md, USER_ACTIONS.md and the evidence (issue #60)."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TODO = ROOT / "TODO.md"
USER_ACTIONS = ROOT / "USER_ACTIONS.md"
EVIDENCE = ROOT / "inventories" / "runner-certification-2026-12-19.json"

DECISION = "https://github.com/kennylhilljr/agent-control-plane-infra/issues/59#issuecomment-7825985082"
IMPLEMENTATION = "https://github.com/kennylhilljr/openclaw-ecc-orchestrator/pull/91"
ARCHIVE = "https://github.com/kennylhilljr/agent-control-plane-infra/issues/60#issuecomment-7861361704"
RECERT = "https://github.com/kennylhilljr/agent-control-plane-infra/issues/60#issuecomment-7861363732"
# Runner set of the first recertification without Kimi, transcribed from RECERT; not derived from the docs.
EXPECTED_RUNNERS = frozenset({"claude", "codex", "gemini", "groq"})


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, heading
    return match.group(1)


def item(text: str, start: str) -> str:
    """A list item starting with ``start`` up to the next top-level list item or heading."""
    index = text.index(start)
    rest = text[index + len(start) :]
    end = re.search(r"^(?:- \[|\d+\. |#)", rest, re.M)
    return start + (rest[: end.start()] if end else rest)


class KimiRetirementDocsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.todo = TODO.read_text(encoding="utf-8")
        self.phase3 = section(self.todo, "Phase 3 — Runner certification")
        self.backlog = section(self.todo, "Backlog (useful, not blocking)")
        self.actions = USER_ACTIONS.read_text(encoding="utf-8")

    def test_retire_item_complete_with_links(self) -> None:
        text = item(self.phase3, "- [x] **APPROVAL** Retain or retire Kimi based on benchmark.")
        self.assertNotIn("- [~] **APPROVAL** Retain or retire Kimi", self.todo)
        for url in (DECISION, IMPLEMENTATION, ARCHIVE, RECERT):
            self.assertIn(url, text)
        self.assertIn("without waiting for the benchmark", text)
        self.assertIn("runner-certification-2026-12-19.json", text)

    def test_benchmark_item_superseded_not_run(self) -> None:
        text = item(self.phase3, "- [x] **AUTO** Benchmark Kimi against Gemini on long-context tasks.")
        self.assertIn("not run", text)
        self.assertIn("retired without a benchmark", text)

    def test_api_worker_item_drops_kimi(self) -> None:
        text = item(self.backlog, "- [ ] **AUTO** API worker so ")
        self.assertIn("Gemini and Groq", text)
        self.assertNotIn("kimi", text.lower())

    def test_revocation_pending_for_kenny(self) -> None:
        text = item(section(self.actions, "Provider retention decisions"), "3. ")
        self.assertIn("retire Kimi", text)
        self.assertIn("`MOONSHOT_API_KEY`", text)
        self.assertIn("Pending, Kenny", text)
        self.assertIn("only stopped loading it", text)
        self.assertNotRegex(text, r"MOONSHOT_API_KEY\s*=")
        self.assertNotIn("The Kimi credential is still required", self.actions)

    def test_recertification_command_runner_set(self) -> None:
        credentials = section(self.actions, "Credentials")
        commands = [line for line in credentials.splitlines() if "runners.certify" in line]
        self.assertEqual(len(commands), 1)
        values = re.findall(r"--runners[ =](\S+)", commands[0])
        self.assertEqual(len(values), 1)
        runners = [name.strip() for name in values[0].split(",")]
        self.assertTrue(EXPECTED_RUNNERS)
        self.assertNotIn("", runners)
        self.assertEqual(len(runners), len(set(runners)))
        self.assertNotIn("kimi", runners)
        self.assertEqual(set(runners), EXPECTED_RUNNERS)
        self.assertNotIn("Rerun before 2026-10-25", credentials)
        self.assertIn("expire after 7 days", credentials)

    def test_items_appear_once(self) -> None:
        for start in (
            "Retain or retire Kimi based on benchmark.",
            "Benchmark Kimi against Gemini on long-context tasks.",
            "**AUTO** API worker so ",
        ):
            self.assertEqual(self.todo.count(start), 1, start)

    def test_definition_of_done_row5(self) -> None:
        text = (ROOT / "docs" / "definition-of-done.md").read_text(encoding="utf-8")
        rows = [line for line in text.splitlines() if line.startswith("| 5 |")]
        self.assertEqual(len(rows), 1)
        self.assertIn("| met |", rows[0])
        self.assertIn("runner-certification-2026-12-19.json", rows[0])
        self.assertTrue(rows[0].endswith("| none |"), rows[0])
        self.assertIn("5 of 15 conditions are\nmet, 6 are partly met", text)
        ledger = item(
            section(self.todo, "Phase 8 — Production readiness"), "- [~] **AUTO** Verify all definition-of-done conditions."
        )
        self.assertIn("now 4 met, 3 partly, 8 not met", ledger)
        self.assertIn("now 5 met, 6 partly, 4 not met", ledger)

    def test_evidence_matches_runner_set(self) -> None:
        data = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        self.assertTrue(data["gate"]["gate_met"])
        self.assertEqual(set(data["runners"]), EXPECTED_RUNNERS)
        for name, record in data["runners"].items():
            self.assertEqual(record["status"], "certified", name)

    def test_history_preserved(self) -> None:
        self.assertIn("- [x] **MANUAL** Configure Kimi credential.", self.todo)
        self.assertIn("Kimi certified on `kimi-k2.7-code`", self.actions)


if __name__ == "__main__":
    unittest.main()
