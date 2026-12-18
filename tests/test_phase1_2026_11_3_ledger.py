"""Pin the Phase 1 ledger entries for the failed 2026.11.3 validation (issue #117)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
INVENTORY = "inventories/openclaw-2026.11.3-validation.json"


class Phase1Ledger2026113Tests(unittest.TestCase):
    def test_todo_phase1_items(self) -> None:
        text = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8")
        start = text.index("## Phase 1")
        section = text[start : text.index("## Phase 2", start)]
        lines = section.splitlines()
        self.assertTrue(any(line.startswith("- [!] **APPROVAL** Accept `2026.11.3`") for line in lines))
        self.assertTrue(any(line.startswith("- [!] **AUTO** Validate `2026.11.3`") for line in lines))
        self.assertIn(INVENTORY, section)
        self.assertIn("1747 entries", section)

    def test_todo_drops_unrecorded_note(self) -> None:
        text = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8")
        self.assertNotIn("which has no recorded", text)

    def test_definition_of_done_row1(self) -> None:
        text = (REPO_ROOT / "docs" / "definition-of-done.md").read_text(encoding="utf-8")
        rows = [line for line in text.splitlines() if line.startswith("| 1 |")]
        self.assertEqual(len(rows), 1)
        self.assertIn("| partly |", rows[0])
        self.assertIn(INVENTORY, rows[0])
        self.assertIn("#117", rows[0])
        self.assertNotIn("No validation or rollback rehearsal for `2026.11.3` is recorded", text)

    def test_inventory_exists(self) -> None:
        self.assertTrue((REPO_ROOT / INVENTORY).is_file())


if __name__ == "__main__":
    unittest.main()
