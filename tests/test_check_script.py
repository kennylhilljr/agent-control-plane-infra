from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
CHECK_SCRIPT = REPO / "scripts" / "check.sh"

GOOD_TEST = (
    "import unittest\n"
    "\n"
    "import fixmod\n"
    "\n"
    "\n"
    "class FixtureTest(unittest.TestCase):\n"
    "    def test_value(self):\n"
    "        self.assertEqual(fixmod.VALUE, 1)\n"
)

FAILING_TEST = (
    "import unittest\n"
    "\n"
    "\n"
    "class FixtureTest(unittest.TestCase):\n"
    "    def test_value(self):\n"
    "        self.fail('deliberate failure')\n"
)

INVENTORY_BANNER = "==> inventory"
DEV_MODULES = ("coverage", "ruff", "mypy", "cyclonedx_py", "pip_audit")
CHECK_SBOM = REPO / "scripts" / "check_sbom.py"
SBOM_PATH = "build/sbom.cdx.json"
SBOM_ARGV = "cyclonedx_py environment --pyproject pyproject.toml --output-reproducible -o " + SBOM_PATH
FIXTURE_PYPROJECT = (
    "[project]\n"
    'name = "fixture-pkg"\n'
    'version = "0.0.1"\n'
    "\n"
    "[project.optional-dependencies]\n"
    'dev = ["ruff>=0.6", "typing_extensions"]\n'
)


def fixture_sbom(names: tuple[str, ...] = ("fixture-pkg", "ruff", "typing-extensions")) -> str:
    return json.dumps(
        {
            "bomFormat": "CycloneDX",
            "specVersion": "1.6",
            "metadata": {"component": {"name": "fixture-pkg", "type": "application"}},
            "components": [{"name": name, "type": "library"} for name in names],
        }
    )


# A stub package whose import fails, so check.sh sees the module as missing
# whatever the interpreter running this suite has installed.
MISSING_MODULE = "raise ImportError('stubbed out by test_check_script')\n"

# A stub "python3 -m <module>" that records its cwd and argv, then exits with
# the code named in STUB_<MODULE>_EXIT (default 0); "ruff format" uses
# STUB_RUFF_FORMAT_EXIT instead. The coverage stub's "run"
# subcommand really runs the module after "-m", so the fixture tests execute,
# its "json" subcommand writes STUB_COVERAGE_JSON to the "-o" file when set,
# and only its "report" subcommand uses STUB_COVERAGE_EXIT. The cyclonedx_py
# stub writes STUB_SBOM_CONTENT to the "-o" path unless STUB_SBOM_SKIP is set.
STUB_MAIN = (
    "import os, runpy, sys\n"
    "name = __package__\n"
    "with open(os.environ['SHIM_RECORD'], 'a') as handle:\n"
    "    handle.write(os.getcwd() + '\\n' + ' '.join([name, *sys.argv[1:]]) + '\\n')\n"
    "args = sys.argv[1:]\n"
    "if name == 'coverage' and args[:1] == ['run']:\n"
    "    target = args[args.index('-m') + 1:]\n"
    "    sys.argv = target\n"
    "    runpy.run_module(target[0], run_name='__main__', alter_sys=True)\n"
    "    raise SystemExit(0)\n"
    "if name == 'coverage' and args[:1] == ['json'] and os.environ.get('STUB_COVERAGE_JSON'):\n"
    "    with open(args[args.index('-o') + 1], 'w') as out:\n"
    "        out.write(os.environ['STUB_COVERAGE_JSON'])\n"
    "if name == 'coverage' and args[:1] != ['report']:\n"
    "    raise SystemExit(0)\n"
    "if name == 'ruff' and args[:1] == ['format']:\n"
    "    raise SystemExit(int(os.environ.get('STUB_RUFF_FORMAT_EXIT', '0')))\n"
    "if name == 'cyclonedx_py' and not os.environ.get('STUB_SBOM_SKIP'):\n"
    "    with open(args[args.index('-o') + 1], 'w') as handle:\n"
    "        handle.write(os.environ.get('STUB_SBOM_CONTENT', ''))\n"
    "raise SystemExit(int(os.environ.get('STUB_' + name.upper() + '_EXIT', '0')))\n"
)
INVENTORY_SKIP = "scripts/check_inventories.py not present; skipping"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _write_exec(path: pathlib.Path, content: str) -> None:
    path.write_text(content)
    os.chmod(path, 0o755)


@unittest.skipUnless(
    os.path.exists("/bin/sh") and os.path.exists("/usr/bin/dirname"),
    "requires /bin/sh and /usr/bin/dirname",
)
class CheckScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = pathlib.Path(self._tmp.name)
        self.fixture = root / "repo"
        self.tools = root / "tools"
        self.home = root / "home"
        self.tmpdir = root / "tmp"
        self.record = root / "record.txt"
        self.modules = root / "modules"
        for directory in (
            self.fixture / "scripts",
            self.fixture / "bin",
            self.fixture / "src" / "fixmod",
            self.fixture / "tests",
            self.tools,
            *(self.modules / name for name in DEV_MODULES),
            self.home,
            self.tmpdir,
        ):
            directory.mkdir(parents=True)

        shutil.copyfile(CHECK_SCRIPT, self.fixture / "scripts" / "check.sh")
        os.chmod(self.fixture / "scripts" / "check.sh", 0o755)
        _write_exec(self.fixture / "bin" / "agent-platform", "#!/bin/sh\nexit 0\n")
        (self.fixture / "src" / "fixmod" / "__init__.py").write_text("VALUE = 1\n")
        (self.fixture / "tests" / "__init__.py").write_text("")
        (self.fixture / "tests" / "test_fixture.py").write_text(GOOD_TEST)
        (self.fixture / ".gitignore").write_text("__pycache__/\n*.pyc\nbuild/\n")
        shutil.copyfile(CHECK_SBOM, self.fixture / "scripts" / "check_sbom.py")
        (self.fixture / "pyproject.toml").write_text(FIXTURE_PYPROJECT)

        os.symlink(sys.executable, self.tools / "python3")
        for name in DEV_MODULES:
            (self.modules / name / "__init__.py").write_text(MISSING_MODULE)

    def install_module(self, name: str) -> None:
        (self.modules / name / "__init__.py").write_text("")
        (self.modules / name / "__main__.py").write_text(STUB_MAIN)

    def add_shim(self, name: str, exit_code: int = 0, record: bool = False) -> None:
        lines = ["#!/bin/sh"]
        if record:
            lines.append('printf \'%s\\n%s\\n\' "$PWD" "$*" >> "$SHIM_RECORD"')
        lines.append("exit %d" % exit_code)
        _write_exec(self.tools / name, "\n".join(lines) + "\n")

    def run_check(
        self,
        extra_env: dict[str, str] | None = None,
        cwd: pathlib.Path | None = None,
        script: str = "scripts/check.sh",
        path: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": path or os.pathsep.join([str(self.tools), "/usr/bin", "/bin"]),
            "HOME": str(self.home),
            "TMPDIR": str(self.tmpdir),
            "SHIM_RECORD": str(self.record),
            "STUB_SBOM_CONTENT": fixture_sbom(),
            "PYTHONPATH": str(self.modules),
            # Most cases exercise other stages; the dev tool cases below
            # clear this or install stub modules.
            "ALLOW_NO_DEV_TOOLS": "1",
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["/bin/sh", script],
            cwd=cwd or self.fixture,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def record_entries(self) -> list[tuple[str, str]]:
        lines = self.record.read_text().splitlines()
        return [(lines[i], lines[i + 1]) for i in range(0, len(lines), 2)]

    def assert_in_order(self, text: str, needles: list[str]) -> None:
        positions = []
        for needle in needles:
            self.assertIn(needle, text)
            positions.append(text.index(needle))
        self.assertEqual(positions, sorted(positions), text)

    def test_script_mode_and_shebang(self) -> None:
        self.assertEqual(CHECK_SCRIPT.stat().st_mode & 0o777, 0o755)
        self.assertEqual(CHECK_SCRIPT.read_text().splitlines()[0], "#!/bin/sh")

    def test_script_sh_n_passes(self) -> None:
        result = subprocess.run(["/bin/sh", "-n", str(CHECK_SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("shellcheck"), "shellcheck not installed")
    def test_real_shellcheck_accepts_repo_scripts(self) -> None:
        # The shims below cannot catch real shellcheck findings such as SC1007.
        for argv in (
            ["shellcheck", "--exclude=SC1007", "bin/agent-platform"],
            ["shellcheck", "scripts/check.sh"],
        ):
            result = subprocess.run(argv, cwd=REPO, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_clean_fixture_passes(self) -> None:
        self.add_shim("gitleaks")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_in_order(
            result.stdout,
            ["==> unit tests", "==> shell syntax", INVENTORY_SKIP, "==> secret scan"],
        )

    def test_missing_pythonpath_would_fail(self) -> None:
        self.add_shim("gitleaks")
        shutil.rmtree(self.fixture / "src" / "fixmod")
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unit tests", result.stderr)

    def test_failing_unit_test_stops_before_later_stages(self) -> None:
        self.add_shim("gitleaks")
        (self.fixture / "tests" / "test_fixture.py").write_text(FAILING_TEST)
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unit tests", result.stderr)
        self.assertNotIn("==> shell syntax", result.stdout)
        self.assertNotIn("==> secret scan", result.stdout)

    def test_same_size_edit_is_not_masked_by_stale_bytecode(self) -> None:
        self.add_shim("gitleaks")
        test_file = self.fixture / "tests" / "test_fixture.py"
        self.assertEqual(self.run_check().returncode, 0)
        stat = test_file.stat()
        test_file.write_text(GOOD_TEST.replace("VALUE, 1", "VALUE, 2"))
        os.utime(test_file, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unit tests", result.stderr)

    def test_malformed_bin_agent_platform_fails(self) -> None:
        self.add_shim("gitleaks")
        with (self.fixture / "bin" / "agent-platform").open("a") as handle:
            handle.write("if then fi\n")
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("shell syntax", result.stderr)
        self.assertNotIn(INVENTORY_BANNER, result.stdout)
        self.assertNotIn("==> secret scan", result.stdout)

    def test_malformed_scripts_sh_fails(self) -> None:
        self.add_shim("gitleaks")
        (self.fixture / "scripts" / "broken.sh").write_text("if then\n")
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("shell syntax", result.stderr)
        self.assertNotIn("==> secret scan", result.stdout)

    def test_shellcheck_absent_skipped(self) -> None:
        # Runners such as GitHub's Ubuntu image ship shellcheck in /usr/bin,
        # so PATH holds only the fixture tools dir with the binaries check.sh
        # needs linked in.
        self.add_shim("gitleaks")
        for name in ("sh", "dirname"):
            found = shutil.which(name, path="/usr/bin:/bin")
            self.assertIsNotNone(found, name)
            assert found is not None
            os.symlink(found, self.tools / name)
        result = self.run_check(path=str(self.tools))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("shellcheck not installed", result.stdout)

    def test_shellcheck_covers_wrapper_and_every_script(self) -> None:
        self.add_shim("gitleaks")
        self.add_shim("shellcheck", record=True)
        _write_exec(self.fixture / "scripts" / "alpha.sh", "#!/bin/sh\n:\n")
        _write_exec(self.fixture / "scripts" / "beta.sh", "#!/bin/sh\n:\n")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        argv_lines = [argv for _, argv in self.record_entries()]
        for suffix in ("bin/agent-platform", "scripts/alpha.sh", "scripts/beta.sh"):
            self.assertTrue(
                any(line.endswith(suffix) for line in argv_lines),
                "%s not checked: %r" % (suffix, argv_lines),
            )

    def test_shellcheck_failure_stops_before_secret_scan(self) -> None:
        self.add_shim("gitleaks")
        self.add_shim("shellcheck", exit_code=1)
        _write_exec(self.fixture / "scripts" / "sample.sh", "#!/bin/sh\n:\n")
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("shell syntax", result.stderr)
        self.assertNotIn("==> secret scan", result.stdout)

    def test_inventory_validator_absent_skipped(self) -> None:
        self.add_shim("gitleaks")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("scripts/check_inventories.py not present", result.stdout)

    def test_inventory_validator_present_and_passing_allows_secret_scan(self) -> None:
        self.add_shim("gitleaks")
        _write_exec(
            self.fixture / "scripts" / "check_inventories.py",
            "#!/usr/bin/env python3\nraise SystemExit(0)\n",
        )
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_in_order(result.stdout, [INVENTORY_BANNER, "==> secret scan"])

    def test_inventory_validator_present_and_failing_stops(self) -> None:
        self.add_shim("gitleaks")
        _write_exec(
            self.fixture / "scripts" / "check_inventories.py",
            "#!/usr/bin/env python3\nraise SystemExit(2)\n",
        )
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("inventory", result.stderr)
        self.assertNotIn("==> secret scan", result.stdout)

    def test_gitleaks_exact_args_and_cwd(self) -> None:
        self.add_shim("gitleaks", record=True)
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        entries = self.record_entries()
        self.assertEqual(len(entries), 1, entries)
        cwd, argv = entries[0]
        self.assertEqual(argv.rstrip(), "dir . --no-banner --redact --exit-code 1")
        self.assertEqual(cwd, str(self.fixture.resolve()))

    def test_gitleaks_failure_fails(self) -> None:
        self.add_shim("gitleaks", exit_code=1)
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("==> secret scan", result.stdout)
        self.assertIn("secret scan", result.stderr)

    def test_missing_gitleaks_without_opt_in_fails(self) -> None:
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gitleaks", result.stderr)
        self.assertIn("ALLOW_NO_GITLEAKS", result.stderr)

    def test_missing_gitleaks_with_opt_in_passes(self) -> None:
        result = self.run_check({"ALLOW_NO_GITLEAKS": "1"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("skipped by ALLOW_NO_GITLEAKS=1", result.stdout)

    def test_dev_tool_opt_in_does_not_suppress_installed_failure(self) -> None:
        self.add_shim("gitleaks")
        self.install_module("coverage")
        self.install_module("ruff")
        result = self.run_check({"STUB_RUFF_EXIT": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lint failed", result.stderr)

    def test_opt_in_does_not_suppress_installed_failure(self) -> None:
        self.add_shim("gitleaks", exit_code=1)
        result = self.run_check({"ALLOW_NO_GITLEAKS": "1"})
        self.assertNotEqual(result.returncode, 0)

    def test_missing_dev_tools_are_skipped_with_opt_in(self) -> None:
        self.add_shim("gitleaks")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_in_order(
            result.stdout,
            [
                "==> unit tests",
                "==> coverage",
                "coverage not installed; skipped by ALLOW_NO_DEV_TOOLS=1",
                "==> lint",
                "ruff not installed; skipped by ALLOW_NO_DEV_TOOLS=1",
                "==> format\nruff not installed; skipped by ALLOW_NO_DEV_TOOLS=1",
                "==> type check",
                "mypy not installed; skipped by ALLOW_NO_DEV_TOOLS=1",
                "==> sbom",
                "cyclonedx_py not installed; skipped by ALLOW_NO_DEV_TOOLS=1",
                "==> dependency audit",
                "pip_audit not installed; skipped by ALLOW_NO_DEV_TOOLS=1",
                "==> shell syntax",
            ],
        )

    def test_missing_dev_tool_fails_without_opt_in(self) -> None:
        self.add_shim("gitleaks")
        self.install_module("coverage")
        self.install_module("mypy")
        result = self.run_check({"ALLOW_NO_DEV_TOOLS": ""})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lint failed", result.stderr)
        self.assertIn("ruff", result.stderr)
        self.assertIn("ALLOW_NO_DEV_TOOLS=1", result.stderr)
        self.assertNotIn("==> type check", result.stdout)
        self.assertNotIn("==> secret scan", result.stdout)

    def test_dev_tools_run_in_order_with_expected_arguments(self) -> None:
        self.add_shim("gitleaks", record=True)
        for name in DEV_MODULES:
            self.install_module(name)
        result = self.run_check({"ALLOW_NO_DEV_TOOLS": ""})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Ran 1 test", result.stderr)
        entries = self.record_entries()
        root = str(self.fixture.resolve())
        self.assertEqual({cwd for cwd, _ in entries}, {root})
        self.assertEqual(
            [argv.rstrip() for _, argv in entries],
            [
                "coverage erase",
                "coverage run --parallel-mode -m unittest discover -s tests",
                "coverage combine -q",
                "coverage report",
                "ruff check .",
                "ruff format --check .",
                "mypy",
                SBOM_ARGV,
                "pip_audit --skip-editable",
                "dir . --no-banner --redact --exit-code 1",
            ],
        )

    def test_failing_unit_test_under_coverage_stops(self) -> None:
        self.add_shim("gitleaks")
        self.install_module("coverage")
        (self.fixture / "tests" / "test_fixture.py").write_text(FAILING_TEST)
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unit tests failed", result.stderr)
        self.assertNotIn("==> coverage", result.stdout)

    def test_dev_tool_failures_stop_later_stages(self) -> None:
        cases = (
            ("coverage", "STUB_COVERAGE_EXIT", "coverage failed", "==> lint"),
            ("ruff", "STUB_RUFF_EXIT", "lint failed", "==> format"),
            ("ruff", "STUB_RUFF_FORMAT_EXIT", "format failed", "==> type check"),
            ("mypy", "STUB_MYPY_EXIT", "type check failed", "==> sbom"),
            ("cyclonedx_py", "STUB_CYCLONEDX_PY_EXIT", "sbom failed", "==> dependency audit"),
            ("pip_audit", "STUB_PIP_AUDIT_EXIT", "dependency audit failed", "==> shell syntax"),
        )
        self.add_shim("gitleaks")
        for name in DEV_MODULES:
            self.install_module(name)
        for name, variable, message, later in cases:
            with self.subTest(tool=name, variable=variable):
                result = self.run_check({variable: "1"})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertNotIn(later, result.stdout)

    def test_missing_ruff_fails_format_stage_when_lint_is_skipped(self) -> None:
        # Both ruff stages use missing_tool, so neither silently passes.
        self.add_shim("gitleaks")
        self.install_module("coverage")
        script = self.fixture / "scripts" / "check.sh"
        text = script.read_text()
        self.assertIn("missing_tool ruff lint", text)
        self.assertIn("missing_tool ruff format", text)
        script.write_text(text.replace("missing_tool ruff lint", "echo 'lint skipped by test'"))
        result = self.run_check({"ALLOW_NO_DEV_TOOLS": ""})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("format failed", result.stderr)
        self.assertIn("ALLOW_NO_DEV_TOOLS=1", result.stderr)
        self.assertNotIn("==> type check", result.stdout)

    @unittest.skipUnless(importlib.util.find_spec("ruff"), "ruff not installed")
    def test_real_ruff_format_rejects_unformatted_file(self) -> None:
        # Use the real ruff of this interpreter: drop its stub and put its
        # site-packages after the stubs (the python3 symlink does not see a
        # virtual environment's packages). The other dev tools stay missing.
        self.add_shim("gitleaks")
        shutil.rmtree(self.modules / "ruff")
        # copyfile drops the mode, and real ruff flags a shebang on a
        # non-executable file.
        os.chmod(self.fixture / "scripts" / "check_sbom.py", 0o755)
        # The repository's ruff settings, so the copied scripts lint clean.
        ruff_settings = (REPO / "pyproject.toml").read_text().split("[tool.ruff]", 1)[1].split("[tool.mypy]", 1)[0]
        with (self.fixture / "pyproject.toml").open("a") as handle:
            handle.write("\n[tool.ruff]" + ruff_settings)
        spec = importlib.util.find_spec("ruff")
        assert spec is not None and spec.submodule_search_locations is not None
        site = str(pathlib.Path(list(spec.submodule_search_locations)[0]).parent)
        env = {"PYTHONPATH": os.pathsep.join([str(self.modules), site])}
        result = self.run_check(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("ruff not installed", result.stdout)
        self.assert_in_order(result.stdout, ["==> lint", "==> format", "==> type check"])

        (self.fixture / "src" / "fixmod" / "extra.py").write_text("x  =  {'a':1}\n")
        result = self.run_check(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("format failed", result.stderr)
        self.assertIn("extra.py", result.stdout + result.stderr)
        self.assertNotIn("==> type check", result.stdout)

    def test_sbom_is_written_and_validated(self) -> None:
        self.add_shim("gitleaks")
        self.install_module("cyclonedx_py")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_in_order(result.stdout, ["==> type check", "==> sbom", "sbom check: CycloneDX SBOM", "==> shell syntax"])
        self.assertEqual(json.loads((self.fixture / SBOM_PATH).read_text())["bomFormat"], "CycloneDX")

    def test_invalid_sbom_stops_before_later_stages(self) -> None:
        cases = (
            ("not JSON", "{"),
            ("missing extra", fixture_sbom(("fixture-pkg", "ruff"))),
            ("missing package", fixture_sbom(("ruff", "typing-extensions"))),
        )
        self.add_shim("gitleaks")
        self.install_module("cyclonedx_py")
        for label, content in cases:
            with self.subTest(case=label):
                result = self.run_check({"STUB_SBOM_CONTENT": content})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("sbom failed", result.stderr)
                self.assertNotIn("==> shell syntax", result.stdout)

    def test_stale_sbom_is_not_reused(self) -> None:
        self.add_shim("gitleaks")
        self.install_module("cyclonedx_py")
        (self.fixture / "build").mkdir()
        (self.fixture / SBOM_PATH).write_text(fixture_sbom())
        result = self.run_check({"STUB_SBOM_SKIP": "1"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sbom failed", result.stderr)
        self.assertFalse((self.fixture / SBOM_PATH).exists())

    def test_missing_sbom_tool_fails_without_opt_in(self) -> None:
        self.add_shim("gitleaks")
        for name in ("coverage", "ruff", "mypy"):
            self.install_module(name)
        result = self.run_check({"ALLOW_NO_DEV_TOOLS": ""})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sbom failed", result.stderr)
        self.assertIn("cyclonedx_py", result.stderr)
        self.assertNotIn("==> shell syntax", result.stdout)

    def test_dependency_audit_vulnerability_fails(self) -> None:
        self.add_shim("gitleaks")
        for name in DEV_MODULES:
            self.install_module(name)
        (self.modules / "pip_audit" / "__main__.py").write_text(
            "print('Found 1 known vulnerability in 1 package')\n"
            "print('Name    Version ID           Fix Versions')\n"
            "print('example 1.0     PYSEC-0000-0 2.0')\n"
            "raise SystemExit(1)\n"
        )
        result = self.run_check({"ALLOW_NO_DEV_TOOLS": ""})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("==> dependency audit", result.stdout)
        self.assertIn("PYSEC-0000-0", result.stdout)
        self.assertIn("dependency audit failed", result.stderr)
        self.assertNotIn("==> shell syntax", result.stdout)
        self.assertNotIn("==> secret scan", result.stdout)

    def test_missing_pip_audit_fails_without_opt_in(self) -> None:
        self.add_shim("gitleaks")
        for name in ("coverage", "ruff", "mypy", "cyclonedx_py"):
            self.install_module(name)
        result = self.run_check({"ALLOW_NO_DEV_TOOLS": ""})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dependency audit failed", result.stderr)
        self.assertIn("pip_audit", result.stderr)
        self.assertIn("ALLOW_NO_DEV_TOOLS=1", result.stderr)
        self.assertNotIn("==> shell syntax", result.stdout)

    def test_repository_dev_extra_lists_audit_tooling(self) -> None:
        with (REPO / "pyproject.toml").open("rb") as handle:
            data = tomllib.load(handle)
        dev = data["project"]["optional-dependencies"]["dev"]
        self.assertTrue(any(entry.startswith("pip-audit") for entry in dev), dev)
        # pip and setuptools, so installing the extra upgrades the copies a
        # Python install ships, which the audit would otherwise flag.
        for prefix in ("pip>=", "setuptools>="):
            self.assertTrue(any(entry.startswith(prefix) for entry in dev), (prefix, dev))

    def test_repo_gitignore_covers_sbom_output(self) -> None:
        # The SBOM names the local checkout path, so it must never be committed.
        lines = (REPO / ".gitignore").read_text().splitlines()
        self.assertIn("build/", lines)
        self.assertNotIn("!" + SBOM_PATH, lines)

    def add_coverage_gate(self, percent: float = 95.0, baseline: float = 90.0) -> dict[str, str]:
        shutil.copyfile(REPO / "scripts" / "coverage_gate.py", self.fixture / "scripts" / "coverage_gate.py")
        (self.fixture / "coverage-baseline.json").write_text('{"percent_covered": %s}\n' % baseline)
        env = {**GIT_ENV, "HOME": str(self.home), "PATH": os.environ.get("PATH", os.defpath)}
        # check.sh runs with a minimal PATH; give it the same git this suite
        # found (a /usr/bin/git shim may not run under another architecture).
        git = shutil.which("git")
        assert git is not None
        os.symlink(git, self.tools / "git")
        for argv in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "base"]):
            subprocess.run(["git", *argv], cwd=self.fixture, env=env, check=True, capture_output=True, timeout=30)
        self.install_module("coverage")
        report = {"files": {}, "totals": {"percent_covered": percent}}
        return {"STUB_COVERAGE_JSON": json.dumps(report), "DIFF_COVERAGE_BASE": "HEAD"}

    def test_coverage_gate_absent_skipped(self) -> None:
        self.add_shim("gitleaks")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("scripts/coverage_gate.py not present; skipping", result.stdout)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_coverage_gate_runs_after_coverage_report(self) -> None:
        self.add_shim("gitleaks")
        env = self.add_coverage_gate()
        result = self.run_check(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_in_order(
            result.stdout,
            [
                "==> coverage",
                "==> coverage gates",
                "full-suite coverage 95.00% (baseline 90.00%)",
                "diff coverage: no changed executable lines against HEAD",
                "==> lint",
            ],
        )
        argv = [line.rstrip() for _, line in self.record_entries()]
        json_calls = [line for line in argv if line.startswith("coverage json")]
        self.assertEqual(len(json_calls), 1, argv)
        self.assertRegex(json_calls[0], r"^coverage json -q -o \S+coverage-gate\.\w+$")
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_coverage_gate_failure_stops_later_stages(self) -> None:
        self.add_shim("gitleaks")
        env = self.add_coverage_gate(percent=89.0)
        result = self.run_check(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("below the baseline 90.00%", result.stderr)
        self.assertIn("coverage gates failed", result.stderr)
        self.assertNotIn("==> lint", result.stdout)
        self.assertEqual(list(self.tmpdir.iterdir()), [])

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_coverage_gate_missing_base_fails(self) -> None:
        self.add_shim("gitleaks")
        env = self.add_coverage_gate()
        env["DIFF_COVERAGE_BASE"] = "origin/main"
        result = self.run_check(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("base 'origin/main' not found", result.stderr)
        self.assertIn("coverage gates failed", result.stderr)

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_coverage_gate_unshallows_a_shallow_clone(self) -> None:
        self.add_shim("gitleaks")
        env = self.add_coverage_gate()
        env["DIFF_COVERAGE_BASE"] = "origin/main"
        git_env = {**GIT_ENV, "HOME": str(self.home), "PATH": os.environ.get("PATH", os.defpath)}
        upstream = self.fixture.parent / "upstream.git"

        def git(*argv: str) -> str:
            done = subprocess.run(
                ["git", *argv], cwd=self.fixture, env=git_env, check=True, capture_output=True, text=True, timeout=30
            )
            return done.stdout.strip()

        git("init", "-q", "--bare", str(upstream))
        git("push", "-q", str(upstream), "HEAD:refs/heads/main")
        git("commit", "-q", "--allow-empty", "-m", "change")
        git("push", "-q", str(upstream), "HEAD:refs/heads/pr")
        # A real depth-1 clone of the pull request branch, like actions/checkout.
        clone = self.fixture.parent / "clone"
        subprocess.run(
            ["git", "clone", "-q", "--depth", "1", "--branch", "pr", upstream.as_uri(), str(clone)],
            env=git_env,
            check=True,
            capture_output=True,
            timeout=30,
        )
        shutil.rmtree(self.fixture / ".git")
        shutil.move(str(clone / ".git"), str(self.fixture / ".git"))
        self.assertEqual(git("rev-parse", "--is-shallow-repository"), "true")
        result = self.run_check(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_in_order(
            result.stdout,
            [
                "==> coverage gates",
                "shallow clone; fetching the history of main from origin",
                "diff coverage: no changed executable lines against origin/main",
                "==> lint",
            ],
        )
        self.assertEqual(git("rev-parse", "--is-shallow-repository"), "false")

    @unittest.skipUnless(shutil.which("git"), "git not installed")
    def test_coverage_gate_shallow_clone_with_base_does_not_fetch(self) -> None:
        self.add_shim("gitleaks")
        env = self.add_coverage_gate()
        git_env = {**GIT_ENV, "HOME": str(self.home), "PATH": os.environ.get("PATH", os.defpath)}
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=self.fixture,
            env=git_env,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout
        # Shallow, with no origin remote: a fetch would fail.
        (self.fixture / ".git" / "shallow").write_text(head)
        result = self.run_check(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("shallow clone; fetching", result.stdout)
        self.assertIn("diff coverage: no changed executable lines against HEAD", result.stdout)

    def test_coverage_gate_skipped_without_coverage_module(self) -> None:
        self.add_shim("gitleaks")
        shutil.copyfile(REPO / "scripts" / "coverage_gate.py", self.fixture / "scripts" / "coverage_gate.py")
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("==> coverage gates\ncoverage not installed; skipped by ALLOW_NO_DEV_TOOLS=1\n==> lint", result.stdout)

    def test_runs_from_non_root_cwd(self) -> None:
        self.add_shim("gitleaks")
        result = self.run_check(
            cwd=self.fixture / "bin",
            script=str(self.fixture / "scripts" / "check.sh"),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
