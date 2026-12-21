from __future__ import annotations

import re
import unittest
from pathlib import Path

TODO = Path(__file__).resolve().parents[1] / "TODO.md"
FINAL_SHA = "84b111e5957711f4988277f435f9f22d7c04b919"


class Phase7ArchiveTest(unittest.TestCase):
    def _archive_item(self) -> re.Match[str]:
        text = TODO.read_text(encoding="utf-8")
        phase = re.search(r"^## Phase 7\b.*?(?=^## )", text, flags=re.M | re.S)
        self.assertIsNotNone(phase, "Phase 7 section missing from TODO.md")
        assert phase is not None
        match = re.search(
            r"^- \[(.)\] (\*\*APPROVAL\*\*) Archive Agent-Engineers and record final head \(tag waived\)\..*?(?=^- \[|\Z)",
            phase.group(0),
            flags=re.M | re.S,
        )
        self.assertIsNotNone(match, "Phase 7 archive item missing from TODO.md")
        assert match is not None
        return match

    def test_archive_item_is_complete(self) -> None:
        match = self._archive_item()
        self.assertEqual(match.group(1), "x")
        self.assertEqual(match.group(2), "**APPROVAL**")

    def test_archive_item_records_evidence(self) -> None:
        block = self._archive_item().group(0)
        for needle in ("#75", "#76", "2026-12-19", "isArchived=true", FINAL_SHA, "ops decision", "final-pre-archive"):
            self.assertIn(needle, block)
        self.assertIn("replaces the tag", block)


if __name__ == "__main__":
    unittest.main()
