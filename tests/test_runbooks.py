from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNBOOKS = ROOT / "docs" / "runbooks"
OPERATOR = RUNBOOKS / "operator.md"
INCIDENT = RUNBOOKS / "incident.md"
PROCEDURES = tuple(RUNBOOKS / name for name in ("backup.md", "restore.md", "upgrade.md"))
ALL_RUNBOOKS = (OPERATOR, INCIDENT, *PROCEDURES)
INCIDENTS = (
    "Leaked secret",
    "Runaway cost",
    "Gateway down",
    "Bad merge",
    "Stuck run",
)
FIELDS = ("Detection", "First action", "Who approves", "Rollback")
OPERATOR_SECTIONS = (
    "Roles",
    "Approvals by role",
    "Daily checks",
    "Weekly recertification",
    "Where alerts arrive",
)
OWNER_ONLY = (
    "secret access",
    "network access",
    "destructive filesystem operations",
    "database migrations",
    "force pushes",
    "deployments",
)


def h2_sections(text: str) -> dict[str, str]:
    """Return the body under each `## Title` heading."""
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts), 2)}


class RunbookTests(unittest.TestCase):
    def setUp(self) -> None:
        self.operator = OPERATOR.read_text(encoding="utf-8")
        self.incident = INCIDENT.read_text(encoding="utf-8")

    def test_readme_links_both_runbooks(self) -> None:
        """RUNBOOK-01: README.md links the operator and incident runbooks."""
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("(docs/runbooks/operator.md)", readme)
        self.assertIn("(docs/runbooks/incident.md)", readme)

    def test_readme_links_procedure_runbooks(self) -> None:
        """RUNBOOK-07: README.md links the backup, restore and upgrade runbooks."""
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for doc in PROCEDURES:
            self.assertIn(f"(docs/runbooks/{doc.name})", readme)

    def test_procedure_runbooks_have_dry_run_checks_and_rollback(self) -> None:
        """RUNBOOK-08: each procedure runbook names prerequisites, a dry run, checks and a rollback."""
        for doc in PROCEDURES:
            headings = re.findall(r"^#{2,3} (.+)$", doc.read_text(encoding="utf-8"), flags=re.M)
            text = " ".join(headings).lower()
            for word in ("prerequisites", "dry run", "check", "rollback"):
                self.assertIn(word, text, f"{doc.name}: {word}")

    def test_operator_runbook_sections(self) -> None:
        """RUNBOOK-02: the operator runbook covers roles, approvals, daily checks, recertification and alerts."""
        self.assertEqual(tuple(h2_sections(self.operator)), OPERATOR_SECTIONS)

    def test_owner_only_approvals_match_the_recorded_decision(self) -> None:
        """RUNBOOK-03: every owner-only category from #64 maps to the owner; the bot gets exactly two."""
        table = h2_sections(self.operator)["Approvals by role"]
        rows = [
            [c.strip() for c in line.strip().strip("|").split("|")]
            for line in table.splitlines()
            if line.startswith("|") and not line.startswith("| ---")
        ][1:]
        for category in OWNER_ONLY:
            matches = [r for r in rows if r[0].startswith(category)]
            self.assertEqual(len(matches), 1, category)
            self.assertEqual(matches[0][1], "owner", category)
        bot_rows = [r[0] for r in rows if r[1].startswith("bot")]
        self.assertEqual(len(bot_rows), 2, bot_rows)
        self.assertTrue(any("CI is green" in r for r in bot_rows))
        self.assertTrue(any(r == "dependency installation" for r in bot_rows))

    def test_merge_queue_merges_follow_the_approvals_table(self) -> None:
        """RUNBOOK-03: #126 binds team.json merge_approval: agents to the #64 low-risk, green-CI row."""
        section = " ".join(h2_sections(self.operator)["Approvals by role"].split())
        self.assertIn("#126", section)
        self.assertIn("`merge_approval: agents`, agents may approve only a low-risk merge whose CI is green", section)
        self.assertIn("Every other merge needs an owner approval", section)
        self.assertIn(
            "For the Phase 6 pilot merge gate, agent merge approval counts only "
            "with the owner's plan approval and milestone acceptance",
            section,
        )
        self.assertIn(
            "the agent approvals of the pilot merges in rm-m0b, rm-m0f and rm-m1f count, whatever their risk",
            section,
        )
        self.assertIn("the low-risk/green-CI limit applies to later merges", section)
        self.assertNotIn("the agent approvals of the pilot merges count under this rule", section)

    def test_each_incident_has_the_four_fields(self) -> None:
        """RUNBOOK-04: every incident lists detection, first action, who approves and rollback, in order."""
        sections = h2_sections(self.incident)
        self.assertEqual(tuple(sections), INCIDENTS)
        for name, body in sections.items():
            labels = re.findall(r"^- \*\*(.+?):\*\*", body, flags=re.M)
            self.assertEqual(tuple(labels), FIELDS, name)

    def test_relative_links_resolve(self) -> None:
        """RUNBOOK-05: relative Markdown links in the runbooks point at files that exist."""
        for doc in ALL_RUNBOOKS:
            for target in re.findall(r"\]\(([^)#:]+)\)", doc.read_text(encoding="utf-8")):
                self.assertTrue((doc.parent / target).exists(), f"{doc.name}: {target}")

    def test_no_personal_details(self) -> None:
        """RUNBOOK-06: the public runbooks name roles only: no home paths, emails or @handles."""
        for doc in ALL_RUNBOOKS:
            text = doc.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"/(?:Users|home)/\w", text), doc.name)
            self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.\w", text), doc.name)
            self.assertIsNone(re.search(r"(?<![\w`])@[A-Za-z0-9-]+", text), doc.name)


if __name__ == "__main__":
    unittest.main()
