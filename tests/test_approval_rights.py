from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MARKER = "**Decided 2026-12-17**"
CATEGORIES = (
    "secret access",
    "dependency installation",
    "network access",
    "destructive filesystem operations",
    "database migrations",
    "force pushes",
    "pull-request merges",
    "deployments",
)


def _multiplayer_section() -> str:
    text = (REPO_ROOT / "USER_ACTIONS.md").read_text(encoding="utf-8")
    start = text.index("## Multiplayer policy")
    lines = text[start:].splitlines(keepends=True)
    section = [lines[0]]
    for line in lines[1:]:
        if line.startswith("## "):
            break
        section.append(line)
    return "".join(section)


def _decision_text() -> str:
    section = _multiplayer_section()
    after = section[section.index(MARKER) :]
    end = after.find("\n4. ")
    return after if end == -1 else after[:end]


class ApprovalRightsTest(unittest.TestCase):
    def test_decision_marker_present(self) -> None:
        self.assertIn(MARKER, _multiplayer_section())

    def test_decision_names_every_right(self) -> None:
        decision = " ".join(_decision_text().split())
        for phrase in (
            "secret access",
            "network access",
            "destructive filesystem operations",
            "database migrations",
            "force pushes",
            "deployments",
            "low-risk pull requests whose CI is green",
            "dependency installation",
        ):
            self.assertIn(phrase, decision)

    def test_original_category_bullets_kept(self) -> None:
        lines = _multiplayer_section().splitlines()
        for index, category in enumerate(CATEGORIES):
            end = "." if index == len(CATEGORIES) - 1 else ";"
            self.assertIn(f"   - {category}{end}", lines)

    def test_decision_has_no_dashes(self) -> None:
        decision = _decision_text()
        for dash in ("—", "–", "--"):
            self.assertNotIn(dash, decision)

    def test_todo_item_checked(self) -> None:
        text = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8")
        item = "**MANUAL** Assign approval rights for secrets, destructive operations, and merges. Issue #64."
        self.assertTrue(any(line.startswith(f"- [x] {item}") for line in text.splitlines()))
        self.assertNotIn("- [ ] **MANUAL** Assign approval rights", text)


if __name__ == "__main__":
    unittest.main()
