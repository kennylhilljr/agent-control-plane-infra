"""Generated arguments reach a child of run_command exactly as given.

The table-driven cases are in test_command_injection.py. A failing case says
how to repeat it (see _properties.py). NUL and lone surrogates are never
generated: the operating system cannot pass them in an argument.
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _properties import check_property

from agent_platform.inventory import run_command

PROCESSES = 20
ARGUMENTS_PER_PROCESS = 60
# json.dumps escapes everything outside ASCII, so the reply decodes the same
# whatever the locale of either process is.
ECHO_ARGV = "import json, sys; print(json.dumps(sys.argv[1:]))"
FRAGMENTS = (
    *("a", "B", "7", " ", "\t", "\n", "\r", "\r\n", "'", '"', "\\", "`", "$", "(", ")", "{", "}"),
    *(";", "&", "|", "<", ">", "*", "?", "[", "]", "~", "#", "!", "%", "=", "-", "."),
    *("$(", "${IFS}", "&&", "||", ">>", "<(", "2>&1"),
    *("--", "--version", "--help", "-c", "-m", "@file"),
    *("\u00e9", "\u0153", "\u4e2d", "\u202e", "\u200b", "\U0001f600", "\x01", "\x1b", "\x7f"),
)


def argument(rng: random.Random, marker: Path) -> str:
    """One argument, sometimes empty, sometimes carrying a command for a shell."""
    pieces = rng.choices(FRAGMENTS, k=rng.choice((0, 1, 2, 4, 8, 16)))
    if rng.random() < 0.3:
        command = rng.choice(("; touch {};", "$(touch {})", "`touch {}`", "\ntouch {}\n", "| touch {}", "> {}", "&& touch {}"))
        pieces.insert(rng.randint(0, len(pieces)), command.format(marker))
    return "".join(pieces)


class SubprocessArgumentPropertyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.marker = Path(tmp.name) / "PWNED"

    def test_generated_arguments_arrive_verbatim(self) -> None:
        def check(rng: random.Random) -> None:
            arguments = [argument(rng, self.marker) for _ in range(ARGUMENTS_PER_PROCESS)]
            result = run_command((sys.executable, "-c", ECHO_ARGV, *arguments), timeout=30)
            self.assertFalse(result.timed_out)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), arguments)
            self.assertFalse(self.marker.exists())

        check_property(self, "arguments-verbatim", PROCESSES, check)


if __name__ == "__main__":
    unittest.main()
