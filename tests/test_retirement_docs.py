"""TODO.md and AGENTS.md describe the issue #80 retirement verifier."""

from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


class RetirementDocsTests(unittest.TestCase):
    def test_todo_item_in_progress(self) -> None:
        text = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8")
        lines = text.splitlines()
        index = next(i for i, line in enumerate(lines) if "Issue #80." in line)
        self.assertTrue(lines[index].startswith("- [~] **AUTO** Verify revoked credentials"))
        block = []
        for line in lines[index + 1 :]:
            if not line.startswith("  "):
                break
            block.append(line)
        added = "\n".join(block)
        self.assertIn("retire-agent-engineers verify", added)
        self.assertIn("(#107)", added)
        for bad in ("—", "–", "--"):
            self.assertNotIn(bad, added)

    def test_agents_describes_the_command(self) -> None:
        text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("three subcommands", text)
        self.assertIn("`src/agent_platform/retirement.py`", text)
        self.assertIn("rollback is removing that file", text)


if __name__ == "__main__":
    unittest.main()
