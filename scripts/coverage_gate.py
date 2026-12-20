#!/usr/bin/env python3
"""Coverage gates from MIGRATION_SPEC section 12.

Reads a ``coverage json`` report and checks two things:

- diff coverage: at least 80 percent of the executable lines that the working
  tree adds or changes relative to the merge base with ``--base`` (default
  ``origin/main``) ran during the tests. Untracked, non-ignored files count as
  wholly added. A changed continuation line of a multi-line Python statement
  counts as its statement. Comments, blank lines and files coverage does not
  measure are not counted.
- non-decreasing coverage: the full-suite ``percent_covered`` (rounded down to
  two decimals) is not below the committed baseline in
  ``coverage-baseline.json``, nor below the baseline committed at the merge
  base, so a change cannot lower the baseline to let a drop through.

``--update-baseline`` raises the baseline to the current total and never
lowers it. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import tokenize
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

DIFF_FAIL_UNDER = 80.0
DEFAULT_BASE = "origin/main"
DEFAULT_BASELINE = "coverage-baseline.json"
GIT_TIMEOUT = 30

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class GateError(Exception):
    """A gate could not be evaluated (missing base, unreadable report)."""


@dataclass(frozen=True)
class DiffCoverage:
    covered: int
    total: int
    missing: dict[str, list[int]]

    @property
    def percent(self) -> float:
        return 100.0 if self.total == 0 else 100.0 * self.covered / self.total


def floor2(value: float) -> float:
    return math.floor(value * 100 + 1e-9) / 100


ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def _unquote(path: str) -> str:
    """Undo git's C-style quoting of a path with special characters."""
    if not (len(path) >= 2 and path.startswith('"') and path.endswith('"')):
        return path
    body = path[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\" or i + 1 == len(body):
            out += ch.encode("utf-8")
            i += 1
            continue
        nxt = body[i + 1]
        if nxt in ESCAPES:
            out.append(ESCAPES[nxt])
            i += 2
        elif re.fullmatch(r"[0-7]{3}", body[i + 1 : i + 4]):
            out.append(int(body[i + 1 : i + 4], 8))
            i += 4
        else:
            out += ch.encode("utf-8")
            i += 1
    return out.decode("utf-8", "surrogateescape")


def parse_diff(text: str) -> dict[str, set[int]]:
    """Map each new-side path in a ``git diff -U0`` to its added line numbers."""
    changed: dict[str, set[int]] = {}
    current: str | None = None
    in_header = False
    for line in text.splitlines():
        if line.startswith("diff --git "):
            in_header = True
            current = None
            continue
        if in_header and line.startswith("+++ "):
            target = _unquote(line[4:].rstrip("\t"))
            current = None if target == "/dev/null" else target.removeprefix("b/")
            if current is not None:
                changed.setdefault(current, set())
            continue
        match = HUNK.match(line) if line.startswith("@@") else None
        if match:
            in_header = False
        if match and current is not None:
            start = int(match.group(1))
            count = 1 if match.group(2) is None else int(match.group(2))
            changed[current].update(range(start, start + count))
    return changed


def _display(name: str) -> str:
    """A path safe to print: control characters are escaped, so a file name cannot forge log lines."""
    return name if name.isprintable() else ascii(name)


def _percent(value: object) -> float | None:
    """A finite percentage from 0 to 100, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    # The range check first: math.isfinite overflows on a huge int.
    if not 0 <= value <= 100 or not math.isfinite(value):
        return None
    return float(value)


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ("git", "-c", "core.quotePath=false", *args),
            cwd=root,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GateError("git %s could not run: %s" % (args[0], type(exc).__name__)) from None
    if result.returncode != 0:
        raise GateError("git %s failed" % args[0])
    return result.stdout


def merge_base(root: Path, base: str) -> str:
    """The merge base of ``base`` and HEAD."""
    try:
        _git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", base + "^{commit}")
    except GateError:
        raise GateError(
            "diff coverage base %r not found; fetch it (scripts/check.sh unshallows a shallow clone) or set DIFF_COVERAGE_BASE"
            % base
        ) from None
    return _git(root, "merge-base", "--end-of-options", base, "HEAD").strip()


def base_baseline(root: Path, commit: str, relpath: str) -> float | None:
    """The baseline committed at ``commit``, or None when the file is not there."""
    try:
        text = _git(root, "show", "%s:./%s" % (commit, relpath))
    except GateError:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return _percent(data.get("percent_covered") if isinstance(data, dict) else None)


def changed_lines(root: Path, base: str, commit: str | None = None) -> dict[str, set[int]]:
    """Lines the working tree adds or changes relative to the merge base with ``base``."""
    if commit is None:
        commit = merge_base(root, base)
    diff = _git(
        root,
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--find-renames",
        # Paths relative to root, like ls-files below and the coverage keys.
        "--relative",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        "-U0",
        commit,
        "--",
    )
    changed = parse_diff(diff)
    for name in _git(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0"):
        if not name:
            continue
        try:
            with (root / name).open("rb") as handle:
                count = sum(1 for _ in handle)
        except OSError:
            raise GateError("untracked file %s cannot be read" % _display(name)) from None
        changed[name] = set(range(1, count + 1))
    return changed


def _measured(report: dict[str, object], root: Path) -> dict[str, tuple[set[int], set[int]]]:
    files = report.get("files")
    if not isinstance(files, dict):
        raise GateError("coverage report has no files map")
    measured: dict[str, tuple[set[int], set[int]]] = {}
    for name, data in files.items():
        if not isinstance(data, dict):
            continue
        path = Path(name)
        if not path.is_absolute():
            path = root / path
        try:
            key = path.resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        executed = {int(n) for n in data.get("executed_lines", [])}
        missing = {int(n) for n in data.get("missing_lines", [])}
        measured[key] = (executed, missing)
    return measured


def statement_starts(path: Path) -> dict[int, int]:
    """Map each code line of a Python file to the first line of its logical line.

    coverage.py reports a statement that spans several physical lines on the
    first line of its logical line (the tokens up to the NEWLINE token), so a
    changed continuation line counts as that line. Comment-only and blank
    lines map nothing, and neither does an unreadable or untokenizable file.
    """
    skip = {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING}
    starts: dict[int, int] = {}
    first: int | None = None
    try:
        with path.open("rb") as handle:
            for token in tokenize.tokenize(handle.readline):
                if token.type == tokenize.NEWLINE or token.type == tokenize.ENDMARKER:
                    first = None
                elif token.type not in skip:
                    if first is None:
                        first = token.start[0]
                    for n in range(token.start[0], token.end[0] + 1):
                        starts[n] = first
    except (OSError, SyntaxError, tokenize.TokenError):
        return {}
    return starts


def diff_coverage(report: dict[str, object], changed: dict[str, set[int]], root: Path) -> DiffCoverage:
    measured = _measured(report, root)
    covered = total = 0
    uncovered: dict[str, list[int]] = {}
    for name in sorted(changed):
        if name not in measured:
            continue
        executed, missing = measured[name]
        statements = executed | missing
        lines = changed[name] & statements
        rest = changed[name] - statements
        if rest and name.endswith(".py"):
            starts = statement_starts(root / name)
            lines |= {starts[n] for n in rest if starts.get(n) in statements}
        hit = lines & executed
        covered += len(hit)
        total += len(lines)
        if lines - hit:
            uncovered[name] = sorted(lines - hit)
    return DiffCoverage(covered=covered, total=total, missing=uncovered)


def total_percent(report: dict[str, object]) -> float:
    totals = report.get("totals")
    value = _percent(totals.get("percent_covered") if isinstance(totals, dict) else None)
    if value is None:
        raise GateError("coverage report has no totals.percent_covered from 0 to 100")
    return value


def read_baseline(path: Path) -> float:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise GateError("coverage baseline %s is missing or not JSON" % path.name) from None
    value = _percent(data.get("percent_covered") if isinstance(data, dict) else None)
    if value is None:
        raise GateError("coverage baseline %s has no percent_covered from 0 to 100" % path.name)
    return value


def write_baseline(path: Path, percent: float) -> None:
    path.write_text(json.dumps({"percent_covered": percent}, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _ranges(lines: Iterable[int]) -> str:
    parts: list[str] = []
    ordered = sorted(lines)
    start = prev = ordered[0]
    for n in ordered[1:]:
        if n != prev + 1:
            parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
            start = n
        prev = n
    parts.append(str(start) if start == prev else "%d-%d" % (start, prev))
    return ", ".join(parts)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("report", help="coverage json report")
    parser.add_argument("--base", default=DEFAULT_BASE, help="git ref the diff is taken against (default %(default)s)")
    parser.add_argument("--baseline", default=DEFAULT_BASELINE, help="baseline file (default %(default)s)")
    parser.add_argument("--root", default=".", help="repository root (default: current directory)")
    parser.add_argument("--update-baseline", action="store_true", help="raise the baseline to the current total")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    baseline_path = root / args.baseline
    try:
        try:
            report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise GateError("coverage report is missing or not JSON") from None
        if not isinstance(report, dict):
            raise GateError("coverage report is not a JSON object")
        current = floor2(total_percent(report))

        if args.update_baseline:
            old = read_baseline(baseline_path) if baseline_path.exists() else 0.0
            if current > old:
                write_baseline(baseline_path, current)
                print("coverage baseline raised from %.2f%% to %.2f%%" % (old, current))
            else:
                print("coverage baseline stays at %.2f%% (current %.2f%%)" % (old, current))
            return 0

        ok = True
        commit = merge_base(root, args.base)
        baseline = read_baseline(baseline_path)
        try:
            relpath = baseline_path.relative_to(root).as_posix()
        except ValueError:
            relpath = None
        committed = base_baseline(root, commit, relpath) if relpath else None
        if committed is not None and committed > baseline:
            print(
                "coverage baseline lowered from %.2f%% at the merge base to %.2f%% in %s" % (committed, baseline, args.baseline),
                file=sys.stderr,
            )
            baseline = committed
            ok = False
        if current < baseline:
            print(
                "full-suite coverage %.2f%% is below the baseline %.2f%% in %s" % (current, baseline, args.baseline),
                file=sys.stderr,
            )
            ok = False
        else:
            print("full-suite coverage %.2f%% (baseline %.2f%%)" % (current, baseline))

        result = diff_coverage(report, changed_lines(root, args.base, commit), root)
        if result.total == 0:
            print("diff coverage: no changed executable lines against %s" % args.base)
        else:
            summary = "diff coverage %.2f%% (%d of %d changed lines against %s, minimum %.0f%%)" % (
                result.percent,
                result.covered,
                result.total,
                args.base,
                DIFF_FAIL_UNDER,
            )
            for name, lines in result.missing.items():
                print("  not covered: %s: %s" % (_display(name), _ranges(lines)))
            if result.percent < DIFF_FAIL_UNDER:
                print(summary + " is below the minimum", file=sys.stderr)
                ok = False
            else:
                print(summary)
    except GateError as exc:
        print("coverage gate error: %s" % exc, file=sys.stderr)
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
