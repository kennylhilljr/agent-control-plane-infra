"""Loaded credential values never leak from `retire-agent-engineers verify`.

Table-driven over adversarial values and every output path: success, gate
failure, dry run, preflight refusals, a fetch that raises with the value, a
scanner whose output holds the value, a malformed env line holding the value
and a certification file holding the value. Stdout, stderr and every file
left in the temporary folder are searched for the raw and JSON-escaped value.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _retirement_fixtures import NOW, FakeRun, certification_document, scanner_report  # noqa: E402
from _support import bearer  # noqa: E402

from agent_platform import cli  # noqa: E402
from agent_platform import retirement as r  # noqa: E402
from agent_platform.inventory import CommandResult  # noqa: E402

NAME = "LEGACY_GITHUB_TOKEN"


def values() -> dict[str, str]:
    return {
        "unicode": "kéy välue" + "Z" * 12,
        "bearer": bearer("W").replace(" ", "_"),
        "short": "abc",
        "name substring": "GITHUB",
        "plain": "PlainOldValue" + "9" * 16,
    }


# Values short enough to collide with fixed output text: preflight refuses
# them, and the only place their text may appear is inside the credential name.
COLLIDING = {"short", "name substring"}


class LeakageTests(unittest.TestCase):
    def run_case(self, old: str, replacement: str, mutate: Callable[[dict[str, Any]], None]) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            out_dir = root / "out"
            out_dir.mkdir()
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps(
                    {"items": [{"name": NAME, "provider": "github", "kind": "integration", "rotated_at": "2026-12-17T09:00:00Z"}]}
                ),
                encoding="utf-8",
            )
            env_file = root / "legacy.env"
            env_file.write_text(f"{NAME}='{old}'\n", encoding="utf-8")
            setup: dict[str, Any] = {
                "fetch": lambda url, headers, timeout: (401 if old in headers["Authorization"] else 200, None),
                "run": FakeRun(0, scanner_report()),
                "environ": {NAME: replacement},
                "argv": ["--json"],
                "root": root,
                "env_file": env_file,
            }
            mutate(setup)
            deps = r.RetirementDeps(
                fetch=setup["fetch"],
                run=setup["run"],
                home=home,
                now=NOW,
                environ=setup["environ"],
                check_evidence=lambda _path: True,
                repo_root=REPO_ROOT,
                stderr=lambda line: print(line, file=sys.stderr),
            )
            argv = ["retire-agent-engineers", "verify", "--manifest", str(manifest), "--old-env-file", str(env_file)]
            argv += ["--output", str(out_dir / "evidence.json"), "--verbose", *setup["argv"]]
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(argv, retirement_deps=deps)
            text = out.getvalue() + err.getvalue()
            for path in out_dir.rglob("*"):
                if path.is_file():
                    text += path.read_text(encoding="utf-8", errors="replace")
            return code, text

    def assert_clean(self, text: str, *secrets: str) -> None:
        for secret in secrets:
            self.assertNotIn(secret, text)
            self.assertNotIn(json.dumps(secret)[1:-1], text)

    def test_every_path(self) -> None:
        def raising_fetch(value: str) -> Callable[..., Any]:
            def fetch(url: str, headers: dict[str, str], timeout: float) -> Any:
                raise RuntimeError(value)

            return fetch

        def leaky_run(value: str) -> Callable[..., CommandResult]:
            inner = FakeRun(0, scanner_report())

            def run(command: tuple[str, ...], timeout: float, env: Any) -> CommandResult:
                inner(command, timeout, env)
                return CommandResult(0, value, value, False)

            return run

        def certification_with(value: str) -> Callable[[dict[str, Any]], None]:
            def mutate(setup: dict[str, Any]) -> None:
                document = certification_document()
                document["runners"]["claude"]["note"] = value
                path = setup["root"] / "cert.json"
                path.write_text(json.dumps(document), encoding="utf-8")
                setup["argv"] = ["--json", "--certification", str(path)]

            return mutate

        for label, old in values().items():
            replacement = "Repl" + old[::-1] + "X"
            paths: dict[str, Callable[[dict[str, Any]], None]] = {
                "success": lambda s: None,
                "gate failure": lambda s: s.update(fetch=lambda *a: (200, None)),
                "dry run": lambda s: s.update(argv=["--json", "--dry-run"]),
                "dry run text": lambda s: s.update(argv=["--dry-run"]),
                "replacement missing": lambda s: s.update(environ={}),
                "fetch raises": lambda s, v=old: s.update(fetch=raising_fetch(v)),
                "scanner output": lambda s, v=old: s.update(run=leaky_run(v)),
                "malformed env": lambda s, v=old: s["env_file"].write_text(f"{NAME}='{v}\n", encoding="utf-8"),
                "certification": certification_with(old),
                "scanner times out": lambda s: s.update(run=FakeRun(timed_out=True)),
            }
            for path_label, mutate in paths.items():
                with self.subTest(value=label, path=path_label):
                    code, text = self.run_case(old, replacement, mutate)
                    if label in COLLIDING:
                        self.assertEqual(code, 1)
                        text = text.replace(NAME, "<name>")
                    self.assert_clean(text, old, replacement)

    def test_quote_in_replacement(self) -> None:
        replacement = 'quote"back\\slash' + "V" * 10
        code, text = self.run_case("OldValue" + "1" * 12, replacement, lambda s: None)
        self.assertEqual(code, 0, text)
        self.assert_clean(text, replacement)

    def test_assert_no_loaded_values_directly(self) -> None:
        for value in values().values():
            with self.subTest(value=value):
                with self.assertRaises(r.RetirementRefused):
                    r.assert_no_loaded_values({"text": "prefix " + value}, [value])
                with self.assertRaises(r.RetirementRefused):
                    r.assert_no_loaded_values({"m" + value: 1}, [value])


if __name__ == "__main__":
    unittest.main()
