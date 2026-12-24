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
# Each provider's finding must cite at least one page on that provider's own domain.
PROVIDERS = {
    "Anthropic": ("privacy.claude.com", "anthropic.com"),
    "OpenAI": ("openai.com",),
    "Google": ("ai.google.dev", "google.com"),
    "Groq": ("groq.com",),
    "Moonshot": ("platform.kimi.ai", "moonshot.ai", "moonshot.cn"),
    "OpenRouter": ("openrouter.ai",),
}
CITATION = re.compile(r"(https://(\S+?)/\S*), read \d{4}-\d{2}-\d{2}\)")
WORKFLOWS = ROOT / ".github" / "workflows"
HANDOFF = ROOT / "HANDOFF_TO_CLAUDE.md"
LAST_STEP = "      - name: Run checks\n        run: sh scripts/check.sh\n"
SBOM_UPLOAD = re.compile(
    r"^        uses: actions/upload-artifact@[0-9a-f]{40} # v[0-9.]+\n"
    r"        with:\n"
    r"          name: sbom-\$\{\{ matrix\.python-version \}\}\n"
    r"          path: build/upload/sbom\.cdx\.json\n"
    r"          if-no-files-found: error\n(?! {9})",
    re.M,
)


def uploads_only_prepared_sbom(workflow: str) -> bool:
    """True when the workflow uploads nothing, or only the file scripts/prepare_sbom_artifact.py wrote."""
    return "upload-artifact" not in SBOM_UPLOAD.sub("", workflow, count=1)


def with_documented_lines(workflow: str) -> str:
    """check.yml with the handoff lines applied; unchanged once the owner has applied them."""
    section = HANDOFF.read_text(encoding="utf-8").split("## Workflow lines for the SBOM upload\n", 1)[1]
    lines = section.split("```yaml\n", 1)[1].split("```", 1)[0]
    return workflow.removesuffix(LAST_STEP) + lines if workflow.endswith(LAST_STEP) else workflow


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
        """SEC-RW-04: each provider gets a finding citing its own official page with a read date, then a mitigation.

        A finding that leaves something unverified must be followed by a mitigation that names an operator action.
        """
        paras = paragraphs(self.sections["Repository content and provider data policies"])
        for provider, domains in PROVIDERS.items():
            with self.subTest(provider=provider):
                idx = [i for i, p in enumerate(paras) if p.startswith(f"Finding: {provider}")]
                self.assertEqual(len(idx), 1, f"one finding paragraph for {provider}")
                finding = paras[idx[0]]
                hosts = [m.group(2) for m in CITATION.finditer(finding)]
                self.assertTrue(
                    any(h == d or h.endswith("." + d) for h in hosts for d in domains),
                    f"{provider} finding cites none of {domains}: {hosts}",
                )
                self.assertLess(idx[0] + 1, len(paras))
                mitigation = paras[idx[0] + 1]
                self.assertTrue(mitigation.startswith("Mitigation:"))
                if "unverified" in finding:
                    self.assertTrue(
                        "Operator action" in mitigation or "(#60)" in mitigation or "written data policy" in mitigation,
                        f"{provider}: unverified finding without a confirmation action",
                    )

    def test_github_is_covered_as_a_content_recipient(self) -> None:
        """SEC-RW-05: GitHub is covered as a content recipient, and a remote checkout is distinguished from prompts."""
        paras = paragraphs(self.sections["Repository content and provider data policies"])
        github = [i for i, p in enumerate(paras) if p.startswith("Finding: GitHub Actions stores")]
        self.assertEqual(len(github), 1)
        finding, mitigation = paras[github[0]], paras[github[0] + 1]
        for needle in ("logs", "artifacts", "Caches", "docs.github.com", "unverified"):
            self.assertIn(needle, finding)
        self.assertTrue(mitigation.startswith("Mitigation:"))
        self.assertIn("Operator action", mitigation)
        content = next(p for p in paras if p.startswith("Finding: Content leaves the host"))
        for needle in ("sent to model providers", "unit-scoped", "remote checkout", "whole repository", "fetch-depth: 0"):
            self.assertIn(needle, content)
        self.assertIn("`scope.files` does not limit", self.sections["What would run off this host"])

    def test_workflow_claims_match_the_workflows(self) -> None:
        """SEC-RW-09: what the review says about the two workflows is still true of the YAML."""
        backup = (WORKFLOWS / "backup-review.yml").read_text(encoding="utf-8")
        check = (WORKFLOWS / "check.yml").read_text(encoding="utf-8")
        for needle in (
            "secrets.CLAUDE_CODE_OAUTH_TOKEN",
            "fetch-depth: 0",
            "timeout-minutes:",
            "pull-requests: write",
            "issues: write",
            "id-token: write",
            "--allowedTools Read,Grep,Glob",
            "concurrency:",
            "isCrossRepository | not",
        ):
            self.assertIn(needle, backup)
        self.assertNotIn("secrets.", check)
        self.assertIn("persist-credentials: false", check)
        for text in (backup, check):
            self.assertNotIn("actions/cache", text)
        self.assertNotIn("upload-artifact", backup)
        self.assertTrue(uploads_only_prepared_sbom(check))

    def test_check_workflow_may_upload_only_the_prepared_sbom(self) -> None:
        """SEC-RW-10: the documented upload is accepted; another path or a second upload is not."""
        applied = with_documented_lines((WORKFLOWS / "check.yml").read_text(encoding="utf-8"))
        self.assertIn("upload-artifact", applied)
        self.assertTrue(uploads_only_prepared_sbom(applied))
        path = "path: build/upload/sbom.cdx.json\n"
        upload = applied[applied.index("      - name: Upload the SBOM\n") :]
        for label, changed in (
            ("original SBOM", applied.replace(path, "path: build/sbom.cdx.json\n")),
            ("whole folder", applied.replace(path, "path: build/upload\n")),
            ("path list", applied.replace(path, "path: |\n            build/upload/sbom.cdx.json\n            .\n")),
            ("second path", applied + "          path: .\n"),
            ("second upload", applied + upload),
        ):
            with self.subTest(case=label):
                self.assertNotEqual(changed, applied)
                self.assertFalse(uploads_only_prepared_sbom(changed))

    def test_review_names_the_only_artifact(self) -> None:
        """SEC-RW-11: the review says which artifact check.yml may upload."""
        self.assertNotIn("or uploads an artifact today", self.text)
        self.assertIn("uploads only the SBOM that `scripts/prepare_sbom_artifact.py` cleaned", self.text)

    def test_names_workflows_and_secret_loader(self) -> None:
        """SEC-RW-06: the review is grounded in the files that exist in this repository."""
        for needle in (
            ".github/workflows/backup-review.yml",
            ".github/workflows/check.yml",
            "bin/with-keychain-secrets",
            "CLAUDE_CODE_OAUTH_TOKEN",
        ):
            self.assertIn(needle, self.text)
        for path in (".github/workflows/backup-review.yml", ".github/workflows/check.yml"):
            self.assertTrue((ROOT / path).exists(), path)
        # The Keychain loader lives in the orchestrator repository; the review must say so.
        self.assertIn("script in the orchestrator repository", self.text)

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
