#!/usr/bin/env python3
"""Lint the migration spec, the TODO ledger and the delivery specs.

Standard library only and read-only. The only external process is a local
`git` call that resolves approval pins; nothing touches the network.

Checks (each finding names the check that raised it):

  todo-grammar      every TODO item is `- [ |~|x|!] [**ID** ]**AUTO|APPROVAL|MANUAL** text`;
                    when any item has an id, all must, ids are unique, and each
                    item has a `Spec:` and `Issue:` line whose spec references
                    resolve in MIGRATION_SPEC.md
  todo-blocked      a `[!]` item carries a blocker note below it
  evidence-file     `inventories/*.json` paths named in TODO.md and the spec,
                    and relative links in the spec documents, exist
  spec-layout       a directory in the section 4.1 layout that is absent on disk
                    is marked `(target)`
  spec-ids          definition of done and invariant ids are unique and numbered
                    in order, and every DOD id has a row in the evidence table
                    whose evidence file exists
  supersedes-chain  the Supersedes links among the delivery specs resolve, are
                    acyclic, are mirrored by Superseded by, and end in exactly
                    one head whose status is Approved
  approval-pin      `Approval pin:` lines resolve with git cat-file and the hash
                    matches (see --print-hash)
  spec-example      the YAML examples in MIGRATION_SPEC.md section 8 parse and
                    the work unit example validates against the orchestrator
                    schemas when that repository is present

Usage:
  python3 scripts/check_specs.py              # check the repository
  python3 scripts/check_specs.py --root DIR   # check another tree
  python3 scripts/check_specs.py --print-hash FILE   # normalized hash for a pin

Prints a JSON array of {"check", "file", "message"} objects and exits 1 when
it is not empty. The orchestrator source is found through ECC_ORCHESTRATOR_SRC
or an `openclaw-ecc-orchestrator/src` directory beside any parent of the root.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SPEC = "MIGRATION_SPEC.md"
TODO = "TODO.md"
DELIVERY_V8 = "docs/TEAM-DELIVERY-v8.md"
STATUS_PREFIX = b"- **Status:**"
PIN_PREFIX = b"- **Approval pin"

ITEM_RE = re.compile(r"^- \[(?P<state>[ ~x!])\] (?P<rest>.*)$")
ITEM_BODY_RE = re.compile(
    r"^(?:\*\*(?P<id>[A-Z]+\d*-\d{2,})\*\* )?\*\*(?P<cls>AUTO|APPROVAL|MANUAL)\*\* \S"
)
SPEC_REF_RE = re.compile(r"^(DOD-\d{2}|INV-\d{2}|Phase \d)$")
PIN_RE = re.compile(
    r"Approval pin[^:]*:.*?commit `(?P<commit>[0-9a-f]{7,40})`.*?"
    r"normalized sha256 `(?P<hash>[0-9a-f]{64})`"
)
CURRENT_PIN_RE = re.compile(
    r"Approval pin, current:.*?normalized sha256 `(?P<hash>[0-9a-f]{64})`"
)
FENCE_RE = re.compile(r"^```(\w*)\n(.*?)^```$", re.S | re.M)


def finding(check: str, file: str, message: str) -> dict:
    return {"check": check, "file": file, "message": message}


def read(root: Path, rel: str) -> str | None:
    try:
        return (root / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


# ---------------------------------------------------------------- spec ids


def spec_ids(spec_text: str) -> tuple[set[str], list[dict]]:
    """Collect DOD and INV ids from the spec and report numbering problems."""
    out: list[dict] = []
    ids: set[str] = set()
    for prefix, pattern in (
        ("DOD", re.compile(r"^- (DOD-(\d{2})): ", re.M)),
        ("INV", re.compile(r"^\d+\. (INV-(\d{2})): ", re.M)),
    ):
        found = [(m.group(1), int(m.group(2))) for m in pattern.finditer(spec_text)]
        names = [n for n, _ in found]
        for name in sorted({n for n in names if names.count(n) > 1}):
            out.append(finding("spec-ids", SPEC, f"duplicate id {name}"))
        numbers = [num for _, num in found]
        if numbers != list(range(1, len(numbers) + 1)):
            out.append(
                finding(
                    "spec-ids", SPEC, f"{prefix} ids are not numbered 1..n in order"
                )
            )
        ids.update(names)
    return ids, out


def phases(spec_text: str) -> set[str]:
    return {
        f"Phase {m.group(1)}" for m in re.finditer(r"^### Phase (\d):", spec_text, re.M)
    }


def section(text: str, heading: str) -> str:
    match = re.search(rf"^{re.escape(heading)}.*?$(.*?)(?=^## |\Z)", text, re.S | re.M)
    return match.group(1) if match else ""


def check_dod_table(root: Path, spec_text: str, dod_ids: set[str]) -> list[dict]:
    out: list[dict] = []
    if not dod_ids:
        return out
    rows: dict[str, list[str]] = {}
    for line in section(spec_text, "## 16.").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if (
            line.startswith("|")
            and len(cells) == 3
            and re.fullmatch(r"DOD-\d{2}", cells[0])
        ):
            rows[cells[0]] = cells
    for name in sorted(dod_ids - set(rows)):
        out.append(
            finding("spec-ids", SPEC, f"{name} has no row in the evidence table")
        )
    for name in sorted(set(rows) - dod_ids):
        out.append(finding("spec-ids", SPEC, f"evidence table names unknown id {name}"))
    for name, (_, evidence, command) in sorted(rows.items()):
        if not command:
            out.append(finding("spec-ids", SPEC, f"{name} has no verifying command"))
        if evidence == "pending" or evidence.startswith("external:"):
            continue
        path = evidence.strip("`")
        if not path or not (root / path).exists():
            out.append(
                finding(
                    "evidence-file",
                    SPEC,
                    f"evidence file does not exist: {path}",
                )
            )
    return out


# -------------------------------------------------------------------- TODO


def check_todo(root: Path, spec_text: str | None, dod_ids: set[str]) -> list[dict]:
    text = read(root, TODO)
    if text is None:
        return []
    out: list[dict] = []
    known_phases = phases(spec_text or "")
    items: list[dict] = []
    current: dict | None = None
    for number, line in enumerate(text.splitlines(), 1):
        match = ITEM_RE.match(line)
        if match:
            body = ITEM_BODY_RE.match(match.group("rest"))
            if not body:
                out.append(finding("todo-grammar", TODO, f"line {number}: item does not match the grammar"))
            current = {
                "line": number,
                "state": match.group("state"),
                "id": body.group("id") if body else None,
                "notes": [],
                "spec": None,
                "issue": None,
            }
            items.append(current)
        elif line.startswith("- ["):
            out.append(finding("todo-grammar", TODO, f"line {number}: bad checkbox state"))
            current = None
        elif current is not None and line.startswith("  ") and line.strip():
            stripped = line.strip()
            if stripped.startswith("Spec:"):
                current["spec"] = stripped[len("Spec:") :].strip()
            elif stripped.startswith("Issue:"):
                current["issue"] = stripped[len("Issue:") :].strip()
            else:
                current["notes"].append(stripped)
        elif line.strip() and not line.startswith(" "):
            current = None

    with_id = [i for i in items if i["id"]]
    if with_id:
        seen: dict[str, int] = {}
        for item in items:
            if not item["id"]:
                out.append(
                    finding(
                        "todo-grammar",
                        TODO,
                        f"line {item['line']}: item has no id but others do",
                    )
                )
                continue
            if item["id"] in seen:
                out.append(
                    finding(
                        "todo-grammar",
                        TODO,
                        f"line {item['line']}: duplicate id {item['id']} (first on line {seen[item['id']]})",
                    )
                )
            seen.setdefault(item["id"], item["line"])
            if not item["spec"]:
                out.append(
                    finding(
                        "todo-grammar",
                        TODO,
                        f"line {item['line']}: {item['id']} has no Spec line",
                    )
                )
            elif spec_text is not None:
                for ref in [r.strip() for r in item["spec"].rstrip(".").split(",")]:
                    if ref == "none":
                        continue
                    if not SPEC_REF_RE.match(ref):
                        out.append(
                            finding(
                                "todo-grammar",
                                TODO,
                                f"line {item['line']}: bad spec reference '{ref}'",
                            )
                        )
                    elif ref.startswith("Phase") and ref not in known_phases:
                        out.append(
                            finding(
                                "todo-grammar",
                                TODO,
                                f"line {item['line']}: unknown {ref}",
                            )
                        )
                    elif ref[:3] in ("DOD", "INV") and ref not in dod_ids:
                        out.append(
                            finding(
                                "todo-grammar",
                                TODO,
                                f"line {item['line']}: unknown {ref}",
                            )
                        )
            if not item["issue"]:
                out.append(
                    finding(
                        "todo-grammar",
                        TODO,
                        f"line {item['line']}: {item['id']} has no Issue line",
                    )
                )
    for item in items:
        if item["state"] == "!" and not item["notes"]:
            label = item["id"] or f"line {item['line']}"
            out.append(
                finding(
                    "todo-blocked", TODO, f"{label}: blocked item has no blocker note"
                )
            )
    return out


# ---------------------------------------------------------------- evidence


def check_evidence(root: Path, spec_files: list[str]) -> list[dict]:
    out: list[dict] = []
    for rel in [TODO, SPEC]:
        text = read(root, rel)
        if text is None:
            continue
        for path in sorted(set(re.findall(r"`(inventories/[^`\s*]+\.json)`", text))):
            if not (root / path).is_file():
                out.append(
                    finding(
                        "evidence-file", rel, f"evidence file does not exist: {path}"
                    )
                )
    for rel in spec_files:
        text = read(root, rel)
        if text is None:
            continue
        base = (root / rel).parent
        for target in sorted(set(re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text))):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target):
                continue
            if not (base / target).exists():
                out.append(
                    finding(
                        "evidence-file", rel, f"link target does not exist: {target}"
                    )
                )
    return out


# ------------------------------------------------------------------ layout


def check_layout(root: Path, spec_text: str | None) -> list[dict]:
    if spec_text is None:
        return []
    match = re.search(r"^### 4\.1 .*?```text\n(.*?)^```", spec_text, re.S | re.M)
    if not match:
        return []
    out: list[dict] = []
    stack: list[tuple[int, str, bool]] = []
    for line in match.group(1).splitlines()[1:]:
        entry = line.split("#", 1)[0].rstrip()
        if not entry.strip():
            continue
        indent = len(entry) - len(entry.lstrip(" "))
        name = entry.strip()
        marked = "(target)" in line
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, name, marked))
        if not name.endswith("/") and "." not in name:
            continue
        rel = "".join(n for _, n, _ in stack)
        if (root / rel).exists():
            continue
        if not any(m for _, _, m in stack):
            out.append(
                finding(
                    "spec-layout",
                    SPEC,
                    f"{rel} is not on disk and is not marked (target)",
                )
            )
    return out


# ------------------------------------------------------------------- chain


def delivery_docs(root: Path) -> list[str]:
    docs = sorted(
        p.relative_to(root).as_posix()
        for p in (root / "docs" / "specs").glob("TEAM-DELIVERY-v*.md")
    )
    if (root / DELIVERY_V8).is_file():
        docs.append(DELIVERY_V8)
    return docs


def header(text: str) -> str:
    return "\n".join(text.splitlines()[:15])


def check_chain(root: Path, docs: list[str]) -> list[dict]:
    out: list[dict] = []
    supersedes: dict[str, str] = {}
    superseded_by: dict[str, str] = {}
    status: dict[str, str] = {}
    for rel in docs:
        text = read(root, rel) or ""
        head = header(text)
        m = re.search(r"^- \*\*Status:\*\* (.*)$", head, re.M)
        status[rel] = m.group(1) if m else ""
        if not m:
            out.append(finding("supersedes-chain", rel, "no Status line in the header"))
        for kind, store in (
            ("Supersedes", supersedes),
            ("Superseded by", superseded_by),
        ):
            found = re.findall(rf"{kind} \[[^\]]*\]\(([^)]+)\)", head)
            if len(found) > 1:
                out.append(
                    finding("supersedes-chain", rel, f"more than one {kind} link")
                )
            if found:
                target = (root / rel).parent.joinpath(found[0]).resolve()
                try:
                    resolved = target.relative_to(root.resolve()).as_posix()
                except ValueError:
                    resolved = found[0]
                if resolved not in docs:
                    out.append(
                        finding(
                            "supersedes-chain",
                            rel,
                            f"{kind} target is not a delivery spec: {found[0]}",
                        )
                    )
                else:
                    store[rel] = resolved
    for old, new in superseded_by.items():
        if supersedes.get(new) != old:
            out.append(
                finding(
                    "supersedes-chain",
                    old,
                    f"Superseded by {new} but that file does not supersede it",
                )
            )
    for start in supersedes:
        seen = {start}
        node = supersedes[start]
        while node in supersedes:
            if node in seen:
                out.append(
                    finding(
                        "supersedes-chain", start, "the Supersedes chain has a cycle"
                    )
                )
                break
            seen.add(node)
            node = supersedes[node]
    heads = [d for d in docs if d not in set(supersedes.values())]
    if docs and len(heads) != 1:
        out.append(
            finding(
                "supersedes-chain",
                "docs",
                f"expected one head, found {len(heads)}: {', '.join(heads)}",
            )
        )
    for h in heads:
        if len(heads) == 1 and not status.get(h, "").startswith("Approved"):
            out.append(
                finding("supersedes-chain", h, "the head of the chain is not Approved")
            )
    return out


# -------------------------------------------------------------------- pins


def normalized_hash(data: bytes) -> str:
    """sha256 of the bytes with the Status and Approval pin lines removed."""
    kept = [
        ln for ln in data.split(b"\n") if not ln.startswith((STATUS_PREFIX, PIN_PREFIX))
    ]
    return hashlib.sha256(b"\n".join(kept)).hexdigest()


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        timeout=30,
    )


def check_pins(root: Path, docs: list[str]) -> list[dict]:
    out: list[dict] = []
    for rel in docs:
        text = read(root, rel)
        if text is None:
            continue
        head = header(text)
        pin = PIN_RE.search(head)
        current = CURRENT_PIN_RE.search(head)
        if not pin and not current:
            continue
        if pin:
            commit = pin.group("commit")
            if git(root, "cat-file", "-e", f"{commit}^{{commit}}").returncode != 0:
                shallow = (
                    git(root, "rev-parse", "--is-shallow-repository").stdout.strip()
                    == b"true"
                )
                if shallow:
                    print(
                        f"check_specs: shallow clone, pin commit {commit} not checked",
                        file=sys.stderr,
                    )
                else:
                    out.append(
                        finding(
                            "approval-pin",
                            rel,
                            f"pinned commit {commit} does not resolve",
                        )
                    )
            else:
                blob = git(root, "show", f"{commit}:{rel}")
                if blob.returncode != 0:
                    out.append(
                        finding(
                            "approval-pin",
                            rel,
                            f"{rel} does not exist at pinned commit {commit}",
                        )
                    )
                elif normalized_hash(blob.stdout) != pin.group("hash"):
                    out.append(
                        finding(
                            "approval-pin",
                            rel,
                            f"normalized hash does not match the file at {commit}",
                        )
                    )
        if current:
            actual = normalized_hash((root / rel).read_bytes())
            if actual != current.group("hash"):
                out.append(
                    finding(
                        "approval-pin",
                        rel,
                        "current pin does not match the file; re-pin after the owner confirms the change",
                    )
                )
    return out


# ---------------------------------------------------------------- examples


class YamlError(ValueError):
    pass


def _scalar(token: str):
    token = token.strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        return token[1:-1]
    token = re.split(r"\s+#", token, maxsplit=1)[0].strip()
    if token == "[]":
        return []
    if token == "{}":
        return {}
    if token in ("true", "false"):
        return token == "true"
    if token in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", token):
        return int(token)
    if re.fullmatch(r"-?\d+\.\d+", token):
        return float(token)
    if token[:1] in "[{&*!|>":
        raise YamlError(f"unsupported value: {token}")
    return token


def parse_yaml_subset(text: str):
    """Parse block maps, block lists of scalars and scalars; nothing else."""
    lines = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if raw[: len(raw) - len(raw.lstrip())].count("\t"):
            raise YamlError("tab indentation")
        lines.append((len(raw) - len(raw.lstrip(" ")), raw.strip()))
    if not lines:
        raise YamlError("empty document")
    pos = 0

    def block(indent: int):
        return (
            parse_list(indent) if lines[pos][1].startswith("- ") else parse_map(indent)
        )

    def parse_list(indent: int):
        nonlocal pos
        result = []
        while (
            pos < len(lines)
            and lines[pos][0] == indent
            and lines[pos][1].startswith("- ")
        ):
            result.append(_scalar(lines[pos][1][2:]))
            pos += 1
        return result

    def parse_map(indent: int):
        nonlocal pos
        result: dict = {}
        while (
            pos < len(lines)
            and lines[pos][0] == indent
            and not lines[pos][1].startswith("- ")
        ):
            m = re.fullmatch(r"([A-Za-z0-9_.-]+):(?:\s+(.*))?", lines[pos][1])
            if not m:
                raise YamlError(f"cannot parse line: {lines[pos][1]}")
            key, rest = m.group(1), m.group(2)
            if key in result:
                raise YamlError(f"duplicate key {key}")
            pos += 1
            if rest:
                result[key] = _scalar(rest)
            elif pos < len(lines) and (
                lines[pos][0] > indent
                or (lines[pos][0] == indent and lines[pos][1].startswith("- "))
            ):
                result[key] = block(lines[pos][0])
            else:
                result[key] = None
        return result

    value = block(lines[0][0])
    if pos != len(lines):
        raise YamlError(f"unexpected line: {lines[pos][1]}")
    return value


def find_orchestrator_src(root: Path) -> Path | None:
    candidates = []
    env = os.environ.get("ECC_ORCHESTRATOR_SRC")
    if env:
        candidates.append(Path(env))
    for parent in [root.resolve(), *root.resolve().parents]:
        candidates.append(parent / "openclaw-ecc-orchestrator" / "src")
    for candidate in candidates:
        if (candidate / "openclaw_ecc_orchestrator" / "schemas.py").is_file():
            return candidate
    return None


def check_examples(root: Path, spec_text: str | None) -> list[dict]:
    if spec_text is None:
        return []
    out: list[dict] = []
    body = section(spec_text, "## 8.")
    # section() stops at the next "## " heading, so the 8.x subsections stay in.
    validator = None
    src = find_orchestrator_src(root)
    if src is None:
        print(
            "check_specs: orchestrator source not found; schema validation skipped",
            file=sys.stderr,
        )
    else:
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(src))
        try:
            validator = importlib.import_module(
                "openclaw_ecc_orchestrator.schemas"
            ).validate_work_unit
        except Exception as exc:  # the orchestrator tree may be mid-change
            print(
                f"check_specs: cannot import orchestrator schemas ({type(exc).__name__})",
                file=sys.stderr,
            )
        finally:
            sys.path.pop(0)
    for lang, block in FENCE_RE.findall(body):
        if lang != "yaml":
            continue
        try:
            doc = parse_yaml_subset(block)
        except YamlError as exc:
            out.append(
                finding(
                    "spec-example",
                    SPEC,
                    f"section 8 YAML example does not parse: {exc}",
                )
            )
            continue
        if (
            validator
            and isinstance(doc, dict)
            and "schema_version" in doc
            and "scope" in doc
        ):
            report = validator(doc)
            if not report.ok:
                for error in list(report.errors) + [str(v) for v in report.violations]:
                    out.append(
                        finding(
                            "spec-example",
                            SPEC,
                            f"work unit example fails the schema: {error}",
                        )
                    )
    return out


# -------------------------------------------------------------------- main


def run(root: Path) -> list[dict]:
    spec_text = read(root, SPEC)
    dod_ids: set[str] = set()
    out: list[dict] = []
    if spec_text is not None:
        dod_ids, spec_findings = spec_ids(spec_text)
        out += spec_findings
        out += check_dod_table(
            root, spec_text, {i for i in dod_ids if i.startswith("DOD")}
        )
    docs = delivery_docs(root)
    out += check_todo(root, spec_text, dod_ids)
    out += check_evidence(root, [SPEC] + docs)
    out += check_layout(root, spec_text)
    out += check_chain(root, docs)
    out += check_pins(root, docs)
    out += check_examples(root, spec_text)
    unique = {(f["check"], f["file"], f["message"]): f for f in out}
    return list(unique.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lint the specs and the TODO ledger.")
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument(
        "--print-hash",
        type=Path,
        metavar="FILE",
        help="print the normalized sha256 used by approval pins and exit",
    )
    args = parser.parse_args(argv)
    if args.print_hash:
        print(normalized_hash(args.print_hash.read_bytes()))
        return 0
    findings = run(args.root)
    print(json.dumps(findings, indent=2, sort_keys=True))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
