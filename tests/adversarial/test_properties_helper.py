"""The seeded case generator in _properties.py is repeatable and reports failures."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
import unittest.mock as mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _properties import DEFAULT_SEED, SEED_VARIABLE, case_rng, check_property, property_seed

HERE = Path(__file__).resolve().parent
# Prints the same three cases of one property as draw() below.
CHILD = """
import json, sys
sys.path.insert(0, sys.argv[1])
from _properties import case_rng
print(json.dumps([[case_rng("demo", i).random() for _ in range(3)] for i in range(3)]))
"""


def draw(name: str = "demo") -> list[list[float]]:
    return [[case_rng(name, index).random() for _ in range(3)] for index in range(3)]


def with_seed(seed: str) -> mock._patch_dict:
    return mock.patch.dict(os.environ, {SEED_VARIABLE: seed})


class SeedTests(unittest.TestCase):
    def test_default_seed_is_used_without_the_variable(self) -> None:
        with mock.patch.dict(os.environ):
            os.environ.pop(SEED_VARIABLE, None)
            self.assertEqual(property_seed(), DEFAULT_SEED)

    def test_variable_overrides_the_seed(self) -> None:
        with with_seed("12345"):
            self.assertEqual(property_seed(), "12345")

    def test_same_seed_gives_the_same_cases(self) -> None:
        with with_seed("7"):
            self.assertEqual(draw(), draw())

    def test_another_seed_gives_different_cases(self) -> None:
        with with_seed("7"):
            first = draw()
        with with_seed("8"):
            self.assertNotEqual(draw(), first)

    def test_properties_and_indexes_have_their_own_cases(self) -> None:
        self.assertNotEqual(draw("demo"), draw("other"))
        self.assertNotEqual(case_rng("demo", 0).random(), case_rng("demo", 1).random())

    def test_cases_do_not_depend_on_the_hash_seed(self) -> None:
        outputs = []
        for hash_seed in ("1", "2"):
            environment = {**os.environ, SEED_VARIABLE: "7", "PYTHONHASHSEED": hash_seed}
            completed = subprocess.run(
                [sys.executable, "-c", CHILD, str(HERE)],
                env=environment,
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            outputs.append(json.loads(completed.stdout))
        with with_seed("7"):
            self.assertEqual(outputs, [draw(), draw()])


class CheckPropertyTests(unittest.TestCase):
    def test_runs_every_case_with_its_own_generator(self) -> None:
        seen: list[float] = []
        check_property(self, "demo", 4, lambda rng: seen.append(rng.random()))
        self.assertEqual(seen, [case_rng("demo", index).random() for index in range(4)])

    def test_failure_names_the_case_and_keeps_the_assertion(self) -> None:
        calls: list[int] = []

        def fail_third(rng: object) -> None:
            calls.append(1)
            if len(calls) == 3:
                self.assertEqual("left", "right", "original detail")

        with with_seed("99"), self.assertRaises(AssertionError) as caught:
            check_property(self, "demo", 5, fail_third)
        self.assertIn("original detail", str(caught.exception))
        notes = "\n".join(caught.exception.__notes__)
        rerun = "CheckPropertyTests.test_failure_names_the_case_and_keeps_the_assertion"
        self.assertIn("seed='99'", notes)
        self.assertIn("property='demo'", notes)
        self.assertIn("index=2", notes)
        self.assertIn(f"{SEED_VARIABLE}=99 python3 -m unittest discover -s tests -k {rerun}", notes)
        self.assertEqual(len(calls), 3)

    def test_errors_keep_their_type(self) -> None:
        def broken(rng: object) -> None:
            raise KeyError("missing")

        with self.assertRaises(KeyError) as caught:
            check_property(self, "demo", 1, broken)
        self.assertIn("index=0", "\n".join(caught.exception.__notes__))

    def test_rerun_command_quotes_the_seed(self) -> None:
        def broken(rng: object) -> None:
            raise ValueError("boom")

        with with_seed("two words"), self.assertRaises(ValueError) as caught:
            check_property(self, "demo", 1, broken)
        self.assertIn(f"{SEED_VARIABLE}='two words' ", "\n".join(caught.exception.__notes__))


if __name__ == "__main__":
    unittest.main()
