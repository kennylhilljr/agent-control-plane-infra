#!/usr/bin/env python3
"""Prepare the SBOM from scripts/check.sh for upload as a CI artifact.

Usage:
    python3 scripts/prepare_sbom_artifact.py --log FILE
        [--sbom build/sbom.cdx.json] [--output build/upload/sbom.cdx.json]

FILE is the captured output of scripts/check.sh. The script removes an old
output file, makes a copy of the SBOM without local paths, validates it with
scripts/check_sbom.py, scans the log, the original SBOM and the cleaned copy
for secrets with built-in patterns and gitleaks, and only then writes the
output. A missing gitleaks fails unless ALLOW_NO_GITLEAKS=1 is set.

Exit status is 0 on success and 1 on any failure, usage errors included. A
finding is printed on stderr as an input label, a line number and a fixed rule
name. Matched text, file contents, gitleaks output and exception text are
never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = str(REPO_ROOT / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import check_sbom  # noqa: E402

DEFAULT_OUTPUT = Path("build") / "upload" / "sbom.cdx.json"
PLACEHOLDER = "<local-path>"
GITLEAKS_TIMEOUT_SECONDS = 120.0

LOG_LABEL = "log"
SBOM_LABEL = "SBOM"
CLEANED_LABEL = "cleaned SBOM"

# A token starts where the character before it is not a letter or digit, so
# "task-list" does not match "sk-". A JSON or shell escape such as "\n" also
# counts as a boundary, although it ends in a letter.
_START = r"(?:(?<![^\W_])|(?<=\\[bfnrt]))"
# The PEM marker is assembled from pieces so this file does not itself look
# like a private key block to secret scanners.
_PEM_DASHES = "-" * 5
SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pem-private-key", re.compile(_PEM_DASHES + r"BEGIN (?:[A-Z0-9]+ ){0,3}PRIVATE KEY(?: BLOCK)?" + _PEM_DASHES)),
    ("sk-key", re.compile(_START + r"sk-[A-Za-z0-9_-]{20,}")),
    ("github-token", re.compile(_START + r"ghp_[A-Za-z0-9]{36,}")),
    ("github-fine-grained-token", re.compile(_START + r"github_pat_[A-Za-z0-9_]{82,}")),
    ("slack-token", re.compile(_START + r"xox[a-z]-[A-Za-z0-9-]{10,}")),
    ("aws-access-key-id", re.compile(_START + r"AKIA[A-Z0-9]{16}(?![A-Za-z0-9])")),
    ("google-api-key", re.compile(_START + r"AIza[A-Za-z0-9_-]{35,}")),
    ("bearer-token", re.compile(_START + r"bearer\s+[A-Za-z0-9._~+/=-]{20,}", re.IGNORECASE)),
)

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_JSON_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
# A value that is a file: URL (also "git+file:") or a local absolute path.
_LOCAL_VALUE = re.compile(r"\s*(?:(?:[a-z0-9.-]+\+)?file:|[/\\~]|[a-z]:[/\\])", re.IGNORECASE)
_FILE_URL = re.compile(r"(?<![A-Za-z0-9])file:\S", re.IGNORECASE)
_USER_PATH = re.compile(r"/(?:Users|home)/[^/\s\"'?#&]+")


class PreparationError(Exception):
    """A failure whose messages are fixed text that is safe to print."""

    def __init__(self, *messages: str) -> None:
        super().__init__(*messages)
        self.messages = messages


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's own message can repeat an argument value.
        self.print_usage(sys.stderr)
        self.exit(1, "sbom upload: invalid arguments\n")


def decodings(text: str) -> Iterator[str]:
    """Yield the text and every further result of percent-decoding it."""
    yield text
    while (decoded := unquote(text)) != text:
        text = decoded
        yield text


def is_local(value: str) -> bool:
    return any(_LOCAL_VALUE.match(form) for form in decodings(value))


def local_roots(repo_root: Path, home: Path) -> tuple[str, ...]:
    """Both folders as given and resolved, longest first; "/" names nothing."""
    roots = {str(form) for path in (repo_root, home) for form in (path.absolute(), path.resolve())}
    return tuple(sorted((root for root in roots if root != "/"), key=lambda root: (-len(root), root)))


class Cleaner:
    """Removes local paths from an SBOM, rewriting equal strings equally."""

    def __init__(self, roots: Sequence[str]) -> None:
        # The lookahead keeps a sibling such as "/work/repo-old" from being
        # half rewritten; find_local_paths then reports it.
        names = "|".join(re.escape(root) for root in roots)
        self._roots = re.compile(r"(?:%s)(?![\w-]|\.\w)" % names, re.IGNORECASE) if roots else None

    def text(self, value: str) -> str:
        if value[:4].lower() == "pkg:":
            value = self._package_url(value)
        return self._roots.sub(PLACEHOLDER, value) if self._roots else value

    @staticmethod
    def _package_url(value: str) -> str:
        rest, hash_mark, subpath = value.partition("#")
        base, question_mark, query = rest.partition("?")
        if not question_mark:
            return value
        kept = [item for item in query.split("&") if not is_local(item.partition("=")[2])]
        return base + ("?" + "&".join(kept) if kept else "") + hash_mark + subpath

    def clean(self, node: Any) -> Any:
        if isinstance(node, str):
            return self.text(node)
        if isinstance(node, list):
            return [self.clean(item) for item in node]
        if isinstance(node, dict):
            return {
                name: self.clean(self._shareable(value) if name == "externalReferences" else value)
                for name, value in node.items()
            }
        return node

    @staticmethod
    def _shareable(references: Any) -> Any:
        if not isinstance(references, list):
            return references
        return [
            item
            for item in references
            if not (isinstance(item, dict) and isinstance(item.get("url"), str) and is_local(item["url"]))
        ]


def bom_refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        if isinstance(node.get("bom-ref"), str):
            yield node["bom-ref"]
        for value in node.values():
            yield from bom_refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from bom_refs(item)


def json_strings(line: str) -> Iterator[str]:
    """Yield the decoded strings and member names on one line of JSON.

    A JSON string cannot hold a raw newline, so each is on a single line.
    """
    for match in _JSON_STRING.finditer(line):
        yield json.loads(match.group(), strict=False)


def find_local_paths(text: str, roots: Sequence[str]) -> list[str]:
    folded = [root.casefold() for root in roots]
    findings: list[str] = []
    for number, line in enumerate(text.split("\n"), 1):
        forms = [form for value in json_strings(line) for form in decodings(value)]
        checks = (
            ("file-url", any(_FILE_URL.search(form) for form in forms)),
            ("local-root", any(root in form.casefold() for form in forms for root in folded)),
            ("user-path", any(_USER_PATH.search(form) for form in forms)),
        )
        findings += [finding(CLEANED_LABEL, number, rule) for rule, found in checks if found]
    return findings


def find_secrets(label: str, text: str, *, is_json: bool) -> list[str]:
    findings: list[str] = []
    for number, line in enumerate(text.split("\n"), 1):
        # Color codes can sit inside a token or directly in front of one.
        values = {line, _ANSI.sub("", line), _ANSI.sub(" ", line)}
        if is_json:
            values.update(json_strings(line))
        forms = {form for value in values for form in decodings(value)}
        for rule, pattern in SECRET_RULES:
            if any(pattern.search(form) for form in forms):
                findings.append(finding(label, number, rule))
    return findings


def finding(label: str, number: int, rule: str) -> str:
    return "%s line %d: %s" % (label, number, rule)


def same_file(first: Path, second: Path) -> bool:
    if first.resolve() == second.resolve():
        return True
    try:
        return first.samefile(second)
    except FileNotFoundError:
        return False


def remove_old_output(output: Path, sbom: Path, log: Path) -> None:
    try:
        if same_file(output, sbom) or same_file(output, log):
            raise PreparationError("the output path is the same file as the SBOM or the log")
        output.unlink(missing_ok=True)
    except (OSError, RuntimeError):
        raise PreparationError("cannot remove the old output file") from None


def read_input(path: Path, label: str) -> bytes:
    try:
        raw = path.read_bytes()
    except OSError:
        raise PreparationError("cannot read the %s file" % label) from None
    if not raw.strip():
        raise PreparationError("the %s file is empty" % label)
    return raw


def parse_sbom(raw: bytes) -> tuple[str, Any]:
    """Parse with the strict rules of check_sbom, from bytes read only once."""
    try:
        text = raw.decode("utf-8")
        document = json.loads(
            text,
            object_pairs_hook=check_sbom._reject_duplicates,
            parse_constant=check_sbom._reject_constant,
        )
    except (ValueError, RecursionError):
        raise PreparationError("the SBOM is not strict UTF-8 JSON; run scripts/check_sbom.py on it") from None
    return text, document


def clean_sbom(document: Any, roots: Sequence[str]) -> tuple[Any, str]:
    cleaner = Cleaner(roots)
    cleaned = cleaner.clean(document)
    refs = set(bom_refs(document))
    if len({cleaner.text(ref) for ref in refs}) != len(refs):
        raise PreparationError("cleaning made two different bom-ref values equal")
    try:
        text = json.dumps(cleaned, indent=2, sort_keys=True, allow_nan=False) + "\n"
    except ValueError:
        raise PreparationError("the cleaned SBOM is not strict JSON") from None
    if findings := find_local_paths(text, roots):
        raise PreparationError(*findings)
    return cleaned, text


def validate_sbom(cleaned: Any, pyproject: Path) -> None:
    try:
        project, extras = check_sbom.expected_names(pyproject)
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        raise PreparationError("cannot read the project and its extras from pyproject.toml") from None
    if check_sbom.check_sbom(cleaned, project, extras):
        raise PreparationError("the cleaned SBOM fails validation; run scripts/check_sbom.py on the SBOM")


def run_gitleaks(log: bytes, cleaned: str) -> None:
    gitleaks = shutil.which("gitleaks")
    if gitleaks is None:
        if os.environ.get("ALLOW_NO_GITLEAKS") == "1":
            print("sbom upload: gitleaks not installed; skipped by ALLOW_NO_GITLEAKS=1")
            return
        raise PreparationError("gitleaks is not installed; install it or set ALLOW_NO_GITLEAKS=1 to skip")
    try:
        # TemporaryDirectory creates the folder with mode 0700.
        with tempfile.TemporaryDirectory(prefix="sbom-upload-") as folder:
            (Path(folder) / "check-output.log").write_bytes(log)
            (Path(folder) / "sbom.cdx.json").write_text(cleaned, encoding="utf-8")
            status = subprocess.run(
                (gitleaks, "dir", folder, "--no-banner", "--redact", "--exit-code", "1"),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=GITLEAKS_TIMEOUT_SECONDS,
                check=False,
            ).returncode
    except subprocess.TimeoutExpired:
        raise PreparationError("gitleaks timed out") from None
    except OSError:
        raise PreparationError("the gitleaks scan could not run") from None
    if status != 0:
        raise PreparationError("gitleaks reported a finding or failed on the log or the cleaned SBOM")


def write_output(output: Path, text: str) -> None:
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix=".sbom-", dir=output.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(name, output)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
    except OSError:
        raise PreparationError("cannot write the output file") from None


def prepare(log: Path, sbom: Path, output: Path, *, repo_root: Path, home: Path) -> None:
    remove_old_output(output, sbom, log)
    log_bytes = read_input(log, LOG_LABEL)
    original, document = parse_sbom(read_input(sbom, SBOM_LABEL))
    cleaned, text = clean_sbom(document, local_roots(repo_root, home))
    validate_sbom(cleaned, repo_root / "pyproject.toml")
    findings = [
        *find_secrets(LOG_LABEL, log_bytes.decode("utf-8", errors="replace"), is_json=False),
        *find_secrets(SBOM_LABEL, original, is_json=True),
        *find_secrets(CLEANED_LABEL, text, is_json=True),
    ]
    if findings:
        raise PreparationError(*findings)
    run_gitleaks(log_bytes, text)
    write_output(output, text)


def main(argv: list[str] | None = None, *, repo_root: Path = REPO_ROOT, home: Path | None = None) -> int:
    parser = _Parser(description="Clean and scan the SBOM from scripts/check.sh so CI can upload it.")
    parser.add_argument("--log", type=Path, required=True, help="captured output of scripts/check.sh")
    parser.add_argument("--sbom", type=Path, default=check_sbom.DEFAULT_SBOM, help="default: %(default)s")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="default: %(default)s")
    args = parser.parse_args(argv)
    try:
        prepare(args.log, args.sbom, args.output, repo_root=repo_root, home=home or Path.home())
    except PreparationError as error:
        for message in error.messages:
            print("sbom upload: %s" % message, file=sys.stderr)
        return 1
    except Exception:
        # A traceback could quote the inputs, so fail with a fixed line.
        print("sbom upload: unexpected error", file=sys.stderr)
        return 1
    print("sbom upload: the cleaned and scanned SBOM is ready")
    return 0


if __name__ == "__main__":
    sys.exit(main())
