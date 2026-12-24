"""Seeded case generation for the property tests, standard library only.

Every case has its own random.Random seeded with a string of seed, property
name and case index. String seeds are hashed with SHA-512 by random, not with
hash(), so cases do not depend on PYTHONHASHSEED, and one case can be repeated
without running the ones before it.
"""

from __future__ import annotations

import os
import random
import shlex
import unittest
from collections.abc import Callable

SEED_VARIABLE = "AGENT_PLATFORM_PROPERTY_SEED"
DEFAULT_SEED = "20261224"


def property_seed() -> str:
    return os.environ.get(SEED_VARIABLE) or DEFAULT_SEED


def case_rng(name: str, index: int) -> random.Random:
    return random.Random(f"{property_seed()}:{name}:{index}")


def check_property(test: unittest.TestCase, name: str, cases: int, check: Callable[[random.Random], None]) -> None:
    """Run check once per case and stop at the first failure.

    The original exception propagates unchanged, with a note that says which
    case failed and how to run it again.
    """
    # Class and method only: the module part of test.id() depends on how the
    # tests were started, and -k matches this under discovery either way.
    selector = ".".join(test.id().split(".")[-2:])
    for index in range(cases):
        try:
            check(case_rng(name, index))
        except Exception as error:
            seed = property_seed()
            error.add_note(
                f"Property case failed: seed={seed!r} property={name!r} index={index}\n"
                f"Rerun: {SEED_VARIABLE}={shlex.quote(seed)} python3 -m unittest discover -s tests -k {selector}\n"
                f"Or repeat only this case with case_rng({name!r}, {index}) under the same seed."
            )
            raise
