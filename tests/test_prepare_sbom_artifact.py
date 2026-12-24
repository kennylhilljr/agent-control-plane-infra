"""Tests for scripts/prepare_sbom_artifact.py (issue #159).

Every path is in a temporary folder, gitleaks is a fake shell script on a
temporary PATH, and every fake secret is built at run time.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "prepare_sbom_artifact.py"

_spec = importlib.util.spec_from_file_location("prepare_sbom_artifact", SCRIPT)
assert _spec is not None and _spec.loader is not None
prepare = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prepare)

PYPROJECT = '[project]\nname = "demo-pkg"\nversion = "1.0"\n\n[project.optional-dependencies]\ndev = ["ruff>=0.6"]\n'
LOG = "==> unit tests\nRan 3 tests in 0.1s\n\nOK\n==> secret scan\n"

SECRETS = {
    "pem-private-key": "-" * 5 + "BEGIN OPENSSH PRIVATE KEY" + "-" * 5,
    "sk-key": "sk-" + "proj-" + "aB3" * 10,
    "github-token": "ghp" + "_" + "aB3d" * 9,
    "github-fine-grained-token": "github" + "_pat_" + "A1" * 11 + "_" + "b2C" * 19 + "d4",
    "slack-token": "xox" + "b-" + "1234567890-abcDEF",
    "aws-access-key-id": "AKIA" + "Q7" * 8,
    "google-api-key": "AIza" + "Sy3_-" * 7,
    "bearer-token": "Bearer " + "abc.DEF-123" * 2,
}

# The fake records its arguments, the folder mode and copies of the files it
# was given, prints a marker that must never be shown, then exits or hangs.
FAKE_GITLEAKS = """#!/bin/sh
printf '%s\\n' "$@" > "$FAKE_RECORD/argv"
ls -ld "$2" | cut -c1-10 > "$FAKE_RECORD/mode"
cp "$2"/* "$FAKE_RECORD/"
echo "GITLEAKS-OUTPUT"
echo "GITLEAKS-OUTPUT" >&2
[ -z "${FAKE_HANG:-}" ] || exec sleep 30
exit "${FAKE_EXIT:-0}"
"""


class PrepareSbomTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home = base / "homes" / "someone"
        self.repo = self.home / "work" / "repo"
        self.tools = base / "tools"
        self.record = base / "record"
        self.scratch = base / "scratch"
        for folder in (self.repo / "build", self.tools, self.record, self.scratch):
            folder.mkdir(parents=True)
        (self.repo / "pyproject.toml").write_text(PYPROJECT)
        self.gitleaks = self.tools / "gitleaks"
        self.gitleaks.write_text(FAKE_GITLEAKS)
        self.gitleaks.chmod(0o755)
        self.log = base / "check-output.log"
        self.log.write_text(LOG)
        self.sbom = self.repo / "build" / "sbom.cdx.json"
        self.output = self.repo / "build" / "upload" / "sbom.cdx.json"
        self.write_sbom(self.document())
        env = {
            "PATH": os.pathsep.join((str(self.tools), "/usr/bin", "/bin")),
            "FAKE_RECORD": str(self.record),
        }
        for patcher in (
            mock.patch.dict(os.environ, env),
            mock.patch.object(tempfile, "tempdir", str(self.scratch)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("ALLOW_NO_GITLEAKS", None)

    def document(self) -> dict[str, Any]:
        """What cyclonedx-py writes for an editable install, plus a path in a bom-ref and in a package URL."""
        local_ref = "local @ %s/vendor/local" % self.repo
        encoded = ("file://%s/vendor/local" % self.repo).replace(":", "%3A").replace("/", "%2F")
        return {
            "bomFormat": "CycloneDX",
            "specVersion": "1.6",
            "metadata": {"component": {"bom-ref": "root-component", "name": "demo-pkg", "type": "application"}},
            "components": [
                {
                    "bom-ref": "demo-pkg==1.0",
                    "externalReferences": [
                        {"comment": "PackageSource: Local", "type": "distribution", "url": "file://%s" % self.repo},
                        {"type": "vcs", "url": "https://example.invalid/demo-pkg"},
                    ],
                    "name": "demo-pkg",
                    "type": "library",
                    "version": "1.0",
                },
                {"bom-ref": "ruff==0.6", "name": "ruff", "purl": "pkg:pypi/ruff@0.6", "type": "library"},
                {
                    "bom-ref": local_ref,
                    "description": "built in %s/cache" % self.home,
                    "name": "local",
                    "purl": "pkg:pypi/local@1?download_url=%s&arch=any" % encoded,
                    "type": "library",
                },
            ],
            "dependencies": [
                {"ref": "root-component", "dependsOn": ["demo-pkg==1.0", local_ref]},
                {"ref": local_ref, "dependsOn": ["ruff==0.6"]},
            ],
        }

    def write_sbom(self, document: Any) -> None:
        self.sbom.write_text(json.dumps(document, indent=2))

    def run_main(self, *extra: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = ["--log", str(self.log), "--sbom", str(self.sbom), "--output", str(self.output), *extra]
        with redirect_stdout(out), redirect_stderr(err):
            code = prepare.main(argv, repo_root=self.repo, home=self.home)
        printed = out.getvalue() + err.getvalue()
        self.assertNotIn("GITLEAKS-OUTPUT", printed)
        self.assertNotIn(str(self.home), printed)
        self.assertEqual(list(self.scratch.iterdir()), [], "the private folder was left behind")
        return code, printed

    def assert_fails(self, message: str) -> str:
        code, printed = self.run_main()
        self.assertEqual(code, 1, printed)
        self.assertIn(message, printed)
        self.assertFalse(self.output.exists())
        return printed

    def test_editable_install_sbom_is_cleaned(self) -> None:
        code, printed = self.run_main()
        self.assertEqual(code, 0, printed)
        text = self.output.read_text()
        document = json.loads(text)
        self.assertEqual(text, json.dumps(document, indent=2, sort_keys=True) + "\n")
        for leak in ("file:", str(self.home), "someone"):
            self.assertNotIn(leak, text)
        demo, _, local = document["components"]
        self.assertEqual(demo["externalReferences"], [{"type": "vcs", "url": "https://example.invalid/demo-pkg"}])
        self.assertEqual(local["purl"], "pkg:pypi/local@1?arch=any")
        self.assertEqual(local["description"], "built in <local-path>/cache")
        self.assertEqual([path.name for path in self.output.parent.iterdir()], [self.output.name])

    def test_references_still_match_after_cleaning(self) -> None:
        document = self.document()
        purl_ref = "pkg:pypi/other@1?vcs_url=git%2Bfile%3A%2F%2F%2Fsrv%2Fother"
        document["components"].append({"bom-ref": purl_ref, "name": "other"})
        document["dependencies"][0]["dependsOn"].append(purl_ref)
        self.write_sbom(document)
        code, printed = self.run_main()
        self.assertEqual(code, 0, printed)
        cleaned = json.loads(self.output.read_text())
        refs = {item["bom-ref"] for item in cleaned["components"]} | {"root-component"}
        self.assertIn("local @ <local-path>/vendor/local", refs)
        self.assertIn("pkg:pypi/other@1", refs)
        for entry in cleaned["dependencies"]:
            self.assertLessEqual({entry["ref"], *entry["dependsOn"]}, refs)

    def test_references_that_would_merge_fail(self) -> None:
        document = self.document()
        for ref in ("pkg:pypi/x@1", "pkg:pypi/x@1?download_url=file:///srv/x"):
            document["components"].append({"bom-ref": ref, "name": "x"})
        self.write_sbom(document)
        self.assert_fails("two different bom-ref values equal")

    def test_local_external_references_are_dropped(self) -> None:
        document = self.document()
        for url in ("/srv/x", "FILE:///srv/x", "file%3A%2F%2F%2Fsrv%2Fx", "%252Fsrv%252Fx", "C:\\x", "git+file:///srv/x"):
            document["components"][1]["externalReferences"] = [{"type": "distribution", "url": url}]
            self.write_sbom(document)
            with self.subTest(url=url):
                code, printed = self.run_main()
                self.assertEqual(code, 0, printed)
                self.assertEqual(json.loads(self.output.read_text())["components"][1]["externalReferences"], [])

    def test_remaining_local_paths_fail(self) -> None:
        encoded_repo = str(self.repo).replace("/", "%2F")
        cases = (
            ("file URL", {"description": "see file:///srv/x"}, "file-url"),
            ("encoded file URL", {"description": "see file%3A%2F%2F%2Fsrv"}, "file-url"),
            ("encoded root", {"description": encoded_repo}, "local-root"),
            ("double encoded root", {"description": encoded_repo.replace("%", "%25")}, "local-root"),
            ("sibling of the home folder", {"description": "%s-old" % self.home}, "local-root"),
            ("macOS user", {"description": "/Users/" + "other/x"}, "user-path"),
            ("Linux user", {"description": "/home/" + "other"}, "user-path"),
            ("encoded user", {"description": "%2Fhome%2F" + "other"}, "user-path"),
            ("member name", {str(self.repo): 1}, "local-root"),
            ("encoded member name", {"%2FUsers%2F" + "other": 1}, "user-path"),
        )
        for label, members, rule in cases:
            document = self.document()
            document["components"][1].update(members)
            self.write_sbom(document)
            with self.subTest(case=label):
                self.assertRegex(self.assert_fails(rule), r"cleaned SBOM line \d+: " + rule)

    def test_invalid_sboms_fail(self) -> None:
        other = self.document()
        other["components"] = other["components"][:1]
        for label, content, message in (
            ("not JSON", b"{", "not strict UTF-8 JSON"),
            ("not UTF-8", b'"\xff"', "not strict UTF-8 JSON"),
            ("duplicate", b'{"a": 1, "a": 2}', "not strict UTF-8 JSON"),
            ("infinite", b'{"a": 1e999}', "not strict JSON"),
            ("extra missing", json.dumps(other).encode(), "fails validation"),
            ("empty", b"", "SBOM file is empty"),
        ):
            self.sbom.write_bytes(content)
            with self.subTest(case=label):
                self.assert_fails(message)

    def test_secret_in_log_fails(self) -> None:
        for rule, secret in SECRETS.items():
            for prefix in ("value=", "\x1b[31m", '{"x": "a\\n', "https://x.invalid/?q%3D"):
                self.log.write_text(LOG + prefix + secret + "\n")
                with self.subTest(rule=rule, prefix=prefix):
                    printed = self.assert_fails("log line 6: " + rule)
                    self.assertNotIn(secret, printed)

    def test_secret_in_sbom_fails(self) -> None:
        for rule, secret in SECRETS.items():
            document = self.document()
            document["components"][1]["description"] = "first line\n" + secret
            self.write_sbom(document)
            with self.subTest(rule=rule):
                printed = self.assert_fails(rule)
                self.assertRegex(printed, r"(?m)^sbom upload: SBOM line \d+: " + rule)
                self.assertRegex(printed, r"(?m)^sbom upload: cleaned SBOM line \d+: " + rule)
                self.assertNotIn(secret, printed)

    def test_secret_only_in_a_dropped_reference_fails(self) -> None:
        document = self.document()
        secret = SECRETS["github-token"]
        document["components"][0]["externalReferences"][0]["url"] = "file:///srv/" + secret
        self.write_sbom(document)
        printed = self.assert_fails("SBOM line")
        self.assertNotIn("cleaned SBOM", printed)
        self.assertNotIn(secret, printed)

    def test_ordinary_output_does_not_match(self) -> None:
        self.log.write_text(
            LOG + "task-list-with-a-very-long-hyphenated-name\nsk-short ghp_short AKIA xoxb- AIza\n"
            "Bearer <redacted>\nbearer token missing\ntest_risk-aaaaaaaaaaaaaaaaaaaaaaaaaa ... ok\n"
        )
        code, printed = self.run_main()
        self.assertEqual(code, 0, printed)

    def test_missing_or_empty_log_fails_and_removes_stale_output(self) -> None:
        for label, message in (("missing", "cannot read the log file"), ("empty", "log file is empty")):
            self.log.unlink(missing_ok=True)
            if label == "empty":
                self.log.write_text(" \n")
            self.output.parent.mkdir(exist_ok=True)
            self.output.write_text("stale")
            with self.subTest(case=label):
                self.assert_fails(message)

    def test_output_must_not_be_an_input(self) -> None:
        link = self.repo / "link.json"
        os.link(self.sbom, link)
        for path in (self.sbom, self.log, link):
            before = path.read_bytes()
            self.output = path
            with self.subTest(path=path.name):
                code, printed = self.run_main()
                self.assertEqual(code, 1)
                self.assertIn("same file", printed)
                self.assertEqual(path.read_bytes(), before)

    def test_output_that_cannot_be_removed_or_written_fails(self) -> None:
        self.output.mkdir(parents=True)
        code, printed = self.run_main()
        self.assertEqual((code, "cannot remove the old output" in printed), (1, True))
        self.output.rmdir()
        with mock.patch.object(prepare.os, "replace", side_effect=OSError("SECRET-TEXT")):
            printed = self.assert_fails("cannot write the output file")
        self.assertNotIn("SECRET-TEXT", printed)
        self.assertEqual(list(self.output.parent.iterdir()), [])

    def test_gitleaks_scans_private_copies(self) -> None:
        code, printed = self.run_main()
        self.assertEqual(code, 0, printed)
        argv = (self.record / "argv").read_text().splitlines()
        self.assertEqual([argv[0], *argv[2:]], ["dir", "--no-banner", "--redact", "--exit-code", "1"])
        self.assertEqual(Path(argv[1]).parent, self.scratch)
        self.assertEqual((self.record / "mode").read_text().strip(), "drwx------")
        self.assertEqual((self.record / "check-output.log").read_text(), LOG)
        self.assertEqual((self.record / "sbom.cdx.json").read_text(), self.output.read_text())

    def test_gitleaks_finding_fails(self) -> None:
        for status in ("1", "2"):
            with self.subTest(status=status), mock.patch.dict(os.environ, FAKE_EXIT=status):
                self.assert_fails("gitleaks reported a finding or failed")

    def test_gitleaks_timeout_fails(self) -> None:
        with (
            mock.patch.dict(os.environ, FAKE_HANG="1"),
            mock.patch.object(prepare, "GITLEAKS_TIMEOUT_SECONDS", 0.5),
        ):
            self.assert_fails("gitleaks timed out")

    def test_missing_gitleaks_fails_unless_allowed(self) -> None:
        self.gitleaks.unlink()
        with mock.patch.dict(os.environ, PATH=str(self.tools)):
            self.assert_fails("gitleaks is not installed")
            with mock.patch.dict(os.environ, ALLOW_NO_GITLEAKS="0"):
                self.assert_fails("gitleaks is not installed")
            with mock.patch.dict(os.environ, ALLOW_NO_GITLEAKS="1"):
                code, printed = self.run_main()
        self.assertEqual(code, 0, printed)
        self.assertIn("skipped by ALLOW_NO_GITLEAKS=1", printed)
        self.assertTrue(self.output.exists())

    def test_gitleaks_that_cannot_start_fails(self) -> None:
        self.gitleaks.write_text("#!/nonexistent/interpreter\n")
        self.assert_fails("gitleaks scan could not run")

    def test_unexpected_error_prints_a_fixed_line(self) -> None:
        with mock.patch.object(prepare, "validate_sbom", side_effect=KeyError("SECRET-TEXT")):
            self.assertEqual(self.assert_fails("unexpected error"), "sbom upload: unexpected error\n")

    def test_command_line(self) -> None:
        """The script runs on its own, and a usage error exits 1 without repeating an argument."""
        for argv, code in ((("--help",), 0), ((), 1), (("--log", "x", "--SECRET-TEXT"), 1)):
            with self.subTest(argv=argv):
                result = subprocess.run((sys.executable, str(SCRIPT), *argv), capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertNotIn("SECRET-TEXT", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
