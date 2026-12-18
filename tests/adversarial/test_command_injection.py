"""run_command passes injection-shaped arguments through verbatim, never to a shell.

Each argument would create a marker file if a shell interpreted it. The child
is the current Python interpreter echoing its argv, so the test needs no
external tool and never touches the network.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agent_platform import inventory
from agent_platform.inventory import run_command

REPO_ROOT = Path(__file__).resolve().parents[2]
ECHO_ARGV = "import json, sys; print(json.dumps(sys.argv[1:]))"


def payloads(marker: Path) -> dict[str, str]:
    m = str(marker)
    return {
        "semicolon": f"x; touch {m}",
        "and": f"x && touch {m}",
        "or": f"x || touch {m}",
        "pipe": f"x | touch {m}",
        "background": f"x & touch {m}",
        "command-substitution": f"$(touch {m})",
        "backticks": f"`touch {m}`",
        "newline": f"x\ntouch {m}",
        "carriage-return": f"x\rtouch {m}",
        "redirect": f"> {m}",
        "append-redirect": f">> {m}",
        "process-substitution": f"<(touch {m})",
        "variable-expansion": "${HOME}$PATH$IFS",
        "ifs-split": f"x${{IFS}}touch${{IFS}}{m}",
        "glob": "*",
        "brace-expansion": "{a,b}",
        "tilde": "~",
        "quotes": f"'\"; touch {m}; echo \"'",
        "option-injection": "--version",
        "leading-dash-exec": f"-c=touch {m}",
        "unicode": "caf\u00e9 \u202e; touch",
        "empty": "",
        "whitespace": "   ",
    }


class CommandInjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.marker = self.tmp / "PWNED"

    def test_arguments_reach_the_child_verbatim(self) -> None:
        for name, payload in payloads(self.marker).items():
            with self.subTest(payload=name):
                result = run_command((sys.executable, "-c", ECHO_ARGV, payload), timeout=30)
                self.assertFalse(result.timed_out)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), [payload])
                self.assertFalse(self.marker.exists())

    def test_all_payloads_in_one_call_stay_separate(self) -> None:
        values = list(payloads(self.marker).values())
        result = run_command((sys.executable, "-c", ECHO_ARGV, *values), timeout=30)
        self.assertEqual(json.loads(result.stdout), values)
        self.assertFalse(self.marker.exists())

    def test_shell_string_as_program_is_not_run(self) -> None:
        """A whole command line in the program slot is one (missing) file name."""
        for name, payload in payloads(self.marker).items():
            if not payload.strip():
                continue
            with self.subTest(payload=name):
                result = run_command((f"true; {payload}",), timeout=30)
                self.assertIsNone(result.returncode)
                self.assertFalse(result.timed_out)
                self.assertFalse(self.marker.exists())

    def test_subprocess_gets_a_tuple_without_shell(self) -> None:
        real = subprocess.run
        seen: list[tuple[object, dict[str, object]]] = []

        def spy(command: object, **kwargs: object) -> object:
            seen.append((command, kwargs))
            return real(command, **kwargs)  # type: ignore[call-overload]

        with mock.patch.object(inventory.subprocess, "run", side_effect=spy):
            run_command((sys.executable, "-c", ECHO_ARGV, f"; touch {self.marker}"))
        ((command, kwargs),) = seen
        self.assertIsInstance(command, tuple)
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["timeout"], 5.0)
        self.assertFalse(self.marker.exists())

    def test_source_never_uses_a_shell(self) -> None:
        """No module under src/ passes shell=True or calls os.system/os.popen."""
        offenders: list[str] = []
        for path in sorted((REPO_ROOT / "src").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if (
                    isinstance(func, ast.Attribute)
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "os"
                    and func.attr in {"system", "popen"}
                ):
                    offenders.append(f"{path.name}:{node.lineno} os.{func.attr}")
                for keyword in node.keywords:
                    if keyword.arg == "shell" and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False):
                        offenders.append(f"{path.name}:{node.lineno} shell=")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
