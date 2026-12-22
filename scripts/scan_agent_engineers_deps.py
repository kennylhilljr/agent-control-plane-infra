#!/usr/bin/env python3
"""Read-only scan for active consumers of the legacy Agent-Engineers repository.

Usage:
    python3 scripts/scan_agent_engineers_deps.py --output FILE [--skip-github]
        [--expect-none] [--accept-permitted-gaps]

The scanner never loads, unloads, enables, disables, edits or kills anything,
never uses sudo, and writes only the --output file. It looks at launchd jobs,
crontabs, login items, background items, running processes, ~/.openclaw, the
local repositories under ~/Documents/GitHub (including the
openclaw-ecc-orchestrator checkout) and the GitHub repository
kennylhilljr/Agent-Engineers (read-only GET calls through the existing gh
login).

Coverage fails closed: every required source is recorded exactly once with
status "scanned", "partial" or a "not scanned (...)" reason, and anything
left unread is listed under that source's "skipped". Matched text, command
lines, crontab lines, environment values and config values are never
recorded; consumers carry the matched search terms, fixed-vocabulary
evidence, a proposed action, the checkpoint to save first and an undo step.

Exit status: 0 on success, 2 when the finished report would leak a
credential-shaped value or a home path (no file is written). With
--expect-none, after writing: 4 when coverage is incomplete, otherwise 3 when
active or possibly active consumers remain, otherwise 5 when permitted root or
admin gaps remain and --accept-permitted-gaps was not given.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC = str(REPO_ROOT / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)
_SCRIPTS = str(REPO_ROOT / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

from check_inventories import credential_strings, looks_like_credential, pointer, redaction_changes  # noqa: E402

from agent_platform.inventory import (  # noqa: E402
    REDACTED,
    CommandResult,
    home_relative,
    redact,
    run_command,
    shorten_file_urls,
)

GITHUB_REPOSITORY = "kennylhilljr/Agent-Engineers"
LEGACY_NAME = "agent-engineers"
ORCHESTRATOR_NAME = "openclaw-ecc-orchestrator"
THIS_REPOSITORY_NAME = "agent-control-plane-infra"

SCANNED = "scanned"
PARTIAL = "partial"
NEEDS_ROOT = "not scanned (needs root)"
NEEDS_ADMIN = "not scanned (needs admin)"
UNAVAILABLE = "not scanned (unavailable)"
SKIPPED_BY_FLAG = "not scanned (skipped by flag)"
STATUSES = (SCANNED, PARTIAL, NEEDS_ROOT, NEEDS_ADMIN, UNAVAILABLE, SKIPPED_BY_FLAG)

REQUIRED_SOURCES = (
    "legacy-identifiers",
    "launchd-user-agents",
    "launchd-global-agents",
    "launchd-daemons",
    "launchctl-list",
    "launchctl-system-domain",
    "user-crontab",
    "system-crontab",
    "root-crontab",
    "login-items",
    "background-task-management",
    "processes",
    "openclaw-files",
    "openclaw-cron",
    "repositories",
    "orchestrator-checkout",
    "github-repository",
    "github-workflows",
    "github-webhooks",
    "github-deploy-keys",
    "github-apps",
)
GITHUB_SOURCES = tuple(name for name in REQUIRED_SOURCES if name.startswith("github-"))
PERMITTED_GAPS = {
    "launchctl-system-domain": NEEDS_ROOT,
    "root-crontab": NEEDS_ROOT,
    "background-task-management": NEEDS_ROOT,
    "github-webhooks": NEEDS_ADMIN,
    "github-deploy-keys": NEEDS_ADMIN,
    "github-apps": NEEDS_ADMIN,
}

ACTIVE = "active"
POSSIBLY_ACTIVE = "possibly-active"
INACTIVE = "inactive"
REFERENCE = "reference"
ACTIVITIES = (ACTIVE, POSSIBLY_ACTIVE, INACTIVE, REFERENCE)
RUNTIME_KINDS = frozenset(
    {
        "launchd-agent",
        "launchd-daemon",
        "launchd-loaded",
        "cron",
        "login-item",
        "background-item",
        "process",
        "openclaw-cron-job",
        "github-workflow",
        "github-webhook",
        "github-deploy-key",
    }
)

BASE_TERMS = ("agent-engineers", "agent_engineers", "agentengineers")
MIN_TERM = 3
MIN_SUBSTRING_TERM = 6
CHUNK_BYTES = 1024 * 1024
MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_LAUNCHER_BYTES = 2 * 1024 * 1024
MAX_PAGES = 50
PER_PAGE = 100

WALK_EXCLUDED = {
    ".git": "history; .git/config, .git/modules/**/config and .gitmodules scanned",
    "node_modules": "dependency folder; links and install metadata scanned",
    ".venv": "dependency folder; links and install metadata scanned",
    "venv": "dependency folder; links and install metadata scanned",
    "__pycache__": "dependency or cache folder",
    ".mypy_cache": "dependency or cache folder",
    ".ruff_cache": "dependency or cache folder",
    ".pytest_cache": "dependency or cache folder",
}
OPENCLAW_TOP_EXCLUDED = {"logs": "OpenClaw log folder", "tmp": "OpenClaw temporary folder"}
OPENCLAW_BACKUPS = "backups"

# The scanner's own files inside this repository match its search terms by
# design; they are references, never consumers.
SCANNER_FILES = frozenset(
    {
        "scripts/scan_agent_engineers_deps.py",
        "tests/test_scan_agent_engineers_deps.py",
        "tests/test_scan_agent_engineers_files.py",
        "tests/test_scan_agent_engineers_github.py",
        "tests/test_agent_engineers_dependency_evidence.py",
    }
)

SOURCE_SUFFIXES = frozenset(
    {".py", ".sh", ".zsh", ".bash", ".js", ".mjs", ".cjs", ".ts", ".rb", ".go", ".rs", ".swift", ".plist"}
)
CONFIG_SUFFIXES = frozenset({".json", ".json5", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env", ".plist", ""})
DOC_SUFFIXES = frozenset({".md", ".rst", ".txt", ".adoc"})
OPENCLAW_DOC_SUFFIXES = frozenset({".md", ".txt", ".log", ".jsonl"})
# Markdown files an agent runtime loads as instructions.
INSTRUCTION_FILES = frozenset(
    {
        "agents.md",
        "claude.md",
        "soul.md",
        "tools.md",
        "identity.md",
        "user.md",
        "heartbeat.md",
        "bootstrap.md",
        "memory.md",
        "skill.md",
        "gemini.md",
    }
)
INACTIVE_WORKFLOW_STATES = frozenset({"disabled_manually", "disabled_inactivity", "disabled_fork", "deleted"})
# Only these failure texts show that a probe lacked privileges. Any other
# failure stays "not scanned (unavailable)", which is not a permitted gap.
PRIVILEGE_MARKERS = (
    "operation not permitted",
    "permission denied",
    "must be run as root",
    "requires root",
    "authorization failed",
    "errauthorizationdenied",
    "system.privilege.admin",
)
SCANNER_NAME = "scan_agent_engineers_deps"
DEPENDENCY_METADATA_SUFFIXES = (".pth", ".egg-link")

_CREDENTIAL_EXTRA = (
    re.compile(r"(?:github_pat_|gho_|ghu_|ghs_|ghr_)[A-Za-z0-9_]{20,}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AKIA[A-Z0-9]{16}"),
)
# A long unbroken run of letters and digits (base64 or hex key material).
# Slug-style names ("agent-engineers-dependencies-2026-12-18") and UUIDs are
# broken up by separators and are not flagged.
_LONG_RUN = re.compile(r"[A-Za-z0-9+=]{24,}")
_BOUNDARY = "A-Za-z0-9_.-"

RunFn = Callable[..., CommandResult]
LocateFn = Callable[[str], "str | None"]


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def is_secret_shaped(text: str) -> bool:
    if text == REDACTED:
        return False
    if looks_like_credential(text) or any(pattern.search(text) for pattern in _CREDENTIAL_EXTRA):
        return True
    for run in _LONG_RUN.findall(text):
        if re.search(r"[0-9]", run) and re.search(r"[A-Za-z]", run):
            return True
    return False


def sanitize_strings(value: Any) -> Any:
    """Replace every credential-shaped string value with <redacted>."""
    if isinstance(value, str):
        return REDACTED if is_secret_shaped(value) else value
    if isinstance(value, dict):
        return {name: sanitize_strings(item) for name, item in value.items()}
    if isinstance(value, list):
        return [sanitize_strings(item) for item in value]
    return value


@dataclass
class Term:
    text: str
    match: str
    pattern: re.Pattern[str] = field(repr=False)
    raw: re.Pattern[bytes] = field(repr=False)


def make_term(text: str) -> Term:
    lowered = text.lower()
    escaped = re.escape(lowered)
    if len(lowered) >= MIN_SUBSTRING_TERM:
        return Term(lowered, "substring", re.compile(escaped), re.compile(escaped.encode()))
    bounded = f"(?<![{_BOUNDARY}]){escaped}(?![{_BOUNDARY}])"
    return Term(lowered, "token", re.compile(bounded), re.compile(bounded.encode()))


@dataclass
class Source:
    name: str
    status: str = SCANNED
    notes: list[str] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)

    def skip(self, path: str, reason: str) -> None:
        self.skipped.append({"path": path, "reason": reason})
        if self.status == SCANNED:
            self.status = PARTIAL

    def record(self) -> dict[str, Any]:
        return {
            "notes": list(self.notes),
            "required": self.name in REQUIRED_SOURCES,
            "skipped": list(self.skipped),
            "source": self.name,
            "status": self.status,
        }


def proposed_action(kind: str, activity: str) -> str:
    if activity in (INACTIVE, REFERENCE):
        return "leave"
    return "disable" if kind in RUNTIME_KINDS else "remove-reference"


def _suffix(name: str) -> str:
    return Path(name).suffix.lower()


def _is_executable(mode: int) -> bool:
    return bool(mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))


def _looks_binary(head: bytes) -> bool:
    return b"\0" in head[:8192]


_OUTPUT_ARGUMENT = re.compile(r"--output(?:=|\s+)\S+")


def _strip_scanner_invocation(command: str) -> str:
    """Remove the scanner's own file name and its --output path from a command line."""
    if SCANNER_NAME not in command.lower():
        return command
    command = _OUTPUT_ARGUMENT.sub("", command)
    return re.sub(re.escape(SCANNER_NAME), "", command, flags=re.IGNORECASE)


def _admin_denied(output: str) -> bool:
    """A GitHub failure that shows missing admin rights, not a rate limit or a bad login."""
    lowered = output.lower()
    if "rate limit" in lowered or "http 401" in lowered:
        return False
    if "http 404" in lowered:
        return True
    return "http 403" in lowered and "admin" in lowered


def _privileged_failure(result: CommandResult) -> bool:
    text = f"{result.stdout}\n{result.stderr}".lower()
    return any(marker in text for marker in PRIVILEGE_MARKERS)


class DependencyScanner:
    def __init__(
        self,
        *,
        run: RunFn | None = None,
        locate: LocateFn | None = None,
        home: Path | None = None,
        system_launchd_agents: Path | None = None,
        system_launchd_daemons: Path | None = None,
        system_crontab: Path | None = None,
        root_crontab: Path | None = None,
        uid: int | None = None,
        own_pid: int | None = None,
        skip_github: bool = False,
    ) -> None:
        self.run: RunFn = run if run is not None else run_command
        self.locate: LocateFn = locate if locate is not None else shutil.which
        self.home = home if home is not None else Path.home()
        self.system_launchd_agents = system_launchd_agents if system_launchd_agents is not None else Path("/Library/LaunchAgents")
        self.system_launchd_daemons = (
            system_launchd_daemons if system_launchd_daemons is not None else Path("/Library/LaunchDaemons")
        )
        self.system_crontab = system_crontab if system_crontab is not None else Path("/etc/crontab")
        self.root_crontab = root_crontab if root_crontab is not None else Path("/usr/lib/cron/tabs/root")
        self.uid = uid if uid is not None else os.getuid()
        self.own_pid = own_pid if own_pid is not None else os.getpid()
        self.skip_github = skip_github
        self._reset()

    def _reset(self) -> None:
        self.terms: list[Term] = [make_term(term) for term in BASE_TERMS]
        self.dropped_term_count = 0
        self.commands: list[str] = []
        self.notes: list[str] = []
        self.excluded: dict[tuple[str, str], None] = {}
        self.sources: dict[str, Source] = {}
        self.consumers: list[dict[str, Any]] = []
        self.github_repository: dict[str, Any] = {}
        self.user_loaded: set[str] | None = None
        self.system_loaded: set[str] | None = None
        self.reported_labels: set[str] = set()
        self.repo_skips: dict[str, int] = {}
        self.walked_real: set[str] = set()

    # ------------------------------------------------------------------ helpers

    @property
    def github_root(self) -> Path:
        return self.home / "Documents" / "GitHub"

    def display(self, path: Path | str) -> str:
        """A path as it appears in evidence: home-relative where possible."""
        text = str(path)
        home = str(self.home).rstrip("/")
        if text == home:
            return "~"
        if text.startswith(home + "/"):
            return "~" + text[len(home) :]
        return text

    def source(self, name: str) -> Source:
        if name not in self.sources:
            self.sources[name] = Source(name)
        return self.sources[name]

    def command(self, text: str) -> None:
        if text not in self.commands:
            self.commands.append(text)

    def exclude(self, path: str, reason: str) -> None:
        self.excluded[(path, reason)] = None

    def execute(self, argv: tuple[str, ...], timeout: float = 5.0) -> CommandResult:
        self.command(" ".join(argv))
        return self.run(argv, timeout=timeout)

    def matched_terms(self, text: str) -> list[str]:
        lowered = text.lower()
        return sorted({term.text for term in self.terms if term.pattern.search(lowered)})

    def matched_terms_bytes(self, data: bytes) -> list[str]:
        lowered = data.lower()
        return sorted({term.text for term in self.terms if term.raw.search(lowered)})

    def add_consumer(
        self,
        *,
        kind: str,
        identifier: str,
        source: str,
        terms: Iterable[str],
        activity: str,
        evidence: Iterable[str],
        description: str,
        undo: str,
        checkpoint: str,
    ) -> None:
        self.consumers.append(
            {
                "activity": activity,
                "checkpoint": checkpoint,
                "description": description,
                "evidence": sorted(set(evidence)),
                "identifier": identifier,
                "kind": kind,
                "matched_terms": sorted(set(terms)),
                "proposed_action": proposed_action(kind, activity),
                "source": source,
                "undo": undo,
            }
        )

    # --------------------------------------------------------------- terms

    def legacy_checkout(self) -> Path | None:
        try:
            children = sorted(self.github_root.iterdir())
        except OSError:
            return None
        for child in children:
            if child.name.lower() == LEGACY_NAME and child.is_dir() and not child.is_symlink():
                return child
        return None

    def discover_terms(self) -> None:
        src = self.source("legacy-identifiers")
        checkout = self.legacy_checkout()
        if checkout is None:
            src.status = UNAVAILABLE
            src.notes.append("legacy checkout not found; only the base terms apply")
            return
        found: set[str] = set()
        pyproject = checkout / "pyproject.toml"
        self.command(f"read {self.display(pyproject)}")
        if pyproject.exists():
            try:
                data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
                src.skip(self.display(pyproject), "unreadable or malformed")
            else:
                project = data.get("project")
                if isinstance(project, dict):
                    if isinstance(project.get("name"), str):
                        found.add(project["name"])
                    scripts = project.get("scripts")
                    if isinstance(scripts, dict):
                        found.update(name for name in scripts if isinstance(name, str))
        package = checkout / "package.json"
        self.command(f"read {self.display(package)}")
        if package.exists():
            try:
                payload = json.loads(package.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError
            except (OSError, UnicodeDecodeError, ValueError):
                src.skip(self.display(package), "unreadable or malformed")
            else:
                if isinstance(payload.get("name"), str):
                    found.add(payload["name"])
                bins = payload.get("bin")
                if isinstance(bins, dict):
                    found.update(name for name in bins if isinstance(name, str))
                elif isinstance(bins, str):
                    found.add(Path(bins).stem)
        self.command(f"read {self.display(checkout)}/**/*.plist Label")
        for root, dirs, files in os.walk(checkout, onerror=lambda error: src.skip(self.display(error.filename), "unreadable")):
            dirs[:] = [name for name in dirs if name not in WALK_EXCLUDED]
            for name in files:
                if _suffix(name) != ".plist":
                    continue
                path = Path(root) / name
                try:
                    with path.open("rb") as handle:
                        plist = plistlib.load(handle)
                except (OSError, plistlib.InvalidFileException, ValueError):
                    src.skip(self.display(path), "unreadable or malformed")
                    continue
                if isinstance(plist, dict) and isinstance(plist.get("Label"), str):
                    found.add(plist["Label"])
        bin_dir = checkout / "bin"
        if bin_dir.is_dir():
            self.command(f"list {self.display(bin_dir)}")
            try:
                found.update(child.name for child in bin_dir.iterdir() if not child.name.startswith("."))
            except OSError:
                src.skip(self.display(bin_dir), "unreadable")
        known = {term.text for term in self.terms}
        for name in sorted(found):
            lowered = name.strip().lower()
            if len(lowered) < MIN_TERM:
                self.dropped_term_count += 1
                if "identifiers under 3 characters cannot be searched" not in src.notes:
                    src.notes.append("identifiers under 3 characters cannot be searched")
                continue
            if lowered not in known:
                known.add(lowered)
                self.terms.append(make_term(lowered))

    # --------------------------------------------------------------- launchd

    def load_launchctl_list(self) -> None:
        src = self.source("launchctl-list")
        result = self.execute(("launchctl", "list"))
        if result.returncode != 0:
            src.status = UNAVAILABLE
            return
        labels: set[str] = set()
        for line in result.stdout.splitlines()[1:]:
            parts = line.split("\t") if "\t" in line else line.split()
            if len(parts) >= 3 and parts[-1].strip():
                labels.add(parts[-1].strip())
        if not labels:
            src.skip("launchctl list", "no labels parsed")
        self.user_loaded = labels

    def load_launchctl_system(self) -> None:
        src = self.source("launchctl-system-domain")
        result = self.execute(("launchctl", "print", "system"))
        if result.returncode != 0:
            src.status = NEEDS_ROOT if _privileged_failure(result) else UNAVAILABLE
            return
        labels: set[str] = set()
        inside = False
        depth = 0
        for line in result.stdout.splitlines():
            stripped = line.strip()
            if not inside:
                if stripped == "services = {":
                    inside = True
                    depth = 1
                continue
            if stripped.endswith("{"):
                depth += 1
                continue
            if stripped == "}":
                depth -= 1
                if depth == 0:
                    inside = False
                continue
            parts = stripped.split()
            if len(parts) >= 3:
                labels.add(parts[-1])
        if not labels:
            src.skip("launchctl print system", "no service labels parsed")
        self.system_loaded = labels

    def scan_launchd_folder(self, name: str, folder: Path, kind: str, domain: str) -> None:
        src = self.source(name)
        self.command(f"read {self.display(folder)}/*.plist")
        if not folder.exists():
            src.notes.append("folder absent")
            return
        try:
            entries = sorted(folder.glob("*.plist"))
        except OSError:
            src.status = PARTIAL
            src.skip(self.display(folder), "unreadable")
            return
        loaded = self.system_loaded if domain == "system" else self.user_loaded
        for path in entries:
            shown = self.display(path)
            try:
                raw = path.read_bytes()
            except OSError:
                src.skip(shown, "unreadable")
                continue
            try:
                plist = plistlib.loads(raw)
                if not isinstance(plist, dict):
                    raise ValueError
            except Exception:
                terms = self.matched_terms_bytes(raw)
                if terms:
                    self.add_consumer(
                        kind=kind,
                        identifier=path.name,
                        source=name,
                        terms=terms,
                        activity=POSSIBLY_ACTIVE,
                        evidence=["plist did not parse"],
                        description=f"{kind} plist that did not parse",
                        undo=self._launchd_undo(domain, shown, path.stem),
                        checkpoint="copy of the plist",
                    )
                continue
            self._check_job(name, kind, domain, shown, path.name, plist, loaded)

    def _check_job(
        self,
        name: str,
        kind: str,
        domain: str,
        shown: str,
        filename: str,
        plist: dict[str, Any],
        loaded: set[str] | None,
    ) -> None:
        texts: list[str] = []
        for key in ("Label", "Program", "WorkingDirectory", "StandardOutPath", "StandardErrorPath"):
            if isinstance(plist.get(key), str):
                texts.append(plist[key])
        arguments = plist.get("ProgramArguments")
        if isinstance(arguments, list):
            texts.extend(str(item) for item in arguments)
        environment = plist.get("EnvironmentVariables")
        if isinstance(environment, dict):
            for key, value in environment.items():
                texts.extend((str(key), str(value)))
        terms = sorted({term for text in texts for term in self.matched_terms(text)})
        if not terms:
            return
        label = plist.get("Label") if isinstance(plist.get("Label"), str) else filename
        assert isinstance(label, str)
        self.reported_labels.add(label)
        evidence: list[str] = []
        schedule = [key for key in ("RunAtLoad", "KeepAlive", "StartInterval", "StartCalendarInterval") if plist.get(key)]
        evidence.extend(schedule)
        disabled = plist.get("Disabled") is True
        if disabled:
            evidence.append("Disabled key is true")
        if loaded is None:
            evidence.append("load state unknown")
            activity = POSSIBLY_ACTIVE
        elif label in loaded:
            evidence.append("loaded in launchctl list" if domain != "system" else "loaded in launchctl print system")
            activity = ACTIVE
        elif disabled:
            activity = INACTIVE
        else:
            activity = POSSIBLY_ACTIVE
        program = plist.get("Program")
        if not isinstance(program, str) and isinstance(arguments, list) and arguments:
            program = str(arguments[0])
        runs = Path(program).name if isinstance(program, str) and program else "an unspecified program"
        description = f"{kind} running {runs}"
        if schedule:
            description += " (" + ", ".join(schedule) + ")"
        self.add_consumer(
            kind=kind,
            identifier=label,
            source=name,
            terms=terms,
            activity=activity,
            evidence=evidence,
            description=description,
            undo=self._launchd_undo(domain, shown, label),
            checkpoint="copy of the plist",
        )

    def _launchd_undo(self, domain: str, shown: str, label: str) -> str:
        if domain == "user":
            return (
                f"launchctl bootstrap gui/{self.uid} {shown}, then launchctl enable gui/{self.uid}/{label} "
                "if it was disabled by label"
            )
        if domain == "global":
            return (
                f"restore the plist to {shown} if it was moved, "
                f"then launchctl bootstrap gui/{self.uid} {shown} (as the logged-in user)"
            )
        return f"restore the plist to {shown} if it was moved, then sudo launchctl bootstrap system {shown} (operator)"

    def report_loaded_only(self) -> None:
        for labels, domain in ((self.user_loaded, "gui"), (self.system_loaded, "system")):
            if labels is None:
                continue
            name = "launchctl-list" if domain == "gui" else "launchctl-system-domain"
            target = f"gui/{self.uid}" if domain == "gui" else "system"
            prefix = "" if domain == "gui" else "sudo "
            for label in sorted(labels):
                if label in self.reported_labels:
                    continue
                terms = self.matched_terms(label)
                if not terms:
                    continue
                self.reported_labels.add(label)
                self.add_consumer(
                    kind="launchd-loaded",
                    identifier=label,
                    source=name,
                    terms=terms,
                    activity=ACTIVE,
                    evidence=["loaded in launchctl list" if domain == "gui" else "loaded in launchctl print system"],
                    description=f"loaded launchd job in the {target} domain with no plist in the scanned folders",
                    undo=(
                        f"recreate the job from the saved {prefix}launchctl print {target}/{label} output "
                        f"and {prefix}launchctl bootstrap {target} with it"
                    ),
                    checkpoint=f"output of {prefix}launchctl print {target}/{label} saved outside the repository",
                )

    # ------------------------------------------------------------------ cron

    def _cron_lines(self, name: str, text: str, kind_label: str, undo: str, checkpoint: str) -> None:
        for number, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            terms = self.matched_terms(stripped)
            if not terms:
                continue
            commented = stripped.startswith("#")
            self.add_consumer(
                kind="cron",
                identifier=f"{kind_label} line {number}",
                source=name,
                terms=terms,
                activity=INACTIVE if commented else ACTIVE,
                evidence=["commented line" if commented else "scheduled line"],
                description=f"{kind_label} entry (text not recorded)",
                undo=undo,
                checkpoint=checkpoint,
            )

    def scan_user_crontab(self) -> None:
        src = self.source("user-crontab")
        result = self.execute(("crontab", "-l"))
        if result.returncode != 0:
            if "no crontab" in result.stderr.lower():
                src.notes.append("no crontab")
            else:
                src.status = UNAVAILABLE
            return
        self._cron_lines(
            "user-crontab",
            result.stdout,
            "crontab",
            "crontab <copy saved with crontab -l before the change>",
            "output of crontab -l saved outside the repository",
        )

    def scan_crontab_file(self, name: str, path: Path, label: str, undo: str, checkpoint: str) -> None:
        src = self.source(name)
        self.command(f"read {path}")
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            src.notes.append("file absent")
            return
        except PermissionError:
            if name == "root-crontab":
                src.status = NEEDS_ROOT
            else:
                src.skip(str(path), "unreadable")
            return
        except OSError:
            src.skip(str(path), "unreadable")
            return
        self._cron_lines(name, text, label, undo, checkpoint)

    # ----------------------------------------------------------- login items

    def scan_login_items(self) -> None:
        src = self.source("login-items")
        script = (
            "JSON.stringify(Application('System Events').loginItems().map(function(i){return {name: i.name(), path: i.path()};}))"
        )
        self.command("osascript -l JavaScript (System Events login items: name and path)")
        result = self.run(("osascript", "-l", "JavaScript", "-e", script), timeout=10.0)
        if result.timed_out or result.returncode != 0:
            src.status = UNAVAILABLE
            src.notes.append("osascript failed or timed out")
            return
        try:
            items = json.loads(result.stdout or "[]")
            if not isinstance(items, list):
                raise ValueError
        except ValueError:
            src.status = UNAVAILABLE
            src.notes.append("osascript output was not a JSON list")
            return
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                src.skip(f"login item {index}", "malformed entry")
                continue
            name = item.get("name") if isinstance(item.get("name"), str) else f"login item {index}"
            assert isinstance(name, str)
            path_text = item.get("path") if isinstance(item.get("path"), str) else ""
            assert isinstance(path_text, str)
            evidence: list[str] = []
            terms = set(self.matched_terms(name))
            path_terms = self.matched_terms(path_text)
            if path_terms:
                evidence.append("match in path")
                terms.update(path_terms)
            if path_text:
                target_terms = self._login_target_terms(Path(path_text), src)
                if target_terms:
                    evidence.append("match in target")
                    terms.update(target_terms)
            if not terms:
                continue
            self.add_consumer(
                kind="login-item",
                identifier=name,
                source="login-items",
                terms=terms,
                activity=ACTIVE,
                evidence=evidence or ["match in name"],
                description=f"login item opening {Path(path_text).name or 'an unknown target'}",
                undo="re-add it in System Settings, General, Login Items",
                checkpoint="note of the login item path saved outside the repository",
            )

    def _login_target_terms(self, path: Path, src: Source) -> list[str]:
        try:
            if path.suffix.lower() == ".app" and path.is_dir():
                info = path / "Contents" / "Info.plist"
                with info.open("rb") as handle:
                    plist = plistlib.load(handle)
                texts = [str(plist.get(key, "")) for key in ("CFBundleExecutable", "CFBundleIdentifier")]
                return sorted({term for text in texts for term in self.matched_terms(text)})
            if path.is_file():
                if path.stat().st_size > MAX_LAUNCHER_BYTES:
                    src.skip(self.display(path), "over size limit")
                    return []
                return self.matched_terms_bytes(path.read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError):
            src.skip(self.display(path), "unreadable")
        return []

    # ---------------------------------------------------- background items

    def scan_background_items(self) -> None:
        src = self.source("background-task-management")
        if self.locate("sfltool") is None:
            src.status = UNAVAILABLE
            src.notes.append("sfltool not found")
            return
        result = self.execute(("sfltool", "dumpbtm"), timeout=10.0)
        if result.timed_out:
            src.status = UNAVAILABLE
            return
        if result.returncode != 0:
            src.status = NEEDS_ROOT if _privileged_failure(result) else UNAVAILABLE
            return
        blocks = re.split(r"\n\s*\n", result.stdout)
        for number, block in enumerate(blocks, start=1):
            terms = self.matched_terms(block)
            if not terms:
                continue
            self.add_consumer(
                kind="background-item",
                identifier=f"btm item {number}",
                source="background-task-management",
                terms=terms,
                activity=POSSIBLY_ACTIVE,
                evidence=["listed by sfltool dumpbtm"],
                description="background task management item (text not recorded)",
                undo="turn it back on in System Settings, General, Login Items, Allow in the Background",
                checkpoint="output of sfltool dumpbtm saved outside the repository",
            )

    # ------------------------------------------------------------- processes

    def scan_processes(self) -> None:
        src = self.source("processes")
        result = self.execute(("ps", "-axww", "-o", "pid=,ppid=,command="))
        if result.returncode != 0:
            src.status = UNAVAILABLE
            return
        table: dict[int, tuple[int, str]] = {}
        for line in result.stdout.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
                continue
            table[int(parts[0])] = (int(parts[1]), parts[2])
        if self.own_pid not in table:
            src.skip("ps", "scanner's own process not listed; the process table may be incomplete")
        # The scanner itself is skipped. Its ancestors (the shell or agent that
        # started it) are still checked, with the scanner's own file name
        # removed from their command lines first, so starting the scan does not
        # report itself while a launcher that names Agent-Engineers is kept.
        ancestors: set[int] = set()
        current: int | None = table.get(self.own_pid, (0, ""))[0]
        while current is not None and current not in ancestors and current > 0:
            ancestors.add(current)
            parent = table.get(current)
            current = parent[0] if parent else None
        for pid in sorted(table):
            if pid == self.own_pid:
                continue
            command = table[pid][1]
            if pid in ancestors:
                command = _strip_scanner_invocation(command)
            executable = command.split()[0] if command.split() else ""
            terms = self.matched_terms(command)
            if not terms:
                continue
            evidence = ["running process"]
            if pid in ancestors:
                evidence.append("ancestor of the scanner")
            if not self.matched_terms(executable):
                evidence.append("match in arguments (not recorded)")
            self.add_consumer(
                kind="process",
                identifier=f"pid {pid}",
                source="processes",
                terms=terms,
                activity=ACTIVE,
                evidence=evidence,
                description=f"running process {Path(executable).name or 'unknown'}",
                undo="start it again with the saved command line from the saved working directory, or from its launcher",
                checkpoint="ps -o command= output and lsof -a -p <pid> -d cwd output for the pid saved outside the repository",
            )

    # ------------------------------------------------------------ file walks

    def match_file(self, path: Path, src: Source, size: int) -> tuple[list[str], bool] | None:
        """Search a file in overlapping chunks. Returns (terms, binary) or None when unread."""
        if size > MAX_FILE_BYTES:
            src.skip(self.display(path), "over size limit")
            return None
        overlap = max((len(term.text) for term in self.terms), default=1)
        found: set[str] = set()
        binary = False
        tail = b""
        first = True
        try:
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    if first:
                        binary = _looks_binary(chunk)
                        first = False
                    window = tail + chunk
                    found.update(self.matched_terms_bytes(window))
                    tail = window[-overlap:]
        except OSError:
            src.skip(self.display(path), "unreadable")
            return None
        return sorted(found), binary

    def walk(
        self,
        root: Path,
        src: Source,
        visit: Callable[[Path, str, list[str], list[str]], None],
        *,
        shown_root: Path | None = None,
        top_excluded: dict[str, str] | None = None,
        skip_counter: str | None = None,
    ) -> None:
        """Walk root without following symlinks; symlinked folders outside root are walked once."""
        top_excluded = top_excluded or {}
        shown_root = shown_root or root
        base_skips = len(src.skipped)
        try:
            real_root = os.path.realpath(root)
        except OSError:
            real_root = str(root)
        self.walked_real.add(real_root)
        pending: list[tuple[Path, Path, str]] = [(root, shown_root, real_root)]
        while pending:
            walk_root, walk_shown, walk_real = pending.pop(0)

            def onerror(error: OSError, walk_root: Path = walk_root) -> None:
                src.skip(self.display(error.filename or walk_root), "unreadable folder")

            for current, dirs, files in os.walk(walk_root, onerror=onerror, followlinks=False):
                current_path = Path(current)
                relative = current_path.relative_to(walk_root)
                at_top = walk_root == root and relative == Path(".")
                keep: list[str] = []
                for name in sorted(dirs):
                    child = current_path / name
                    if name in WALK_EXCLUDED:
                        self.exclude(name, WALK_EXCLUDED[name])
                        if name == ".git":
                            files.append(".git/config")
                            if child.is_dir() and not child.is_symlink():
                                files.extend(self._submodule_git_configs(child, src))
                        elif child.is_symlink():
                            self._link_terms(child, walk_shown / relative / name, src, visit)
                            self._linked_dependency_folder(child, walk_shown / relative / name, src, visit)
                        else:
                            self._dependency_links(child, walk_shown / relative / name, src, visit)
                        continue
                    if at_top and name in top_excluded:
                        self.exclude(self.display(child), top_excluded[name])
                        continue
                    if name == OPENCLAW_BACKUPS and top_excluded:
                        self.exclude(self.display(child), "OpenClaw backup folder")
                        continue
                    if child.is_symlink():
                        files.append(name)
                        continue
                    keep.append(name)
                dirs[:] = keep
                files_sorted = sorted(set(files))
                shown_dir = walk_shown / relative if relative != Path(".") else walk_shown
                for name in files_sorted:
                    path = current_path / name
                    shown_path = shown_dir / name
                    if path.is_symlink():
                        self._visit_symlink(path, shown_path, src, visit, pending, walk_real)
                        continue
                    visit(path, self.display(shown_path), [], [])
        if skip_counter is not None:
            self.repo_skips[skip_counter] = self.repo_skips.get(skip_counter, 0) + len(src.skipped) - base_skips

    def _submodule_git_configs(self, git_dir: Path, src: Source) -> list[str]:
        """Return the .git/modules/**/config files of a repository's submodule git directories, relative to its folder."""
        modules = git_dir / "modules"
        if modules.is_symlink():
            src.skip(self.display(modules), "symlinked submodule folder; not followed")
            return []
        if not modules.is_dir():
            return []

        def onerror(error: OSError) -> None:
            src.skip(self.display(Path(error.filename or modules)), "unreadable folder")

        found: list[str] = []
        for current, dirs, files in os.walk(modules, onerror=onerror, followlinks=False):
            if "HEAD" in files:
                if "config" in files:
                    found.append(".git/" + Path(current, "config").relative_to(git_dir).as_posix())
                # Only nested submodules matter inside a git directory; never walk objects, refs, logs or hooks.
                dirs[:] = [name for name in dirs if name == "modules"]
            # Submodule names may contain slashes, so keep descending, but never through a symlink.
            for name in dirs:
                if Path(current, name).is_symlink():
                    src.skip(self.display(Path(current, name)), "symlinked submodule folder; not followed")
        return sorted(found)

    def _link_terms(
        self,
        link: Path,
        shown: Path,
        src: Source,
        visit: Callable[[Path, str, list[str], list[str]], None],
    ) -> None:
        """Report a dependency symlink whose target text or resolved path names a search term."""
        try:
            target = os.readlink(link)
            real = os.path.realpath(link)
        except OSError:
            src.skip(self.display(shown), "unreadable symlink")
            return
        terms = sorted(set(self.matched_terms(target)) | set(self.matched_terms(real)))
        if terms:
            visit(link, self.display(shown), terms, ["symlink target", "dependency link"])

    def _linked_dependency_folder(
        self,
        link: Path,
        shown: Path,
        src: Source,
        visit: Callable[[Path, str, list[str], list[str]], None],
    ) -> None:
        """Check the links and install metadata inside the folder a symlinked dependency folder points to."""
        try:
            real = os.path.realpath(link)
        except OSError:
            src.skip(self.display(shown), "unresolved symlink")
            return
        if not os.path.isdir(real):
            return
        self._dependency_links(Path(real), shown, src, visit, layout=link.name)

    def _dependency_links(
        self,
        folder: Path,
        shown: Path,
        src: Source,
        visit: Callable[[Path, str, list[str], list[str]], None],
        layout: str | None = None,
    ) -> None:
        """Check the links and install metadata inside a skipped dependency folder.

        layout is the folder's role ("node_modules", ".venv" or "venv"); it
        defaults to the folder name and differs when a symlinked dependency
        folder resolves to a folder with another name.

        npm links (node_modules/<name> or node_modules/@scope/<name> symlinks)
        and editable Python installs (.pth, .egg-link and direct_url.json in
        site-packages) can point at the legacy checkout without any file in
        the repository itself naming it.
        """
        candidates: list[Path] = []
        layout = layout or folder.name
        try:
            if layout == "node_modules":
                for entry in folder.iterdir():
                    candidates.append(entry)
                    if entry.name.startswith("@") and entry.is_dir() and not entry.is_symlink():
                        candidates.extend(entry.iterdir())
            elif layout in (".venv", "venv"):
                for site in folder.glob("lib/python*/site-packages"):
                    for entry in site.iterdir():
                        if entry.name.endswith(DEPENDENCY_METADATA_SUFFIXES) or entry.is_symlink():
                            candidates.append(entry)
                        elif entry.name.endswith(".dist-info") and (entry / "direct_url.json").is_file():
                            candidates.append(entry / "direct_url.json")
        except OSError:
            src.skip(self.display(shown), "unreadable folder")
            return
        for entry in sorted(candidates):
            shown_entry = shown / entry.relative_to(folder)
            if entry.is_symlink():
                self._link_terms(entry, shown_entry, src, visit)
            elif entry.is_file() and (entry.name.endswith(DEPENDENCY_METADATA_SUFFIXES) or entry.name == "direct_url.json"):
                visit(entry, self.display(shown_entry), [], [])

    def _visit_symlink(
        self,
        path: Path,
        shown_path: Path,
        src: Source,
        visit: Callable[[Path, str, list[str], list[str]], None],
        pending: list[tuple[Path, Path, str]],
        walk_real: str,
    ) -> None:
        try:
            target = os.readlink(path)
        except OSError:
            src.skip(self.display(shown_path), "unreadable symlink")
            return
        target_terms = self.matched_terms(target)
        if target_terms:
            visit(path, self.display(shown_path), target_terms, ["symlink target"])
        try:
            real = os.path.realpath(path)
        except OSError:
            src.skip(self.display(shown_path), "unresolved symlink")
            return
        if not os.path.exists(real):
            return
        if os.path.isdir(real):
            covered = any(real == done or real.startswith(done.rstrip("/") + "/") for done in self.walked_real)
            if covered:
                return
            if any(done.startswith(real.rstrip("/") + "/") for done in self.walked_real):
                src.skip(self.display(shown_path), "symlink to a folder above a scanned root")
                return
            self.walked_real.add(real)
            pending.append((Path(real), shown_path, real))
            return
        if not (real == walk_real or real.startswith(walk_real.rstrip("/") + "/")):
            visit(Path(real), self.display(shown_path), [], ["symlinked file"])

    # -------------------------------------------------------- openclaw files

    def scan_openclaw_files(self) -> None:
        src = self.source("openclaw-files")
        root = self.home / ".openclaw"
        if not root.is_dir():
            src.status = UNAVAILABLE
            src.notes.append("~/.openclaw not found")
            return
        self.command("read ~/.openclaw/** (except logs/, tmp/ and backups folders)")
        self.walked_real.add(os.path.realpath(root))

        def visit(path: Path, shown: str, extra_terms: list[str], extra_evidence: list[str]) -> None:
            terms: list[str] = list(extra_terms)
            binary = False
            executable = False
            if not extra_terms or "symlinked file" in extra_evidence:
                try:
                    info = path.stat()
                except OSError:
                    src.skip(shown, "unreadable")
                    return
                if not stat.S_ISREG(info.st_mode):
                    return
                executable = _is_executable(info.st_mode)
                result = self.match_file(path, src, info.st_size)
                if result is None:
                    return
                terms, binary = result
            if not terms:
                return
            relative = shown[len("~/.openclaw/") :] if shown.startswith("~/.openclaw/") else shown
            suffix = _suffix(path.name)
            evidence = list(extra_evidence)
            if relative.startswith("hooks/"):
                kind = "openclaw-hook"
                activity = POSSIBLY_ACTIVE
                evidence.append("hook file")
            else:
                kind = "openclaw-config"
                if executable:
                    activity = POSSIBLY_ACTIVE
                    evidence.append("executable bit")
                elif binary:
                    activity = POSSIBLY_ACTIVE
                    evidence.append("binary file")
                elif path.name.lower() in INSTRUCTION_FILES or "/skills/" in f"/{relative}":
                    activity = POSSIBLY_ACTIVE
                    evidence.append("agent instruction file")
                elif suffix in OPENCLAW_DOC_SUFFIXES:
                    activity = REFERENCE
                    evidence.append("documentation or transcript")
                else:
                    activity = POSSIBLY_ACTIVE
                    evidence.append("config or unclassified file")
            self.add_consumer(
                kind=kind,
                identifier=shown,
                source="openclaw-files",
                terms=terms,
                activity=activity,
                evidence=evidence,
                description=f"{kind} file mentioning Agent-Engineers (text not recorded)",
                undo="restore ~/.openclaw from the agent-platform backup checkpoint taken before the change",
                checkpoint="agent-platform backup of ~/.openclaw",
            )

        self.walk(root, src, visit, top_excluded=dict(OPENCLAW_TOP_EXCLUDED))

    # --------------------------------------------------------- openclaw cron

    def scan_openclaw_cron(self) -> None:
        src = self.source("openclaw-cron")
        if self.locate("openclaw") is None:
            src.status = UNAVAILABLE
            src.notes.append("openclaw not found")
            return
        result = self.execute(("openclaw", "cron", "list", "--all", "--json", "--timeout", "15000"), timeout=25.0)
        if result.returncode != 0 or result.timed_out:
            src.status = UNAVAILABLE
            return
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            payload = None
        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list) or not all(isinstance(job, dict) for job in jobs):
            src.status = UNAVAILABLE
            src.notes.append("unexpected payload shape")
            return
        assert isinstance(payload, dict)
        total = payload.get("total")
        if isinstance(total, int) and not isinstance(total, bool) and total > len(jobs):
            src.skip("openclaw cron list", "fewer jobs returned than total")
        for index, job in enumerate(jobs, start=1):
            terms = self.matched_terms(json.dumps(job, sort_keys=True))
            if not terms:
                continue
            job_id = job.get("id")
            identifier = f"job {job_id if isinstance(job_id, (str, int)) else index}"
            if isinstance(job.get("name"), str):
                identifier += f" {job['name']}"
            enabled = job.get("enabled")
            activity = ACTIVE if enabled is True else INACTIVE if enabled is False else POSSIBLY_ACTIVE
            self.add_consumer(
                kind="openclaw-cron-job",
                identifier=identifier,
                source="openclaw-cron",
                terms=terms,
                activity=activity,
                evidence=["enabled" if enabled is True else "disabled" if enabled is False else "enabled state unknown"],
                description="OpenClaw cron job whose definition mentions Agent-Engineers (fields not recorded)",
                undo="re-enable the job with the OpenClaw cron CLI, or restore ~/.openclaw from the pre-change backup checkpoint",
                checkpoint="agent-platform backup of ~/.openclaw",
            )

    # ---------------------------------------------------------- repositories

    def _repository_activity(self, folder: str, relative: str, suffix: str, executable: bool, binary: bool) -> tuple[str, str]:
        parts = relative.split("/")
        name = parts[-1].lower()
        if folder == THIS_REPOSITORY_NAME and relative in SCANNER_FILES:
            return REFERENCE, "the dependency scanner itself"
        if relative.startswith(".github/workflows/"):
            return ACTIVE, "workflow file"
        if relative in (".git/config", ".gitmodules") or (relative.startswith(".git/modules/") and relative.endswith("/config")):
            return ACTIVE, "git remote or submodule"
        if executable:
            return ACTIVE, "executable bit"
        if suffix in SOURCE_SUFFIXES:
            return ACTIVE, "source file"
        if binary:
            return POSSIBLY_ACTIVE, "binary file"
        if suffix == ".json" and "inventories" in parts[:-1]:
            return REFERENCE, "committed evidence"
        if name in INSTRUCTION_FILES:
            return POSSIBLY_ACTIVE, "agent instruction file"
        if suffix in DOC_SUFFIXES or name.startswith("license"):
            return REFERENCE, "documentation"
        return POSSIBLY_ACTIVE, "config or unclassified file"

    def scan_repositories(self) -> None:
        src = self.source("repositories")
        root = self.github_root
        if not root.is_dir():
            src.status = UNAVAILABLE
            src.notes.append("~/Documents/GitHub not found")
            return
        self.command("read ~/Documents/GitHub/*/** (plus .git/config, .git/modules/**/config and .gitmodules of each repository)")
        self.walked_real.add(os.path.realpath(root))
        try:
            children = sorted(root.iterdir())
        except OSError:
            src.status = UNAVAILABLE
            return
        for child in children:
            if child.name.lower() == LEGACY_NAME:
                self.exclude(self.display(child), "the repository being retired")
                continue
            folder = child.name

            def visit(
                path: Path,
                shown: str,
                extra_terms: list[str],
                extra_evidence: list[str],
                folder: str = folder,
            ) -> None:
                terms = list(extra_terms)
                binary = False
                executable = False
                if not extra_terms or "symlinked file" in extra_evidence:
                    try:
                        info = path.stat()
                    except OSError:
                        src.skip(shown, "unreadable")
                        return
                    if not stat.S_ISREG(info.st_mode):
                        return
                    executable = _is_executable(info.st_mode)
                    result = self.match_file(path, src, info.st_size)
                    if result is None:
                        return
                    terms, binary = result
                if not terms:
                    return
                prefix = self.display(root) + "/"
                identifier = shown[len(prefix) :] if shown.startswith(prefix) else shown
                relative = identifier.split("/", 1)[1] if "/" in identifier else identifier
                activity, reason = self._repository_activity(folder, relative, _suffix(path.name), executable, binary)
                undo = "git revert the commit that removed the reference"
                checkpoint = "none (the change is a git commit)"
                if "/.git/modules/" in f"/{identifier}" and identifier.endswith("/config"):
                    # Git does not track a submodule's own config either. Commands run in the parent repository
                    # would read and restore the parent's config, so both steps name this file explicitly.
                    undo = (
                        "from the saved output, git config --file <this config file> remote.<name>.url <url>; "
                        "for any other setting, restore this config file from the saved copy"
                    )
                    checkpoint = (
                        "output of git config --file <this config file> --get-regexp '^(remote|submodule)\\.' "
                        "and a copy of this config file, saved outside the repository in files only you can read "
                        "(mode 0600; URLs can hold credentials)"
                    )
                elif f"/{identifier}".endswith("/.git/config"):
                    # Git does not track its own config, in the repository or in a nested clone.
                    undo = (
                        "from the saved output, git remote add <name> <url> or git config submodule.<name>.url <url>; "
                        "for any other setting, restore it from the saved copy"
                    )
                    checkpoint = (
                        "output of git remote -v and git config --get-regexp '^(remote|submodule)\\.' "
                        "and a copy of .git/config, saved outside the repository in files only you can read (mode 0600; "
                        "URLs can hold credentials)"
                    )
                self.add_consumer(
                    kind="repository-reference",
                    identifier=identifier,
                    source="repositories",
                    terms=terms,
                    activity=activity,
                    evidence=[reason, *extra_evidence],
                    description=f"{reason} in {folder} mentioning Agent-Engineers (text not recorded)",
                    undo=undo,
                    checkpoint=checkpoint,
                )

            if child.is_symlink():
                self.exclude(self.display(child), "symlinked folder; its target is scanned if it is a folder")
                self.walk_symlinked_root(child, src, visit, folder)
                continue
            if child.is_dir():
                self.walk(child, src, visit, skip_counter=folder)
            elif child.is_file():
                visit(child, self.display(child), [], [])

    def walk_symlinked_root(
        self,
        child: Path,
        src: Source,
        visit: Callable[[Path, str, list[str], list[str]], None],
        folder: str,
    ) -> None:
        try:
            real = Path(os.path.realpath(child))
        except OSError:
            src.skip(self.display(child), "unresolved symlink")
            return
        if real.is_dir():
            self.walk(real, src, visit, shown_root=child, skip_counter=folder)
        elif not real.exists():
            src.skip(self.display(child), "broken symlink")

    def scan_orchestrator(self) -> None:
        src = self.source("orchestrator-checkout")
        root = self.github_root
        checkout = None
        try:
            for child in sorted(root.iterdir()):
                if child.name.lower() == ORCHESTRATOR_NAME and child.is_dir():
                    checkout = child
                    break
        except OSError:
            checkout = None
        if checkout is None:
            src.status = UNAVAILABLE
            src.notes.append("checkout not found")
            return
        repositories = self.sources.get("repositories")
        if repositories is None or repositories.status not in (SCANNED, PARTIAL):
            src.status = UNAVAILABLE
            src.notes.append("repositories walk did not run")
            return
        src.notes.append("scanned as part of repositories")
        if self.repo_skips.get(checkout.name, 0):
            src.status = PARTIAL

    # --------------------------------------------------------------- github

    def gh(self, path: str) -> tuple[CommandResult, Any]:
        result = self.execute(("gh", "api", "-X", "GET", path), timeout=20.0)
        if result.returncode != 0:
            return result, None
        try:
            return result, json.loads(result.stdout)
        except ValueError:
            return result, None

    def scan_github(self) -> None:
        if self.skip_github:
            for name in GITHUB_SOURCES:
                self.source(name).status = SKIPPED_BY_FLAG
            return
        if self.locate("gh") is None:
            for name in GITHUB_SOURCES:
                src = self.source(name)
                src.status = UNAVAILABLE
                src.notes.append("gh not found")
            return
        self._github_repository()
        self._github_workflows()
        self._github_list("github-webhooks", "hooks", self._webhook)
        self._github_list("github-deploy-keys", "keys", self._deploy_key)
        self._github_apps()

    def _github_repository(self) -> None:
        src = self.source("github-repository")
        _, payload = self.gh(f"repos/{GITHUB_REPOSITORY}")
        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("archived"), bool)
            or not isinstance(payload.get("visibility"), str)
        ):
            src.status = UNAVAILABLE
            return
        self.github_repository = {"archived": payload["archived"], "visibility": payload["visibility"]}

    def _github_workflows(self) -> None:
        src = self.source("github-workflows")
        collected: list[dict[str, Any]] = []
        total: int | None = None
        finished = False
        for page in range(1, MAX_PAGES + 1):
            _, payload = self.gh(f"repos/{GITHUB_REPOSITORY}/actions/workflows?per_page={PER_PAGE}&page={page}")
            workflows = payload.get("workflows") if isinstance(payload, dict) else None
            valid = (
                isinstance(payload, dict)
                and isinstance(payload.get("total_count"), int)
                and not isinstance(payload.get("total_count"), bool)
                and isinstance(workflows, list)
                and all(
                    isinstance(item, dict)
                    and isinstance(item.get("id"), int)
                    and isinstance(item.get("name"), str)
                    and isinstance(item.get("path"), str)
                    and isinstance(item.get("state"), str)
                    for item in workflows
                )
            )
            if not valid:
                if page == 1:
                    src.status = UNAVAILABLE
                    return
                src.skip(f"page {page}", "page failed or malformed")
                finished = True
                break
            assert isinstance(payload, dict) and isinstance(workflows, list)
            total = payload["total_count"]
            collected.extend(workflows)
            if not workflows or len(collected) >= total:
                finished = True
                break
        if not finished:
            src.skip(f"page {MAX_PAGES}", "page limit reached")
        if total is not None and len(collected) < total and src.status == SCANNED:
            src.skip("workflows", "fewer workflows collected than total_count")
        for item in collected:
            state = item["state"]
            if state == "active":
                activity = ACTIVE
            elif state in INACTIVE_WORKFLOW_STATES:
                activity = INACTIVE
            else:
                activity = POSSIBLY_ACTIVE
            self.add_consumer(
                kind="github-workflow",
                identifier=item["path"],
                source="github-workflows",
                terms=[LEGACY_NAME],
                activity=activity,
                evidence=[f"state {state}"],
                description=f"{item['name']}, state {state}",
                undo=f"gh workflow enable {item['id']} --repo {GITHUB_REPOSITORY}",
                checkpoint="none",
            )

    def _github_list(self, name: str, endpoint: str, handle: Callable[[Any], bool]) -> None:
        src = self.source(name)
        finished = False
        for page in range(1, MAX_PAGES + 1):
            result, payload = self.gh(f"repos/{GITHUB_REPOSITORY}/{endpoint}?per_page={PER_PAGE}&page={page}")
            if result.returncode != 0 or not isinstance(payload, list):
                output = f"{result.stdout}\n{result.stderr}"
                if page == 1:
                    if result.returncode != 0 and _admin_denied(output):
                        src.status = NEEDS_ADMIN
                    else:
                        src.status = UNAVAILABLE
                    return
                src.skip(f"page {page}", "page failed or malformed")
                return
            for index, item in enumerate(payload, start=1):
                if not handle(item):
                    src.skip(f"page {page} item {index}", "malformed item")
            if len(payload) < PER_PAGE:
                finished = True
                break
        if not finished:
            src.skip(f"page {MAX_PAGES}", "page limit reached")

    def _webhook(self, item: Any) -> bool:
        if not (
            isinstance(item, dict)
            and isinstance(item.get("id"), int)
            and isinstance(item.get("active"), bool)
            and isinstance(item.get("events"), list)
            and all(isinstance(event, str) for event in item["events"])
            and isinstance(item.get("config"), dict)
        ):
            return False
        url = item["config"].get("url")
        host = None
        if isinstance(url, str):
            try:
                host = urlsplit(url).hostname
            except ValueError:
                host = None
        hook_id = item["id"]
        self.add_consumer(
            kind="github-webhook",
            identifier=f"hook {hook_id}",
            source="github-webhooks",
            terms=[LEGACY_NAME],
            activity=ACTIVE if item["active"] else INACTIVE,
            evidence=["active flag true" if item["active"] else "active flag false", *([] if host else ["url missing"])],
            description=f"events {', '.join(sorted(item['events']))}, host {host or 'unknown'}",
            undo=f"reactivate hook {hook_id} in the repository webhook settings",
            checkpoint="record of the hook events and content type taken before the change",
        )
        return host is not None

    def _deploy_key(self, item: Any) -> bool:
        if not (
            isinstance(item, dict)
            and isinstance(item.get("id"), int)
            and isinstance(item.get("title"), str)
            and isinstance(item.get("read_only"), bool)
        ):
            return False
        self.add_consumer(
            kind="github-deploy-key",
            identifier=f"key {item['id']}",
            source="github-deploy-keys",
            terms=[LEGACY_NAME],
            activity=POSSIBLY_ACTIVE,
            evidence=["deploy key present"],
            description=f"title {item['title']}, read-only {'true' if item['read_only'] else 'false'}",
            undo="add the saved public key back as a deploy key",
            checkpoint="copy of the public key",
        )
        return True

    def _github_apps(self) -> None:
        src = self.source("github-apps")
        src.status = NEEDS_ADMIN
        note = "operator: list installed apps in the repository Settings, GitHub Apps"
        if note not in src.notes:
            src.notes.append(note)

    # ------------------------------------------------------------------ scan

    def scan(self) -> dict[str, Any]:
        self._reset()
        collected_at = _now()
        self.discover_terms()
        self.load_launchctl_list()
        self.load_launchctl_system()
        self.scan_launchd_folder("launchd-user-agents", self.home / "Library" / "LaunchAgents", "launchd-agent", "user")
        self.scan_launchd_folder("launchd-global-agents", self.system_launchd_agents, "launchd-agent", "global")
        self.scan_launchd_folder("launchd-daemons", self.system_launchd_daemons, "launchd-daemon", "system")
        self.report_loaded_only()
        self.scan_user_crontab()
        self.scan_crontab_file(
            "system-crontab",
            self.system_crontab,
            "system crontab",
            f"sudo cp <saved copy> {self.system_crontab} (operator)",
            f"copy of {self.system_crontab} saved outside the repository",
        )
        self.scan_crontab_file(
            "root-crontab",
            self.root_crontab,
            "root crontab",
            "sudo crontab -u root <saved copy> (operator)",
            "output of sudo crontab -u root -l saved outside the repository",
        )
        self.scan_login_items()
        self.scan_background_items()
        self.scan_processes()
        self.scan_openclaw_files()
        self.scan_openclaw_cron()
        self.scan_repositories()
        self.scan_orchestrator()
        self.scan_github()
        return self.build_report(collected_at)

    def build_report(self, collected_at: str) -> dict[str, Any]:
        records = [self.source(name).record() for name in REQUIRED_SOURCES]
        consumers = sorted(self.consumers, key=lambda item: (item["kind"], item["identifier"], item["source"]))
        permitted = sorted(name for name in REQUIRED_SOURCES if self.source(name).status == PERMITTED_GAPS.get(name))
        complete = all(
            self.source(name).status == SCANNED or self.source(name).status == PERMITTED_GAPS.get(name)
            for name in REQUIRED_SOURCES
        )
        report: dict[str, Any] = {
            "active_consumer_count": sum(1 for item in consumers if item["activity"] == ACTIVE),
            "collected_at": collected_at,
            "commands": list(self.commands),
            "consumers": consumers,
            "coverage_complete": complete,
            "dropped_term_count": self.dropped_term_count,
            "excluded": [{"path": path, "reason": reason} for path, reason in sorted(self.excluded)],
            "github_repository": dict(self.github_repository),
            "notes": list(self.notes),
            "permitted_gaps": permitted,
            "possibly_active_consumer_count": sum(1 for item in consumers if item["activity"] == POSSIBLY_ACTIVE),
            "repository": GITHUB_REPOSITORY,
            "scanned_sources": records,
            "schema_version": "1.0",
            "search_terms": [{"match": term.match, "term": term.text} for term in sorted(self.terms, key=lambda t: t.text)],
        }
        return sanitize_report(report, self.home)


def sanitize_report(report: dict[str, Any], home: Path) -> dict[str, Any]:
    homes = [str(home)]
    try:
        resolved = str(home.resolve())
    except OSError:
        resolved = str(home)
    if resolved not in homes:
        homes.append(resolved)
    cleaned = home_relative(report, tuple(homes))
    cleaned = redact(cleaned)
    cleaned = shorten_file_urls(cleaned)
    result = sanitize_strings(cleaned)
    assert isinstance(result, dict)
    return result


def write_report(report: dict[str, Any], path: Path) -> int:
    text = json.dumps(report, indent=2, sort_keys=True)
    document = json.loads(text)
    problems = [location for location, _ in credential_strings(document)]
    problems.extend(redaction_changes(document, redact(document)))
    if problems:
        for location in problems:
            print(f"refusing to write report: unsafe value at {pointer(location)}", file=sys.stderr)
        return 2
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n", encoding="utf-8")
    return 0


def main(argv: list[str] | None = None, *, scanner: DependencyScanner | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only scan for active consumers of Agent-Engineers.",
        allow_abbrev=False,
    )
    parser.add_argument("--output", required=True, type=Path, help="where to write the sanitized JSON report")
    parser.add_argument("--skip-github", action="store_true", help="run no gh command; coverage is then incomplete")
    parser.add_argument("--expect-none", action="store_true", help="exit nonzero unless the scan is complete and clean")
    parser.add_argument("--accept-permitted-gaps", action="store_true", help="with --expect-none, allow the permitted gaps")
    arguments = parser.parse_args(argv)
    if scanner is None:
        scanner = DependencyScanner(skip_github=arguments.skip_github)
    elif arguments.skip_github:
        scanner.skip_github = True
    report = scanner.scan()
    if write_report(report, arguments.output) != 0:
        return 2
    if not arguments.expect_none:
        return 0
    if not report["coverage_complete"]:
        incomplete = [
            record["source"]
            for record in report["scanned_sources"]
            if record["status"] != SCANNED and record["status"] != PERMITTED_GAPS.get(record["source"])
        ]
        print("coverage incomplete: " + ", ".join(incomplete), file=sys.stderr)
        return 4
    if report["active_consumer_count"] + report["possibly_active_consumer_count"] > 0:
        sources = sorted({item["source"] for item in report["consumers"] if item["activity"] in (ACTIVE, POSSIBLY_ACTIVE)})
        print("active or possibly active consumers remain in: " + ", ".join(sources), file=sys.stderr)
        return 3
    if report["permitted_gaps"] and not arguments.accept_permitted_gaps:
        print("permitted gaps remain: " + ", ".join(report["permitted_gaps"]), file=sys.stderr)
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
