"""CLI tests for `agent-platform retire-agent-engineers verify` (issue #80).

Each test runs cli.main with injected RetirementDeps: a fake fetch, a fake
dependency scanner, a temporary home and a fixed clock. The evidence check
runs the real scripts/check_inventories.py in a subprocess.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _retirement_fixtures import (  # noqa: E402
    NOW,
    FakeFetch,
    FakeRun,
    certification_document,
    env_text,
    environ,
    manifest_document,
    old_anthropic,
    scanner_report,
)

from agent_platform import cli  # noqa: E402
from agent_platform import retirement as r  # noqa: E402

COMMON_KEYS = {"ok", "operation", "changed", "checks", "warnings", "required_user_actions", "rollback_checkpoint"}


def real_check(path: Path) -> bool:
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_inventories.py"), str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result.returncode == 0


class Harness:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.home.mkdir()
        self.out_dir = root / "out"
        self.out_dir.mkdir()
        self.output = self.out_dir / "agent-engineers-retirement-2026-12-18.json"
        self.manifest = root / "manifest.json"
        self.manifest.write_text(json.dumps(manifest_document()), encoding="utf-8")
        self.env_file = root / "legacy.env"
        self.env_file.write_text(env_text(), encoding="utf-8")
        self.certification = root / "certification.json"
        self.certification.write_text(json.dumps(certification_document()), encoding="utf-8")
        self.fetch = FakeFetch()
        self.run = FakeRun(0, scanner_report())
        self.environ = environ()
        self.check: Callable[[Path], bool] = real_check
        self.stderr_lines: list[str] = []

    def deps(self) -> r.RetirementDeps:
        return r.RetirementDeps(
            fetch=self.fetch,
            run=self.run,
            home=self.home,
            now=NOW,
            environ=self.environ,
            check_evidence=self.check,
            repo_root=REPO_ROOT,
            stderr=self.stderr_lines.append,
        )

    def argv(self, *extra: str, certification: bool = True) -> list[str]:
        argv = ["retire-agent-engineers", "verify", "--manifest", str(self.manifest), "--old-env-file", str(self.env_file)]
        if certification:
            argv += ["--certification", str(self.certification)]
        return argv + ["--output", str(self.output), "--json", *extra]

    def main(self, argv: list[str]) -> tuple[int, dict[str, Any], str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv, retirement_deps=self.deps())
        text = out.getvalue()
        return code, (json.loads(text) if text.strip() else {}), err.getvalue()

    def listing(self) -> list[str]:
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*"))


class RetirementCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.h = Harness(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_gate_met(self) -> None:
        code, envelope, _ = self.h.main(self.h.argv("--verbose"))
        self.assertEqual(code, 0, envelope)
        self.assertTrue(COMMON_KEYS <= envelope.keys())
        self.assertTrue(envelope["ok"])
        self.assertTrue(envelope["gate_met"])
        self.assertEqual(envelope["operation"], "retire-agent-engineers")
        self.assertNotIn(str(self.h.output), json.dumps(envelope))
        document = json.loads(self.h.output.read_text(encoding="utf-8"))
        self.assertEqual(r.validate_retirement_evidence(document), [])
        self.assertTrue(real_check(self.h.output))
        self.assertEqual(len(self.h.fetch.calls), 4)
        self.assertEqual(self.h.run.calls[0][2], r.minimal_env(self.h.home))
        self.assertEqual(
            self.h.stderr_lines,
            [
                "probing old and replacement values: ANTHROPIC_API_KEY",
                "probing old and replacement values: GH_LEGACY_TOKEN",
                "running the dependency scan",
                "writing evidence",
            ],
        )
        self.assertEqual(sorted(p.name for p in self.h.out_dir.iterdir()), [self.h.output.name])

    def test_gate_not_met_still_writes_evidence(self) -> None:
        self.h.fetch.answers[old_anthropic()] = (200, None)
        code, envelope, _ = self.h.main(self.h.argv())
        self.assertEqual(code, 1)
        self.assertFalse(envelope["ok"])
        self.assertFalse(envelope["gate_met"])
        document = json.loads(self.h.output.read_text(encoding="utf-8"))
        self.assertIs(document["items"][0]["old_key_rejected"], False)
        self.assertEqual(r.validate_retirement_evidence(document), [])

    def test_active_consumers_block_the_gate(self) -> None:
        self.h.run = FakeRun(3, scanner_report(active=1))
        code, envelope, _ = self.h.main(self.h.argv())
        self.assertEqual(code, 1)
        self.assertEqual([c for c in envelope["checks"] if c["name"] == "dependency-scan"][0]["dependency_tool"], "fail")

    def test_dry_run_makes_no_calls_and_no_writes(self) -> None:
        before = self.h.listing()
        code, envelope, _ = self.h.main(self.h.argv("--dry-run"))
        self.assertEqual(code, 0, envelope)
        self.assertTrue(envelope["dry_run"])
        self.assertFalse(envelope["changed"])
        self.assertEqual(envelope["planned_probes"], 4)
        self.assertEqual(self.h.fetch.calls, [])
        self.assertEqual(self.h.run.calls, [])
        self.assertEqual(self.h.listing(), before)

    def test_without_json_prints_the_envelope(self) -> None:
        argv = [a for a in self.h.argv("--dry-run") if a != "--json"]
        code, envelope, _ = self.h.main(argv)
        self.assertEqual(code, 0)
        self.assertTrue(envelope["dry_run"])

    def refusal(self, argv: list[str]) -> str:
        before = self.h.listing()
        code, envelope, err = self.h.main(argv)
        self.assertEqual(code, 1, envelope)
        self.assertFalse(envelope["ok"])
        self.assertTrue(envelope["error"].startswith(r.REFUSED_PREFIX), envelope["error"])
        self.assertEqual(self.h.listing(), before)
        self.assertEqual(self.h.fetch.calls, [])
        return str(envelope["error"])

    def test_preflight_refusals(self) -> None:
        h = self.h

        def manifest_text(text: str) -> None:
            h.manifest.write_text(text, encoding="utf-8")

        cases: list[tuple[str, Callable[[], list[str]], str]] = [
            ("missing manifest", lambda: (h.manifest.unlink(), h.argv())[1], "cannot read --manifest"),
            ("bad manifest", lambda: (manifest_text("{"), h.argv())[1], "manifest is not valid"),
            ("missing env file", lambda: (h.env_file.unlink(), h.argv())[1], "cannot read --old-env-file"),
            (
                "old missing",
                lambda: (h.env_file.write_text("X=1\n"), h.argv())[1],
                "old value not found in --old-env-file: ANTHROPIC_API_KEY",
            ),
            (
                "replacement missing",
                lambda: (h.environ.pop("GH_LEGACY_TOKEN"), h.argv())[1],
                "replacement not in environment: GH_LEGACY_TOKEN",
            ),
            ("certification missing", lambda: h.argv(certification=False), "--certification is required for runner credentials"),
            ("certification bad", lambda: (h.certification.write_text("{"), h.argv())[1], "--certification is not valid JSON"),
            (
                "output folder",
                lambda: (setattr(h, "output", h.root / "nope" / "x.json"), h.argv())[1],
                "output folder does not exist",
            ),
        ]
        for label, prepare, message in cases:
            with self.subTest(label):
                self.tearDown()
                self.setUp()
                h = self.h
                argv = prepare()
                self.assertIn(message, self.refusal(argv))

    def test_existing_output(self) -> None:
        self.h.output.write_text("{}", encoding="utf-8")
        self.assertIn("output exists", self.refusal(self.h.argv()))

    def test_missing_scanner_is_refused(self) -> None:
        h = self.h
        deps = h.deps()
        fake_root = h.root / "repo"
        (fake_root / "scripts").mkdir(parents=True)
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cli.main(h.argv(), retirement_deps=r.RetirementDeps(**{**deps.__dict__, "repo_root": fake_root}))
        self.assertEqual(code, 1)
        self.assertIn("dependency scanner", json.loads(out.getvalue())["error"])
        (fake_root / "scripts" / "scan_agent_engineers_deps.py").write_text("", encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cli.main(h.argv(), retirement_deps=r.RetirementDeps(**{**deps.__dict__, "repo_root": fake_root}))
        self.assertIn("check_inventories.py is missing", json.loads(out.getvalue())["error"])

    def test_failed_evidence_check_leaves_nothing(self) -> None:
        self.h.check = lambda _path: False
        code, envelope, _ = self.h.main(self.h.argv())
        self.assertEqual(code, 1)
        self.assertIn("evidence failed scripts/check_inventories.py", envelope["error"])
        self.assertEqual(list(self.h.out_dir.iterdir()), [])

    def test_refusal_without_json_goes_to_stderr(self) -> None:
        self.h.manifest.write_text("{", encoding="utf-8")
        argv = [a for a in self.h.argv() if a != "--json"]
        code, envelope, err = self.h.main(argv)
        self.assertEqual(code, 1)
        self.assertEqual(envelope, {})
        self.assertIn("agent-platform retire-agent-engineers: error: " + r.REFUSED_PREFIX + "manifest is not valid", err)

    def test_default_output_name(self) -> None:
        self.assertEqual(r.default_output(NOW), Path("inventories") / "agent-engineers-retirement-2026-12-18.json")

    def test_default_deps(self) -> None:
        deps = r.default_deps()
        self.assertEqual(deps.repo_root, REPO_ROOT)
        self.assertEqual(deps.now.microsecond, 0)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent-engineers-retirement-2026-12-18.json"
            from test_retirement import valid_document

            path.write_text(json.dumps(valid_document(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
            self.assertTrue(deps.check_evidence(path))
            path.write_text('{"a": 1, "a": 2}', encoding="utf-8")
            self.assertFalse(deps.check_evidence(path))
        self.assertFalse(r._check_evidence_with(Path(self.tmp.name))(Path("x.json")))


if __name__ == "__main__":
    unittest.main()
