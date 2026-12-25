"""The front-page documents treat Agent-Engineers as retired and agree with the ledger (issue #161)."""

from __future__ import annotations

import re
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_platform.cli import DEFAULT_REPOSITORIES  # noqa: E402

RETIRED = "agent-engineers"
OWNER_ISSUES = (63, 65, 72, 77, 79, 117)


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def section(text: str, heading: str) -> str:
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    assert match, f"no {heading!r} section"
    return match.group(1)


class AgentEngineersDocsTests(unittest.TestCase):
    def test_not_a_default_repository(self) -> None:
        self.assertTrue(DEFAULT_REPOSITORIES)
        for path in DEFAULT_REPOSITORIES:
            self.assertNotIn(RETIRED, path.lower())

    def test_not_in_readme_repository_table(self) -> None:
        match = re.search(r"^\| Repository \| Role \|.*\n(?:\|.*\n)+", read("README.md"), re.M)
        assert match, "no repository table"
        self.assertNotIn(RETIRED, match.group(0).lower())

    def test_not_in_handoff_repository_list(self) -> None:
        listed = section(read("HANDOFF_TO_CLAUDE.md"), "Repositories")
        self.assertIn("openclaw-ecc-orchestrator", listed)
        self.assertNotIn(RETIRED, listed.lower())

    def test_handoff_has_no_home_paths_and_keeps_workflow_section(self) -> None:
        handoff = read("HANDOFF_TO_CLAUDE.md")
        self.assertNotIn("/Users/", handoff)
        self.assertNotIn("/home/", handoff)
        self.assertIn("actions/upload-artifact@", section(handoff, "Workflow lines for the SBOM upload"))

    def test_readme_definition_of_done_totals_match_page(self) -> None:
        pattern = r"(\d+) met, (\d+) (?:are )?partly met,? and (\d+) (?:are )?not met"
        readme = re.search(pattern, " ".join(read("README.md").split()))
        page = " ".join(read("docs/definition-of-done.md").split())
        expected = re.search(r"(\d+) of 15 conditions are met, (\d+) are partly met,? and (\d+) are not met", page)
        assert readme, "README has no definition-of-done totals"
        assert expected, "the page has no totals"
        self.assertEqual(readme.groups(), expected.groups())

    def test_readme_ledger_counts_match_todo_markers(self) -> None:
        match = re.search(r"(\d+) items done, (\d+) in progress, (\d+) blocked and (\d+) not started", read("README.md"))
        assert match, "README has no ledger counts"
        markers = Counter(re.findall(r"^- \[([x~! ])\] ", read("TODO.md"), re.M))
        self.assertEqual([int(n) for n in match.groups()], [markers[m] for m in ("x", "~", "!", " ")])

    def test_owner_items_are_not_checked_off(self) -> None:
        titles = re.findall(r"^- \[([x~! ])\] (.*)$", read("TODO.md"), re.M)
        for issue in OWNER_ISSUES:
            with self.subTest(issue=issue):
                markers = [marker for marker, title in titles if re.search(rf"#{issue}\b", title)]
                self.assertTrue(markers, "no ledger item names the issue")
                self.assertNotIn("x", markers)


if __name__ == "__main__":
    unittest.main()
