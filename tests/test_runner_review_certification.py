"""Pin the Phase 3 review-role certification evidence for Codex and Groq (issue #61)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
REPORT = "inventories/runner-certification-2026-12-19.json"
ORCHESTRATOR_COMMIT = "bee4298f7437391f023f99224a6131656d7abc62"
CODEX_CHECKS = [
    "installed",
    "authentication",
    "live_inference",
    "repo_exercise",
    "cancellation_timeout",
    "review",
    "log_inspection",
    "metadata_capture",
]


def _load_report() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((REPO_ROOT / REPORT).read_text(encoding="utf-8"))
    return data


def _check(runner: dict[str, Any], name: str) -> dict[str, Any]:
    matches = [check for check in runner["checks"] if check["name"] == name]
    if len(matches) != 1:
        raise AssertionError(f"expected one {name} check, found {len(matches)}")
    return matches[0]


def _verdict(review: dict[str, Any]) -> dict[str, Any]:
    detail: str = review["detail"]
    verdict: dict[str, Any] = json.loads(detail[detail.index("{") :])
    return verdict


class RunnerReviewCertificationTests(unittest.TestCase):
    def _phase3_items(self) -> list[str]:
        text = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8")
        lines = text.splitlines()
        return [line for line in lines if line.startswith("- [") and "Issue #61." in line]

    def _codex_paragraph(self) -> str:
        lines = (REPO_ROOT / "TODO.md").read_text(encoding="utf-8").splitlines()
        index = next(i for i, line in enumerate(lines) if "Certify Codex read/edit/test/commit/review/cancel" in line)
        return lines[index + 1]

    def test_both_issue_61_items_complete(self) -> None:
        items = self._phase3_items()
        self.assertEqual(len(items), 2)
        for item in items:
            self.assertTrue(item.startswith("- [x] "), item)

    def test_codex_paragraph_cites_new_report(self) -> None:
        paragraph = self._codex_paragraph()
        self.assertIn(REPORT, paragraph)
        self.assertIn(ORCHESTRATOR_COMMIT, paragraph)
        self.assertIn("issues/60#issuecomment-7861363732", paragraph)
        self.assertIn("inventories/runner-certification-2026-12-18.json", paragraph)
        self.assertNotIn("Rerun `--runners codex` after the reset", paragraph)

    def test_report_provenance(self) -> None:
        report = _load_report()
        self.assertEqual(report["captured"], "2026-12-19")
        self.assertEqual(report["orchestrator_commit"], ORCHESTRATOR_COMMIT)
        self.assertIn("bin/with-keychain-secrets", report["launcher"])
        self.assertIn("green", report["orchestrator_tests"])

    def test_codex_certified_with_all_checks(self) -> None:
        codex = _load_report()["runners"]["codex"]
        self.assertEqual(codex["status"], "certified")
        self.assertEqual(codex["version"], "codex-cli 0.169.1")
        self.assertEqual(codex["models"], ["gpt-6-luna"])
        self.assertEqual([check["name"] for check in codex["checks"]], CODEX_CHECKS)
        for check in codex["checks"]:
            self.assertEqual(check["status"], "pass", check["name"])

    def test_groq_review_passes(self) -> None:
        groq = _load_report()["runners"]["groq"]
        self.assertEqual(groq["status"], "certified")
        review = _check(groq, "review")
        self.assertEqual(review["status"], "pass")
        self.assertTrue(review["detail"].startswith("input_tokens=277 output_tokens=384;"))
        self.assertLess(277 + 384, 8000)

    def test_review_verdicts_name_planted_defect(self) -> None:
        runners = _load_report()["runners"]
        for name, line in (("codex", 4), ("groq", 6)):
            with self.subTest(runner=name):
                verdict = _verdict(_check(runners[name], "review"))
                self.assertEqual(verdict["verdict"], "request_changes")
                findings = [f for f in verdict["findings"] if f["file"] == "discount.py"]
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0]["line"], line)
                self.assertIn("discount", findings[0]["description"].lower())
                self.assertIn("price", findings[0]["description"].lower())

    def test_definition_of_done_rows_3_and_4(self) -> None:
        text = (REPO_ROOT / "docs" / "definition-of-done.md").read_text(encoding="utf-8")
        for number in ("3", "4"):
            rows = [line for line in text.splitlines() if line.startswith(f"| {number} |")]
            self.assertEqual(len(rows), 1)
            self.assertIn("| met |", rows[0])
            self.assertIn(REPORT, rows[0])
            self.assertNotIn("unexercised", rows[0])
            self.assertTrue(rows[0].endswith("| none |"), rows[0])


if __name__ == "__main__":
    unittest.main()
