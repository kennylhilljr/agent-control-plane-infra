from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "agent-engineers-extract.md"
CATEGORIES = (
    "Routing decision concepts",
    "Provider fallback intent",
    "Audit record fields",
    "Useful role prompts (after review)",
    "Budget-policy ideas",
)
STATUSES = {"adopted", "covered", "dropped"}
ORCHESTRATOR_PATH = re.compile(r"`(?:src/openclaw_ecc_orchestrator/|schemas/)[\w./-]+`")


def sections(text: str) -> dict[str, list[list[str]]]:
    """Return the table rows (cells) under each `## N. Title` heading."""
    result: dict[str, list[list[str]]] = {}
    current: str | None = None
    for line in text.splitlines():
        heading = re.match(r"^## \d+\. (.+)$", line)
        if heading:
            current = heading.group(1).strip()
            result[current] = []
        elif line.startswith("## "):
            current = None
        elif current is not None and line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells[0] in ("Concept", "---"):
                continue
            result[current].append(cells)
    return result


class AgentEngineersExtractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = DOC.read_text(encoding="utf-8")
        self.sections = sections(self.text)

    def test_covers_the_five_phase_7_categories(self) -> None:
        """AE-EXTRACT-01: the doc has one numbered section per MIGRATION_SPEC Phase 7 category."""
        self.assertEqual(tuple(self.sections), CATEGORIES)

    def test_every_entry_has_a_status_and_a_justification(self) -> None:
        """AE-EXTRACT-02: each row is adopted, covered or dropped and fills every column."""
        for category, rows in self.sections.items():
            self.assertTrue(rows, category)
            for row in rows:
                self.assertEqual(len(row), 5, row)
                self.assertTrue(all(row), row)
                self.assertIn(row[3], STATUSES, row)

    def test_covered_entries_cite_an_orchestrator_file(self) -> None:
        """AE-EXTRACT-03: every covered row names a file in openclaw-ecc-orchestrator."""
        for rows in self.sections.values():
            for row in rows:
                if row[3] == "covered":
                    self.assertRegex(row[4], ORCHESTRATOR_PATH, row)

    def test_records_source_revisions(self) -> None:
        """AE-EXTRACT-04: the doc records the Agent-Engineers and orchestrator commits it read."""
        self.assertRegex(self.text, r"Agent-Engineers was read read-only at commit `[0-9a-f]{7,40}`")
        self.assertRegex(self.text, r"`openclaw-ecc-orchestrator` at commit `[0-9a-f]{7,40}`")

    def test_no_home_paths_contact_details_or_credentials(self) -> None:
        """AE-EXTRACT-05: the public doc holds no home path, email, URL host or credential-shaped value."""
        self.assertIsNone(re.search(r"/(?:Users|home)/[^/\s`]+", self.text))
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", self.text))
        self.assertIsNone(re.search(r"https?://", self.text))
        self.assertIsNone(re.search(r"(?<![A-Za-z0-9])(?:sk-|ghp_)[A-Za-z0-9_-]{20,}", self.text))
        self.assertIsNone(re.search(r"Bearer\s+\S", self.text))
        self.assertNotIn("PRIVATE KEY", self.text)


if __name__ == "__main__":
    unittest.main()
