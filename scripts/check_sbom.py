#!/usr/bin/env python3
"""Check the CycloneDX SBOM that scripts/check.sh generates.

Usage:
    python3 scripts/check_sbom.py [SBOM] [--pyproject FILE]

SBOM defaults to build/sbom.cdx.json and FILE to the repository's
pyproject.toml. The SBOM passes when it is a strict JSON object with
``bomFormat`` "CycloneDX" and a string ``specVersion``, its
``metadata.component`` names the project, and its ``components`` list holds
the project and every requirement of every optional extra (names compared
after PEP 503 normalization). Exit status is 0 when it passes and 1 otherwise;
each problem is printed on stderr as one line. SBOM contents and exception
text are never printed, only project and requirement names from
pyproject.toml.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SBOM = Path("build") / "sbom.cdx.json"

_REQUIREMENT_NAME = re.compile(r"\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")


class _DuplicateMember(ValueError):
    pass


def normalize(name: str) -> str:
    """PEP 503 name normalization: PyYAML, py_yaml and py.yaml compare equal."""
    return re.sub(r"[-_.]+", "-", name).lower()


def requirement_name(requirement: str) -> str | None:
    match = _REQUIREMENT_NAME.match(requirement)
    return match.group(1) if match else None


def expected_names(pyproject: Path) -> tuple[str, list[str]]:
    """Return the project name and the requirement names of every extra."""
    with pyproject.open("rb") as handle:
        data = tomllib.load(handle)
    project = data.get("project")
    if not isinstance(project, dict) or not isinstance(project.get("name"), str):
        raise ValueError("pyproject.toml has no [project] name")
    extras: list[str] = []
    optional = project.get("optional-dependencies", {})
    if not isinstance(optional, dict):
        raise ValueError("pyproject.toml optional-dependencies is not a table")
    for requirements in optional.values():
        if not isinstance(requirements, list):
            raise ValueError("pyproject.toml optional-dependencies entry is not a list")
        for requirement in requirements:
            name = requirement_name(requirement) if isinstance(requirement, str) else None
            if name is None:
                raise ValueError("pyproject.toml has an unparseable optional requirement")
            if name not in extras:
                extras.append(name)
    return project["name"], extras


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateMember(key)
        result[key] = value
    return result


def _reject_constant(_: str) -> Any:
    raise ValueError("non-standard JSON constant")


def load_sbom(path: Path) -> tuple[Any, str | None]:
    try:
        raw = path.read_bytes()
    except OSError:
        return None, "cannot read the SBOM file (run the sbom stage of scripts/check.sh)"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, "SBOM is not UTF-8"
    try:
        return json.loads(text, object_pairs_hook=_reject_duplicates, parse_constant=_reject_constant), None
    except _DuplicateMember:
        return None, "SBOM has a duplicate object member"
    except ValueError:
        return None, "SBOM is not valid JSON"


def check_sbom(sbom: Any, project: str, extras: list[str]) -> list[str]:
    problems: list[str] = []
    if not isinstance(sbom, dict):
        return ["SBOM is not a JSON object"]
    if sbom.get("bomFormat") != "CycloneDX":
        problems.append('SBOM bomFormat is not "CycloneDX"')
    if not isinstance(sbom.get("specVersion"), str):
        problems.append("SBOM has no specVersion string")
    metadata = sbom.get("metadata")
    component = metadata.get("component") if isinstance(metadata, dict) else None
    if not isinstance(component, dict) or not isinstance(component.get("name"), str):
        problems.append("SBOM has no metadata.component name")
    elif normalize(component["name"]) != normalize(project):
        problems.append("SBOM metadata.component is not %s" % project)
    components = sbom.get("components")
    if not isinstance(components, list):
        problems.append("SBOM has no components list")
        return problems
    listed = {
        normalize(item["name"]) for item in components if isinstance(item, dict) and isinstance(item.get("name"), str)
    }
    for name in [project, *extras]:
        if normalize(name) not in listed:
            problems.append(
                'SBOM components do not list %s; install it with python3 -m pip install -e ".[dev]"' % name
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the CycloneDX SBOM written by scripts/check.sh.")
    parser.add_argument("sbom", nargs="?", type=Path, default=DEFAULT_SBOM)
    parser.add_argument("--pyproject", type=Path, default=REPO_ROOT / "pyproject.toml")
    args = parser.parse_args(argv)
    try:
        project, extras = expected_names(args.pyproject)
    except (OSError, tomllib.TOMLDecodeError):
        print("sbom check: cannot read pyproject.toml", file=sys.stderr)
        return 1
    except ValueError as error:
        print("sbom check: %s" % error, file=sys.stderr)
        return 1
    sbom, problem = load_sbom(args.sbom)
    problems = [problem] if problem else check_sbom(sbom, project, extras)
    for line in problems:
        print("sbom check: %s" % line, file=sys.stderr)
    if problems:
        return 1
    print("sbom check: CycloneDX SBOM lists %s and %d extra requirements" % (project, len(extras)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
