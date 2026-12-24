"""The definition-of-done table agrees with its own totals, the ledger and committed evidence (issue #160)."""

from __future__ import annotations

import re
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "definition-of-done.md"
TODO = ROOT / "TODO.md"

HEADER = ["#", "Condition (section 16)", "Status", "Evidence", "Unverified (needs the host)", "Blocking issues"]
STATUSES = ("met", "partly", "not met")
# Open on 2026-12-24, as listed in issue #160. Update this when the page is rechecked.
OPEN_ISSUES = frozenset(f"#{n}" for n in (63, 65, 66, 68, 69, 72, 75, 77, 78, 79, 81, 92, 107, 117)) | {
    "openclaw-ecc-orchestrator#92"
}
STALE_CLAIMS = (
    "Issue #97 stays open",
    "Today `claude plugin list`",
    "contradicts the Phase 2 record",
    "has not run",
    "has not been dispatched",
    "no report exists",
    "Pilot reviews have not run",
    "repository is not archived",
    "has not been produced",
    "How the live checks were made",
)


def cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


class DefinitionOfDoneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = PAGE.read_text(encoding="utf-8")
        self.flat = " ".join(self.text.split())
        table = [line for line in self.text.splitlines() if line.startswith("|")]
        self.header = cells(table[0])
        self.rows = [cells(line) for line in table[2:]]

    def totals(self) -> tuple[int, int, int]:
        counts = Counter(row[2] for row in self.rows)
        return counts["met"], counts["partly"], counts["not met"]

    def test_fifteen_unique_rows_in_order(self) -> None:
        self.assertEqual(self.header, HEADER)
        self.assertEqual([row[0] for row in self.rows], [str(n) for n in range(1, 16)])
        self.assertEqual(len({row[1] for row in self.rows}), 15)
        for row in self.rows:
            self.assertEqual(len(row), len(HEADER), row[0])
            self.assertTrue(all(row), row[0])

    def test_valid_statuses(self) -> None:
        for row in self.rows:
            self.assertIn(row[2], STATUSES, row[0])

    def test_page_totals_match_rows(self) -> None:
        match = re.search(r"(\d+) of 15 conditions are met, (\d+) are partly met,? and (\d+) are not met", self.flat)
        assert match, "no result totals"
        self.assertEqual(tuple(int(n) for n in match.groups()), self.totals())

    def test_newest_todo_note_totals_match_rows(self) -> None:
        todo = TODO.read_text(encoding="utf-8")
        start = todo.index("**AUTO** Verify all definition-of-done conditions.")
        item = re.split(r"^(?:- \[|## )", todo[start:], maxsplit=1, flags=re.M)[0]
        notes = re.split(r"^\s+(?=\d{4}-\d{2}-\d{2}:)", item, flags=re.M)[1:]
        newest = " ".join(max(notes, key=lambda note: note[:10]).split())
        match = re.search(r"(\d+) met, (\d+) partly, (\d+) not met", newest)
        assert match, newest
        self.assertEqual(tuple(int(n) for n in match.groups()), self.totals())

    def test_named_inventories_exist(self) -> None:
        paths = set(re.findall(r"inventories/[\w./-]*\w", self.text))
        self.assertTrue(paths)
        for path in paths:
            self.assertTrue((ROOT / path).is_file(), path)

    def test_blocking_column_names_only_open_issues(self) -> None:
        for row in self.rows:
            named = set(re.findall(r"[\w-]*#\d+", row[-1]))
            self.assertLessEqual(named, OPEN_ISSUES, row[0])
            if row[2] != "met" and not named:
                self.assertIn("no open issue", row[-1].lower(), row[0])

    def test_stale_claims_do_not_return(self) -> None:
        for claim in STALE_CLAIMS:
            self.assertNotIn(claim, self.flat)

    def row(self, number: int) -> dict[str, str]:
        return dict(zip(HEADER, self.rows[number - 1], strict=True))

    def test_row10_dates_approval_attribution(self) -> None:
        row = self.row(10)
        for needle in ("Approval rights are decided (#64", "On 2026-10-18", "`gateway-owner`"):
            self.assertIn(needle, row["Evidence"])
        self.assertNotIn("records the shared owner profile", row["Evidence"])
        self.assertNotIn("approvals go through", row["Evidence"])
        self.assertNotIn("approval rights and the audit", row["Evidence"])
        self.assertIn("`decided_by`", row["Unverified (needs the host)"])
        self.assertIn("shared owner profile", row["Unverified (needs the host)"])

    def test_row13_records_secret_triage(self) -> None:
        evidence = self.row(13)["Evidence"]
        self.assertIn("The secret triage is recorded", evidence)
        self.assertIn("inventories/agent-engineers-secret-triage-2026-12.json", evidence)
        self.assertIn("#57, closed", evidence)
        self.assertNotIn("triage is blocked", evidence)

    def test_row15_lists_the_open_phases(self) -> None:
        phases: list[str] = []
        phase = None
        for line in TODO.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                match = re.match(r"## Phase (\d+) ", line)
                phase = match.group(1) if match else None
            elif phase and re.match(r"- \[[ ~!]\]", line) and phase not in phases:
                phases.append(phase)
        expected = f"items in phases {', '.join(phases[:-1])} and {phases[-1]}."
        self.assertIn(expected, self.row(15)["Evidence"])

    def test_states_committed_evidence_only(self) -> None:
        self.assertIn("used committed evidence only and made no live checks", self.flat)
        self.assertIn("2026-12-24", self.flat)


if __name__ == "__main__":
    unittest.main()
