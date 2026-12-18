from __future__ import annotations

import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
CHECKER = REPO_ROOT / "scripts" / "check_sbom.py"

_spec = importlib.util.spec_from_file_location("check_sbom", CHECKER)
assert _spec is not None and _spec.loader is not None
check_sbom = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_sbom)

PYPROJECT = (
    "[project]\n"
    'name = "demo_pkg"\n'
    'version = "1.0"\n'
    "\n"
    "[project.optional-dependencies]\n"
    'test = ["pytest>=8"]\n'
    'dev = ["pytest>=8", "PyYAML[extra]>=6; python_version >= \'3.11\'", "typing.extensions"]\n'
)


def sbom(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "metadata": {"component": {"name": "demo-pkg"}},
        "components": [
            {"name": "Demo.Pkg"},
            {"name": "pytest"},
            {"name": "pyyaml"},
            {"name": "typing_extensions"},
        ],
    }
    document.update(overrides)
    return document


class CheckSbomTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.pyproject = self.root / "pyproject.toml"
        self.pyproject.write_text(PYPROJECT)
        self.sbom = self.root / "sbom.cdx.json"

    def run_main(self, content: str | bytes | None = None) -> tuple[int, str, str]:
        if isinstance(content, bytes):
            self.sbom.write_bytes(content)
        elif content is not None:
            self.sbom.write_text(content)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = check_sbom.main([str(self.sbom), "--pyproject", str(self.pyproject)])
        return code, out.getvalue(), err.getvalue()

    def test_valid_sbom_passes_with_normalized_names(self) -> None:
        code, out, err = self.run_main(json.dumps(sbom()))
        self.assertEqual(code, 0, err)
        self.assertIn("lists demo_pkg and 3 extra requirements", out)
        self.assertEqual(err, "")

    def test_expected_names_reads_project_and_every_extra_once(self) -> None:
        self.assertEqual(
            check_sbom.expected_names(self.pyproject),
            ("demo_pkg", ["pytest", "PyYAML", "typing.extensions"]),
        )

    def test_repository_pyproject_lists_sbom_tool_in_dev_extra(self) -> None:
        project, extras = check_sbom.expected_names(REPO_ROOT / "pyproject.toml")
        self.assertEqual(project, "agent-control-plane-infra")
        self.assertIn("cyclonedx-bom", extras)

    def test_rejections(self) -> None:
        components = sbom()["components"]
        cases: list[tuple[str, str | bytes | None, str]] = [
            ("missing file", None, "cannot read the SBOM file"),
            ("not utf-8", b"\xff\xfe", "not UTF-8"),
            ("not json", "{", "not valid JSON"),
            ("nan", '{"bomFormat": NaN}', "not valid JSON"),
            ("duplicate", '{"bomFormat": "CycloneDX", "bomFormat": "SPDX"}', "duplicate object member"),
            ("array", "[]", "not a JSON object"),
            ("format", json.dumps(sbom(bomFormat="SPDX")), "bomFormat"),
            ("spec", json.dumps(sbom(specVersion=1.6)), "specVersion"),
            ("no metadata", json.dumps(sbom(metadata=[])), "no metadata.component name"),
            ("other root", json.dumps(sbom(metadata={"component": {"name": "other"}})), "metadata.component is not demo_pkg"),
            ("no components", json.dumps(sbom(components={})), "no components list"),
            ("no package", json.dumps(sbom(components=components[1:])), "do not list demo_pkg"),
            ("no extra", json.dumps(sbom(components=[*components[:2], "pyyaml", {"name": 3}])), "do not list PyYAML"),
        ]
        for label, content, message in cases:
            with self.subTest(case=label):
                self.sbom.unlink(missing_ok=True)
                code, out, err = self.run_main(content)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
                self.assertEqual(out, "")

    def test_values_are_not_echoed(self) -> None:
        marker = "sk-" + "Q" * 40
        code, _, err = self.run_main('{"bomFormat": "%s", "x": ' % marker)
        self.assertEqual(code, 1)
        self.assertNotIn(marker, err)

    def test_bad_pyproject_fails(self) -> None:
        cases = (
            ("missing", None, "cannot read pyproject.toml"),
            ("not toml", "[project", "cannot read pyproject.toml"),
            ("no name", "[project]\nversion = '1'\n", "no [project] name"),
            ("extras not table", "[project]\nname = 'a'\noptional-dependencies = 1\n", "not a table"),
            ("extra not list", "[project]\nname = 'a'\n[project.optional-dependencies]\ndev = 'x'\n", "not a list"),
            ("bad requirement", "[project]\nname = 'a'\n[project.optional-dependencies]\ndev = ['>=1']\n", "unparseable"),
        )
        self.sbom.write_text(json.dumps(sbom()))
        for label, content, message in cases:
            with self.subTest(case=label):
                if content is None:
                    self.pyproject.unlink(missing_ok=True)
                else:
                    self.pyproject.write_text(content)
                code, _, err = self.run_main()
                self.assertEqual(code, 1)
                self.assertIn(message, err)

    def test_runs_as_script(self) -> None:
        self.sbom.write_text(json.dumps(sbom()))
        result = subprocess.run(
            [sys.executable, str(CHECKER), str(self.sbom), "--pyproject", str(self.pyproject)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("CycloneDX SBOM lists demo_pkg", result.stdout)


if __name__ == "__main__":
    unittest.main()
