from __future__ import annotations

import contextlib
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import coverage_gate  # noqa: E402

GIT = shutil.which("git")
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def report(files: dict[str, tuple[list[int], list[int]]], percent: float = 90.0) -> dict[str, object]:
    return {
        "files": {name: {"executed_lines": hit, "missing_lines": miss} for name, (hit, miss) in files.items()},
        "totals": {"percent_covered": percent},
    }


class ParseDiffTests(unittest.TestCase):
    def test_added_and_changed_lines(self) -> None:
        diff = (
            "diff --git a/src/m.py b/src/m.py\n"
            "--- a/src/m.py\n"
            "+++ b/src/m.py\n"
            "@@ -3 +3,2 @@ def f():\n"
            "-    x\n"
            "+    y\n"
            "+    z\n"
            "@@ -10,2 +11 @@\n"
            "+one\n"
            "@@ -20,3 +20,0 @@\n"
            "diff --git a/gone.py b/gone.py\n"
            "--- a/gone.py\n"
            "+++ /dev/null\n"
            "@@ -1,2 +0,0 @@\n"
        )
        self.assertEqual(coverage_gate.parse_diff(diff), {"src/m.py": {3, 4, 11}})

    def test_added_line_that_looks_like_a_header(self) -> None:
        diff = "diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -1,0 +2,2 @@\n+++ x\n+--- y\n@@ -5 +7 @@\n+z\n"
        self.assertEqual(coverage_gate.parse_diff(diff), {"m.py": {2, 3, 7}})

    def test_quoted_path(self) -> None:
        diff = 'diff --git x y\n+++ "b/sp\\tace \\"q\\" \\303\\251.py"\n@@ -0,0 +1 @@\n'
        self.assertEqual(coverage_gate.parse_diff(diff), {'sp\tace "q" é.py': {1}})

    def test_unquote_leaves_plain_and_odd_escapes(self) -> None:
        self.assertEqual(coverage_gate._unquote("plain"), "plain")
        self.assertEqual(coverage_gate._unquote('"a\\zb\\"'), "a\\zb\\")


class DiffCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)

    def test_counts_only_executable_changed_lines(self) -> None:
        data = report(
            {
                "src/m.py": ([1, 2, 3], [4, 5]),
                str(self.root / "scripts" / "s.py"): ([7], [8]),
                "/elsewhere/x.py": ([1], []),
            }
        )
        files = data["files"]
        assert isinstance(files, dict)
        files["bad"] = "x"
        changed = {"src/m.py": {2, 4, 6}, "scripts/s.py": {7, 8, 9}, "README.md": {1}}
        result = coverage_gate.diff_coverage(data, changed, self.root)
        self.assertEqual((result.covered, result.total), (2, 4))
        self.assertEqual(result.percent, 50.0)
        self.assertEqual(result.missing, {"scripts/s.py": [8], "src/m.py": [4]})

    def test_continuation_line_counts_as_its_statement(self) -> None:
        (self.root / "m.py").write_text("x = f(\n    1,\n    2,\n)\nif (\n    x\n):\n    y = 1\n# note\n")
        data = report({"m.py": ([1, 5], [8])})
        changed = {"m.py": {3, 6, 8, 9}}
        result = coverage_gate.diff_coverage(data, changed, self.root)
        self.assertEqual((result.covered, result.total), (2, 3))
        self.assertEqual(result.missing, {"m.py": [8]})

    def test_statement_starts(self) -> None:
        path = self.root / "s.py"
        path.write_text(
            "def f(\n    a,\n):\n    return (\n        a\n    )\nif x: y = (\n  1)\n"
            '@deco(\n    "a"\n    "b",\n)\n@(\n    deco\n)\ndef g(\n    # note\n\n    x,\n):\n'
            '    s = """\n# not a comment\n"""\n'
            "    try:\n        pass\n    except (\n        E\n    ):\n        pass\n"
            "    match x:\n        case 1:\n            pass\n        case (\n            2\n        ):\n            pass\n"
        )
        starts = coverage_gate.statement_starts(path)
        expected = [1, 1, 1, 4, 4, 4, 7, 7]  # def, return, one-line if
        expected += [9, 9, 9, 9, 13, 13, 13]  # decorators, each on its own
        expected += [16, None, None, 16, 16]  # def header with a comment and a blank line
        expected += [21, 21, 21]  # a string whose line looks like a comment
        expected += [24, 25, 26, 26, 26, 29]  # try and a multi-line except
        expected += [30, 31, 32, 33, 33, 33, 36]  # match and a multi-line case
        self.assertEqual([starts.get(n) for n in range(1, 37)], expected)
        path.write_text("x = (\n")
        self.assertEqual(coverage_gate.statement_starts(path), {})
        self.assertEqual(coverage_gate.statement_starts(self.root / "missing.py"), {})

    def test_no_changed_lines_is_full(self) -> None:
        result = coverage_gate.diff_coverage(report({}), {}, self.root)
        self.assertEqual(result.percent, 100.0)

    def test_report_without_files_is_an_error(self) -> None:
        with self.assertRaises(coverage_gate.GateError):
            coverage_gate.diff_coverage({"totals": {}}, {}, self.root)

    def test_total_percent(self) -> None:
        self.assertEqual(coverage_gate.total_percent(report({}, 91.5)), 91.5)
        bad_totals = (True, "90", float("nan"), float("inf"), -1, 100.5, 10**400)
        for bad in ({}, *({"totals": {"percent_covered": value}} for value in bad_totals)):
            with self.assertRaises(coverage_gate.GateError):
                coverage_gate.total_percent(bad)

    def test_floor2_and_ranges(self) -> None:
        self.assertEqual(coverage_gate.floor2(93.4199), 93.41)
        self.assertEqual(coverage_gate.floor2(93.42), 93.42)
        self.assertEqual(coverage_gate._ranges([5, 1, 2, 3, 9, 10]), "1-3, 5, 9-10")
        self.assertEqual(coverage_gate._display("src/m.py"), "src/m.py")
        self.assertEqual(coverage_gate._display("a\nb\x1b.py"), "'a\\nb\\x1b.py'")

    def test_baseline_round_trip_and_errors(self) -> None:
        path = self.root / "b.json"
        coverage_gate.write_baseline(path, 92.5)
        self.assertEqual(json.loads(path.read_text()), {"percent_covered": 92.5})
        self.assertEqual(coverage_gate.read_baseline(path), 92.5)
        for text in ("not json", "[]", '{"percent_covered": "x"}', '{"percent_covered": NaN}', '{"percent_covered": 101}'):
            path.write_text(text)
            with self.assertRaises(coverage_gate.GateError):
                coverage_gate.read_baseline(path)
        with self.assertRaises(coverage_gate.GateError):
            coverage_gate.read_baseline(self.root / "missing.json")


@unittest.skipUnless(GIT, "git not installed")
class GateMainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.env = {**os.environ, **GIT_ENV, "HOME": str(self.root)}
        self.git("init", "-q", "-b", "main")
        (self.root / "src").mkdir()
        (self.root / "src" / "m.py").write_text("a = 1\nb = 2\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "base")
        self.git("checkout", "-q", "-b", "feature")
        (self.root / "src" / "m.py").write_text("a = 1\nb = 2\nc = 3\nd = 4\n")
        self.git("commit", "-q", "-am", "feature")
        coverage_gate.write_baseline(self.root / "coverage-baseline.json", 90.0)
        self.report = self.root / "cov.json"

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True, capture_output=True, timeout=30)

    def run_main(self, data: dict[str, object], *extra: str) -> tuple[int, str, str]:
        self.report.write_text(json.dumps(data))
        out, err = io.StringIO(), io.StringIO()
        old = os.environ.copy()
        os.environ.update(GIT_ENV)
        os.environ["HOME"] = str(self.root)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = coverage_gate.main([str(self.report), "--root", str(self.root), "--base", "main", *extra])
        finally:
            os.environ.clear()
            os.environ.update(old)
        return code, out.getvalue(), err.getvalue()

    def test_covered_change_passes(self) -> None:
        code, out, err = self.run_main(report({"src/m.py": ([1, 2, 3, 4], [])}, 95.0))
        self.assertEqual(code, 0, err)
        self.assertIn("diff coverage 100.00% (2 of 2 changed lines against main, minimum 80%)", out)
        self.assertIn("full-suite coverage 95.00% (baseline 90.00%)", out)

    def test_uncovered_change_fails(self) -> None:
        code, out, err = self.run_main(report({"src/m.py": ([1, 2, 3], [4])}, 95.0))
        self.assertEqual(code, 1)
        self.assertIn("not covered: src/m.py: 4", out)
        self.assertIn("diff coverage 50.00% (1 of 2", err)
        self.assertIn("below the minimum", err)

    def test_untracked_and_uncommitted_lines_count(self) -> None:
        (self.root / "src" / "new.py").write_text("x = 1\ny = 2\n")
        with (self.root / "src" / "m.py").open("a") as handle:
            handle.write("e = 5\n")
        data = report({"src/m.py": ([1, 2, 3, 4, 5], []), "src/new.py": ([], [1, 2])}, 95.0)
        code, out, err = self.run_main(data)
        self.assertEqual(code, 1)
        self.assertIn("3 of 5 changed lines", err)
        self.assertIn("not covered: src/new.py: 1-2", out)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads any file")
    def test_unreadable_untracked_file_is_an_error(self) -> None:
        secret = self.root / "src" / "locked.py"
        secret.write_text("x = 1\n")
        secret.chmod(0)
        self.addCleanup(secret.chmod, 0o600)
        code, _, err = self.run_main(report({}))
        self.assertEqual(code, 2)
        self.assertIn("untracked file src/locked.py cannot be read", err)

    def test_root_below_repository_top(self) -> None:
        (self.root / "src" / "new.py").write_text("x = 1\n")
        coverage_gate.write_baseline(self.root / "src" / "coverage-baseline.json", 90.0)
        self.report.write_text(json.dumps(report({"m.py": ([1, 2, 3], [4]), "new.py": ([1], [])}, 95.0)))
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            code = coverage_gate.main([str(self.report), "--root", str(self.root / "src"), "--base", "main"])
        self.assertEqual(code, 1)
        self.assertIn("not covered: m.py: 4", out.getvalue())

    def test_lower_total_than_baseline_fails(self) -> None:
        code, out, err = self.run_main(report({"src/m.py": ([1, 2, 3, 4], [])}, 89.999))
        self.assertEqual(code, 1)
        self.assertIn("full-suite coverage 89.99% is below the baseline 90.00%", err)

    def test_lowered_baseline_fails(self) -> None:
        self.git("checkout", "-q", "main")
        coverage_gate.write_baseline(self.root / "coverage-baseline.json", 95.0)
        self.git("add", "coverage-baseline.json")
        self.git("commit", "-q", "-m", "baseline")
        self.git("checkout", "-q", "feature")
        self.git("rebase", "-q", "main")
        coverage_gate.write_baseline(self.root / "coverage-baseline.json", 90.0)
        code, out, err = self.run_main(report({"src/m.py": ([1, 2, 3, 4], [])}, 92.0))
        self.assertEqual(code, 1)
        self.assertIn("coverage baseline lowered from 95.00% at the merge base to 90.00%", err)
        self.assertIn("full-suite coverage 92.00% is below the baseline 95.00%", err)

    def test_raised_or_unparsable_committed_baseline(self) -> None:
        self.git("checkout", "-q", "main")
        (self.root / "coverage-baseline.json").write_text("not json")
        self.git("add", "coverage-baseline.json")
        self.git("commit", "-q", "-m", "baseline")
        self.git("checkout", "-q", "feature")
        self.git("rebase", "-q", "main")
        coverage_gate.write_baseline(self.root / "coverage-baseline.json", 90.0)
        code, out, err = self.run_main(report({"src/m.py": ([1, 2, 3, 4], [])}, 92.0))
        self.assertEqual(code, 0, err)
        self.assertIn("full-suite coverage 92.00% (baseline 90.00%)", out)
        for text in ("[]", '{"percent_covered": true}'):
            self.assertIsNone(coverage_gate.base_baseline(self.root, "HEAD", "nope.json"))
            (self.root / "b.json").write_text(text)
            self.git("add", "b.json")
            self.git("commit", "-q", "-m", "b")
            self.assertIsNone(coverage_gate.base_baseline(self.root, "HEAD", "b.json"))

    def test_no_changes_passes(self) -> None:
        self.git("checkout", "-q", "main")
        code, out, err = self.run_main(report({"src/m.py": ([1, 2], [])}, 90.0))
        self.assertEqual(code, 0, err)
        self.assertIn("diff coverage: no changed executable lines against main", out)

    def test_missing_base_is_an_error(self) -> None:
        code, _, err = self.run_main(report({}), "--base", "origin/nope")
        self.assertEqual(code, 2)
        self.assertIn("base 'origin/nope' not found", err)
        self.assertIn("unshallows a shallow clone", err)

    def test_bad_report_is_an_error(self) -> None:
        self.report.write_text("[")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(coverage_gate.main([str(self.report), "--root", str(self.root)]), 2)
        self.assertIn("missing or not JSON", err.getvalue())
        self.report.write_text("[]")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(coverage_gate.main([str(self.report), "--root", str(self.root)]), 2)
        self.assertIn("not a JSON object", err.getvalue())

    def test_update_baseline_only_raises(self) -> None:
        baseline = self.root / "coverage-baseline.json"
        code, out, _ = self.run_main(report({}, 93.456), "--update-baseline")
        self.assertEqual(code, 0)
        self.assertEqual(coverage_gate.read_baseline(baseline), 93.45)
        self.assertIn("raised from 90.00% to 93.45%", out)
        code, out, _ = self.run_main(report({}, 80.0), "--update-baseline")
        self.assertEqual(coverage_gate.read_baseline(baseline), 93.45)
        self.assertIn("stays at 93.45%", out)
        baseline.unlink()
        self.run_main(report({}, 85.0), "--update-baseline")
        self.assertEqual(coverage_gate.read_baseline(baseline), 85.0)

    def test_script_runs_as_subprocess(self) -> None:
        self.report.write_text(json.dumps(report({"src/m.py": ([1, 2, 3, 4], [])}, 95.0)))
        result = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "coverage_gate.py"), str(self.report), "--base", "main"],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("diff coverage 100.00%", result.stdout)


class RepoBaselineTests(unittest.TestCase):
    def test_committed_baseline_is_valid(self) -> None:
        value = coverage_gate.read_baseline(REPO / "coverage-baseline.json")
        self.assertGreaterEqual(value, 80.0)
        self.assertLessEqual(value, 100.0)
        self.assertEqual(value, coverage_gate.floor2(value))


if __name__ == "__main__":
    unittest.main()
