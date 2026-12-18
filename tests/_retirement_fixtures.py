"""Shared fakes for the retirement verifier tests (issue #80).

Credential-shaped values are built at runtime so gitleaks stays clean. No
fake ever touches the network or runs the real dependency scanner.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping

from agent_platform.inventory import CommandResult

NOW = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
ROTATED = "2026-12-17T09:00:00Z"
CERTIFIED = "2026-12-18T08:00:00Z"
EXPIRES = "2026-12-25T08:00:00Z"


def old_anthropic() -> str:
    return "sk-ant-" + "O" * 40


def new_anthropic() -> str:
    return "sk-ant-" + "N" * 40


def old_github() -> str:
    return "ghp" + "_" + "P" * 36


def new_github() -> str:
    return "ghp" + "_" + "Q" * 36


def manifest_document() -> dict[str, Any]:
    return {
        "items": [
            {"name": "ANTHROPIC_API_KEY", "provider": "anthropic", "kind": "runner", "runner": "claude", "rotated_at": ROTATED},
            {"name": "GH_LEGACY_TOKEN", "provider": "github", "kind": "integration", "rotated_at": ROTATED},
        ]
    }


def certification_document(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "status": "certified",
        "certified_at": CERTIFIED,
        "expires_at": EXPIRES,
        "checks": [
            {"name": "installed", "status": "pass"},
            {"name": "authentication", "status": "pass"},
            {"name": "live_inference", "status": "pass"},
        ],
    }
    record.update(overrides)
    return {"schema_version": "1.0", "captured": "2026-12-18", "runners": {"claude": record}}


def env_text() -> str:
    return f"# legacy file\nOTHER=\"unparsed $X\"\nANTHROPIC_API_KEY={old_anthropic()}\nexport GH_LEGACY_TOKEN='{old_github()}'\n"


def environ() -> dict[str, str]:
    return {"ANTHROPIC_API_KEY": new_anthropic(), "GH_LEGACY_TOKEN": new_github()}


def scanner_report(active: int = 0, possibly: int = 0, complete: bool = True) -> dict[str, Any]:
    return {"active_consumer_count": active, "possibly_active_consumer_count": possibly, "coverage_complete": complete}


class FakeFetch:
    """Answer each probe by the credential value in its auth header."""

    def __init__(self, answers: Mapping[str, tuple[int | None, str | None]] | None = None) -> None:
        self.answers = dict(answers or {})
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int | None, str | None]:
        self.calls.append((url, dict(headers), timeout))
        value = (
            headers.get("x-api-key") or headers.get("x-goog-api-key") or headers.get("Authorization", "").removeprefix("Bearer ")
        )
        if value in self.answers:
            return self.answers[value]
        if value in (old_anthropic(), old_github()):
            return (401, None)
        return (200, None)


class FakeRun:
    """Stand-in for the #74 scanner: writes a report to --output and exits with code."""

    def __init__(
        self, code: int = 0, report: Mapping[str, Any] | None = None, *, raw: str | None = None, timed_out: bool = False
    ):
        self.code = code
        self.report = copy.deepcopy(dict(report)) if report is not None else scanner_report()
        self.raw = raw
        self.timed_out = timed_out
        self.calls: list[tuple[tuple[str, ...], float, dict[str, str]]] = []

    def __call__(self, command: tuple[str, ...], timeout: float, env: Mapping[str, str]) -> CommandResult:
        self.calls.append((command, timeout, dict(env)))
        if self.timed_out:
            return CommandResult(None, "", "", True)
        output = Path(command[command.index("--output") + 1])
        output.write_text(self.raw if self.raw is not None else json.dumps(self.report), encoding="utf-8")
        return CommandResult(self.code, "", "", False)
