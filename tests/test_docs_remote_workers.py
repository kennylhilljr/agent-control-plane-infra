from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "security" / "remote-workers.md"
TODO = ROOT / "TODO.md"

HEADINGS = [
    "Scope",
    "What would run off this host",
    "Credentials and scoping",
    "Network egress",
    "Repository content and provider data policies",
    "Cancellation and cleanup",
    "Recommendation",
]
FINDING_SECTIONS = HEADINGS[1:6]
PROVIDERS = ["Anthropic", "OpenAI", "Google", "Groq", "Moonshot", "OpenRouter"]
CITATION = re.compile(r"https://\S+, read \d{4}-\d{2}-\d{2}\)")


def sections(text: str) -> dict[str, str]:
    """Map each level-2 heading to the text up to the next level-2 heading."""
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def paragraphs(body: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]


class RemoteWorkersReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = DOC.read_text(encoding="utf-8")
        self.sections = sections(self.text)

    def test_headings_in_order(self) -> None:
        """SEC-RW-01: the review has exactly the seven sections, in order."""
        self.assertEqual(re.findall(r"^## (.+)$", self.text, re.M), HEADINGS)

    def test_each_section_has_finding_and_mitigation(self) -> None:
        """SEC-RW-02: every review section pairs at least one finding with a mitigation."""
        for name in FINDING_SECTIONS:
            with self.subTest(section=name):
                body = self.sections[name]
                self.assertIn("Finding:", body)
                self.assertIn("Mitigation:", body)

    def test_recommendation_keeps_approval_with_operator(self) -> None:
        """SEC-RW-03: the recommendation leaves enabling to the operator, after the pilot approval."""
        body = self.sections["Recommendation"]
        self.assertTrue(paragraphs(body)[0].startswith("Recommendation:"))
        for needle in ("APPROVAL", "#72", "Tailscale/TLS", "- [ ] "):
            self.assertIn(needle, body)

    def test_each_provider_has_cited_finding_and_mitigation(self) -> None:
        """SEC-RW-04: each provider gets a finding with an official citation and read date, then a mitigation.

        A finding that leaves something unverified must be followed by a mitigation with an operator action.
        """
        paras = paragraphs(self.sections["Repository content and provider data policies"])
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                idx = [i for i, p in enumerate(paras) if p.startswith(f"Finding: {provider}")]
                self.assertEqual(len(idx), 1, f"one finding paragraph for {provider}")
                finding = paras[idx[0]]
                self.assertRegex(finding, CITATION)
                self.assertLess(idx[0] + 1, len(paras))
                mitigation = paras[idx[0] + 1]
                self.assertTrue(mitigation.startswith("Mitigation:"))
                if "unverified" in finding:
                    self.assertTrue(
                        "Operator action" in mitigation or "Do not place" in mitigation or "stays parked" in mitigation
                    )

    def test_github_is_covered_as_a_content_recipient(self) -> None:
        """SEC-RW-05: the review covers Actions logs, artifacts and caches and the full-history checkout."""
        body = self.sections["Repository content and provider data policies"]
        for needle in ("logs", "artifacts", "Caches", "fetch-depth: 0", "docs.github.com"):
            self.assertIn(needle, body)
        self.assertIn("fetch-depth: 0", self.sections["What would run off this host"])

    def test_names_workflows_and_secret_loader(self) -> None:
        """SEC-RW-06: the review is grounded in the files that exist in this repository."""
        for needle in (
            ".github/workflows/backup-review.yml",
            ".github/workflows/check.yml",
            "bin/with-keychain-secrets",
            "CLAUDE_CODE_OAUTH_TOKEN",
        ):
            self.assertIn(needle, self.text)
        for path in (".github/workflows/backup-review.yml", ".github/workflows/check.yml", "bin/with-keychain-secrets"):
            self.assertTrue((ROOT / path).exists(), path)

    def test_writing_rules(self) -> None:
        """SEC-RW-07: no long dashes, no home folder paths and nothing shaped like a credential."""
        self.assertNotIn(chr(0x2013), self.text)
        self.assertNotIn(chr(0x2014), self.text)
        self.assertNotIn(" -- ", self.text)
        self.assertIsNone(re.search(r"/(Users|home)/[A-Za-z]", self.text))
        self.assertIsNone(re.search(r"(?<![A-Za-z0-9])(sk-|ghp_)[A-Za-z0-9]{20,}", self.text))

    def test_todo_points_at_review_and_item_stays_open(self) -> None:
        """SEC-RW-08: TODO.md links the review and the Phase 8 approval item is still unchecked."""
        todo = TODO.read_text(encoding="utf-8")
        self.assertIn("docs/security/remote-workers.md", todo)
        self.assertIn("- [ ] **APPROVAL** Enable remote/cloud workers after security review.", todo)
        self.assertNotIn("- [x] **APPROVAL** Enable remote/cloud workers", todo)


if __name__ == "__main__":
    unittest.main()
