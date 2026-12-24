from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "ci.md"
WORKFLOW = ROOT / ".github" / "workflows" / "check.yml"
RT = chr(34) + "$RUNNER_TEMP/gitleaks" + chr(34)
SHA = "5bc41815076e6ed6ef8fbecc9d9b75bcae31f39029ceb55da08086315316e3ba"
URL = "https://github.com/gitleaks/gitleaks/releases/download/v8.21.2/gitleaks_8.21.2_linux_x64.tar.gz"
HANDOFF = ROOT / "HANDOFF_TO_CLAUDE.md"
HANDOFF_HEADING = "## Workflow lines for the SBOM upload"
PLAIN_ENDING = "      - name: Run checks\n        run: sh scripts/check.sh\n"
# The only other accepted ending. The pin stays open here because the owner
# confirms it; test_actions_are_pinned_to_commit_shas checks its form.
UPLOAD_ENDING = """\
      - name: Run checks
        shell: bash
        run: |
          set -o pipefail
          sh scripts/check.sh 2>&1 | tee "$RUNNER_TEMP/check-output.log"
      - name: Prepare the SBOM for upload
        run: python3 scripts/prepare_sbom_artifact.py --log "$RUNNER_TEMP/check-output.log"
      - name: Upload the SBOM
        uses: actions/upload-artifact@PIN
        with:
          name: sbom-${{ matrix.python-version }}
          path: build/upload/sbom.cdx.json
          if-no-files-found: error
"""
UPLOAD_PIN = re.compile(r"(?<=uses: actions/upload-artifact@)[0-9a-f]{40} # v\d+\.\d+\.\d+$", re.M)


def documented_lines() -> str:
    section = HANDOFF.read_text(encoding="utf-8").split(HANDOFF_HEADING + "\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"^```yaml\n(.*?)^```$", section, re.M | re.S)
    assert len(blocks) == 1, "the handoff section has exactly one yaml block"
    return str(blocks[0])


def with_documented_lines(workflow: str) -> str:
    """The workflow with its last step replaced; unchanged once the owner has applied the lines."""
    if workflow.endswith(PLAIN_ENDING):
        return workflow.removesuffix(PLAIN_ENDING) + documented_lines()
    return workflow


def ending_problem(workflow: str) -> str | None:
    """Say why the workflow does not end with the checks, or with the checks, the preparation and the upload."""
    code = re.sub(r"^\s*#.*$", "", workflow, flags=re.M)
    if code.count("scripts/check.sh") != 1:
        return "check.sh does not run exactly once"
    ending = UPLOAD_PIN.sub("PIN", workflow.rstrip() + "\n")
    return None if ending.endswith(("\n" + PLAIN_ENDING, "\n" + UPLOAD_ENDING)) else "unexpected last steps"


class DocsCiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = DOC.read_text(encoding="utf-8")
        self.workflow = WORKFLOW.read_text(encoding="utf-8")

    def yaml(self) -> str:
        return self.workflow

    def test_doc_has_no_workflow_copy(self) -> None:
        """DOCS-CI-01: docs/ci.md points at the committed workflow instead of a copy that can drift."""
        self.assertNotIn("```yaml", self.text)
        self.assertIn(".github/workflows/check.yml", self.text)

    def test_workflow_token_is_read_only(self) -> None:
        """DOCS-CI-11: the workflow sets a top-level read-only token and no job widens it."""
        y = self.yaml()

        self.assertIsNotNone(re.search(r"^permissions:\n  contents: read\n(?!  \S)", y, re.M))
        self.assertEqual(len(re.findall(r"^\s*permissions:", y, re.M)), 1)
        self.assertNotIn("write", y)
        self.assertNotIn("secrets.", y)
        self.assertNotIn("pull_request_target", y)

    def test_actions_are_pinned_to_commit_shas(self) -> None:
        """DOCS-CI-12: every uses: line names a full 40-hex commit SHA with a version comment."""
        uses = re.findall(r"^\s*-?\s*uses:\s*(.+)$", self.yaml(), re.M)

        self.assertGreaterEqual(len(uses), 2)
        for ref in uses:
            self.assertRegex(ref, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+$")

    def test_checkout_does_not_persist_token(self) -> None:
        """DOCS-CI-13: checkout leaves the token out of the clone that gitleaks scans."""
        self.assertIsNotNone(re.search(r"uses: actions/checkout@\S+.*\n\s+with:\n\s+persist-credentials: false\n", self.yaml()))

    def test_workflow_contains_required_pieces(self) -> None:
        """DOCS-CI-02: the workflow names triggers, matrix, actions and the pinned gitleaks download."""
        y = self.yaml()

        for needle in (
            "push:",
            "pull_request:",
            "ubuntu-latest",
            "'3.11'",
            "'3.13'",
            "actions/checkout@",
            "actions/setup-python@",
            "${{ matrix.python-version }}",
            URL,
            SHA + "  gitleaks_8.21.2_linux_x64.tar.gz",
            "sha256sum -c ",
            "-C " + RT,
            RT + ' >> "$GITHUB_PATH"',
        ):
            self.assertIn(needle, y)

    def test_triggers_are_nested_under_on(self) -> None:
        """DOCS-CI-03: push and pull_request are indented under on:."""
        y = self.yaml()

        self.assertIsNotNone(re.search(r"^on:\n(?:[ ]+.*\n)*?[ ]+push:", y, re.M))
        self.assertIsNotNone(re.search(r"^on:\n(?:[ ]+.*\n)*?[ ]+pull_request:", y, re.M))
        self.assertIsNotNone(re.search(r"^  push:\n    branches: \[main\]\n", y, re.M))
        self.assertIsNotNone(re.search(r"^  pull_request:\n    branches: \[main\]\n", y, re.M))

    def test_setup_python_uses_matrix_version(self) -> None:
        """DOCS-CI-04: setup-python reads the matrix Python version."""
        y = self.yaml()

        self.assertIsNotNone(re.search(r"^\s*python-version: \$\{\{ matrix\.python-version \}\}\s*$", y, re.M))

    def test_gitleaks_url_versions_agree(self) -> None:
        """DOCS-CI-05: every gitleaks URL uses v8.21.2 in both the tag and the file name."""
        y = self.yaml()

        urls = re.findall(
            r"https://github\.com/gitleaks/gitleaks/releases/download/v([0-9.]+)"
            r"/gitleaks_([0-9.]+)_linux_x64\.tar\.gz",
            y,
        )

        self.assertTrue(urls)
        for pair in urls:
            self.assertEqual(pair, ("8.21.2", "8.21.2"))

    def test_checksum_failure_stops_before_extraction(self) -> None:
        """DOCS-CI-06: sha256sum -c reads the generated file and runs before tar extracts under RUNNER_TEMP."""
        y = self.yaml()

        self.assertNotIn("|| true", y)
        self.assertNotIn("continue-on-error", y)
        self.assertNotIn("set +e", y)

        ck = re.search(r"sha256sum -c (\S+)", y)
        self.assertIsNotNone(ck)
        assert ck is not None
        self.assertIsNotNone(re.search(r"> " + re.escape(ck.group(1)) + r"\b", y))

        i_s = y.find("sha256sum -c ")
        i_t = y.find("tar -xzf ")
        self.assertNotEqual(i_s, -1)
        self.assertNotEqual(i_t, -1)
        self.assertLess(i_s, i_t)

        self.assertIsNotNone(
            re.search(
                r"^\s*tar -xzf gitleaks_8\.21\.2_linux_x64\.tar\.gz -C " + re.escape(RT) + r"\s*$",
                y,
                re.M,
            )
        )

    def test_workflow_ends_with_check_script(self) -> None:
        """DOCS-CI-07: check.sh runs once, followed by nothing or only by the SBOM preparation and upload."""
        self.assertIsNone(ending_problem(self.yaml()))

    def test_other_endings_are_rejected(self) -> None:
        """DOCS-CI-15: a dropped safeguard, another step or another upload path is not an accepted ending."""
        y = self.yaml()
        extra = "      - name: Extra\n        run: echo extra\n"
        rejected = [y + extra, y.replace("      - name: Run checks\n", PLAIN_ENDING + "      - name: Run checks\n")]
        applied = with_documented_lines(y)
        for old, new in (
            ("          set -o pipefail\n", ""),
            ("        shell: bash\n", ""),
            (" 2>&1 | tee", " | tee"),
            ("path: build/upload/sbom.cdx.json", "path: build"),
            ("if-no-files-found: error", "if-no-files-found: ignore"),
            ("      - name: Upload the SBOM\n", extra + "      - name: Upload the SBOM\n"),
            ("      - name: Upload the SBOM\n", "      - name: Upload the SBOM\n        if: always()\n"),
        ):
            self.assertIn(old, applied)
            rejected.append(applied.replace(old, new))
        for number, workflow in enumerate(rejected):
            with self.subTest(case=number):
                self.assertIsNotNone(ending_problem(workflow))

    def test_doc_names_install_path_hook_and_later_gates(self) -> None:
        """DOCS-CI-08: the doc names the install path, the hook command and the deferred gates."""
        for needle in (
            ".github/workflows/check.yml",
            "git config core.hooksPath githooks",
            "SBOM generation runs in `scripts/check.sh`",
            "build/sbom.cdx.json",
            "scripts/check_sbom.py",
            "80% diff coverage",
            "formatter",
            "lint",
            "type checking",
        ):
            self.assertIn(needle, self.text)

    def test_dependency_audit_is_not_a_later_gate(self) -> None:
        """DOCS-CI-14: the doc describes the pip-audit stage and no longer lists it as a later gate."""
        self.assertIn("## Later gates", self.text)
        before, after = self.text.split("## Later gates", 1)
        for needle in ("pip_audit --skip-editable", "## Dependency audit", "ALLOW_NO_DEV_TOOLS=1"):
            self.assertIn(needle, before)
        self.assertNotIn("dependency vulnerability", after)
        self.assertIn("uploading the SBOM as a CI artifact", after)
        self.assertIn("secret scanning of CI logs and artifacts", after)

    def test_doc_describes_sbom_preparation(self) -> None:
        """DOCS-CI-16: the doc describes the script, points at the handoff lines and states the scan's limits."""
        for needle in (
            "scripts/prepare_sbom_artifact.py --log FILE",
            HANDOFF_HEADING.removeprefix("## "),
            "cannot hide a secret that was printed",
            "does not run when the checks fail",
        ):
            self.assertIn(needle, self.text)

    def test_handoff_lines_are_the_accepted_ending(self) -> None:
        """DOCS-CI-17: the handoff documents exactly the accepted lines and how to confirm the pin."""
        self.assertEqual(UPLOAD_PIN.sub("PIN", documented_lines()), UPLOAD_ENDING)
        self.assertIn(
            "gh api repos/actions/upload-artifact/git/ref/tags/v4.6.2 --jq .object.sha", HANDOFF.read_text(encoding="utf-8")
        )

    def test_doc_describes_optional_check_steps(self) -> None:
        """DOCS-CI-10: the doc says ShellCheck and the inventory validator are skipped when absent."""
        self.assertIn("shellcheck not installed; skipping", self.text)
        self.assertIn("scripts/check_inventories.py", self.text)
        self.assertIn("ALLOW_NO_GITLEAKS=1", self.text)
        self.assertNotIn("inventories/latest.json", self.text)

    def test_doc_describes_coverage_gates(self) -> None:
        """DOCS-CI-14: the doc describes the coverage gates and how a shallow CI checkout gets origin/main."""
        for needle in ("scripts/coverage_gate.py", "coverage-baseline.json", "DIFF_COVERAGE_BASE", "git fetch --unshallow"):
            self.assertIn(needle, self.text)

    def test_doc_has_no_en_or_em_dash(self) -> None:
        """DOCS-CI-09: the doc and the workflow have no en or em dash."""
        for text in (self.text, self.workflow):
            self.assertNotIn(chr(0x2013), text)
            self.assertNotIn(chr(0x2014), text)


class DocumentedUploadWorkflowTests(DocsCiTests):
    """Every rule above also holds for the workflow with the handoff lines applied."""

    def setUp(self) -> None:
        super().setUp()
        self.workflow = with_documented_lines(self.workflow)
        self.assertIn("actions/upload-artifact@", self.workflow)


if __name__ == "__main__":
    unittest.main()
