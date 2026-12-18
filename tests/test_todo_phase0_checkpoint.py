from __future__ import annotations

import re
import unittest
from pathlib import Path

TODO = Path(__file__).resolve().parents[1] / "TODO.md"


class Phase0CheckpointTest(unittest.TestCase):
    def test_checkpoint_item_is_complete_and_names_branch(self) -> None:
        text = TODO.read_text(encoding="utf-8")
        match = re.search(
            r"^- \[(.)\] \*\*APPROVAL\*\* Checkpoint partial `my-research-mcp-server`"
            r" modernization work\..*?(?=^- \[)",
            text,
            flags=re.M | re.S,
        )
        self.assertIsNotNone(match, "Phase 0 checkpoint item missing from TODO.md")
        assert match is not None
        self.assertEqual(match.group(1), "x")
        self.assertIn("#56", match.group(0))
        self.assertIn("`migration/checkpoint-2026-10-19`", match.group(0))


if __name__ == "__main__":
    unittest.main()
