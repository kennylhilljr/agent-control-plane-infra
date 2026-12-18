"""Operator-run verification that retired Agent-Engineers credentials are dead.

``agent-platform retire-agent-engineers verify`` (issue #80) reads a
names-only manifest of the credentials rotated in #79, loads each old value
from the Agent-Engineers dotenv file and each replacement from the process
environment (``bin/with-keychain-secrets``), probes every provider once per
value, checks runner certification freshness, re-runs the read-only
dependency scan and writes one redacted evidence file under ``inventories/``.

Safety invariant: no credential value is ever printed, logged, put in argv,
put in an exception message, written to ``os.environ`` or written to disk.
Every refusal raises :class:`RetirementRefused` with fixed text and, at most,
a credential name that already matches :data:`NAME_PATTERN`.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from .inventory import CommandResult, redact, run_command

SOURCE = "agent-platform retire-agent-engineers verify"
SCHEMA_VERSION = "1.0"

# Provider id -> (probe URL, auth style). Every URL needs authentication, so a
# revoked value gets an error instead of a public listing. The OpenRouter
# models list needs no auth and so cannot show rejection, which is why its key
# endpoint is used; GitHub has no models list, so /user is the minimal read.
PROVIDERS: dict[str, tuple[str, str]] = {
    "anthropic": ("https://api.anthropic.com/v1/models", "x-api-key"),
    "openai": ("https://api.openai.com/v1/models", "bearer"),
    "google": ("https://generativelanguage.googleapis.com/v1beta/models", "x-goog-api-key"),
    "groq": ("https://api.groq.com/openai/v1/models", "bearer"),
    "moonshot": ("https://api.moonshot.ai/v1/models", "bearer"),
    "openrouter": ("https://openrouter.ai/api/v1/key", "bearer"),
    "github": ("https://api.github.com/user", "bearer"),
}
# The five runners in inventories/runner-certification-*.json and the
# provider whose credential each one uses.
RUNNER_PROVIDERS: dict[str, str] = {
    "claude": "anthropic",
    "codex": "openai",
    "gemini": "google",
    "groq": "groq",
    "kimi": "moonshot",
}
# Google answers an invalid or deleted API key with HTTP 400 and this reason
# instead of 401/403. It is the only body field ever read, and only this
# fixed value is kept.
GOOGLE_INVALID_KEY_REASON = "API_KEY_INVALID"
PROVIDER_REASONS = (GOOGLE_INVALID_KEY_REASON,)

NAME_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
PROBE_OUTCOMES_OLD = ("rejected", "accepted", "identical_to_replacement", "no_response", "inconclusive")
PROBE_OUTCOMES_READ = ("accepted", "rejected", "no_response", "inconclusive")
CERT_OUTCOMES = ("fresh", "missing", "not_certified", "predates_rotation", "future_timestamp", "stale", "invalid")
# A runner certification without expires_at counts as stale after this long.
MAX_CERTIFICATION_AGE = timedelta(days=7)
TOOL_STATUSES = ("pass", "fail", "incomplete", "error")
SHELL_RC_STATUSES = ("complete", "incomplete")
# The startup files in the home folder. Files they source (for example
# ~/.zshrc.d/*) and system-wide files under /etc are not read here.
SHELL_RC_FILES = (
    ".zshrc",
    ".zprofile",
    ".zshenv",
    ".zlogin",
    ".zlogout",
    ".bashrc",
    ".bash_profile",
    ".bash_login",
    ".bash_logout",
    ".profile",
)
NEEDLE = re.compile(rb"agent[-_]?engineers", re.IGNORECASE)
DEPENDENCY_TOOL = Path("scripts") / "scan_agent_engineers_deps.py"
DEPENDENCY_TOOL_TIMEOUT = 1800.0
PROBE_TIMEOUT = 15.0
# Every provider key is far longer; a shorter value is a placeholder or a typo.
MIN_VALUE_LENGTH = 16
USER_AGENT = "agent-control-plane-infra-retirement-verifier/1.0"
SCAN_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
REFUSED_PREFIX = "Retirement verification refused: "


class RetirementRefused(ValueError):
    """A refusal whose message is fixed text plus, at most, a credential name."""

    def __init__(self, reason: str) -> None:
        super().__init__(REFUSED_PREFIX + reason)


# --------------------------------------------------------------------------
# Pure helpers shared by the verifier and the evidence validator.


def classify_status(status: int | None, provider_reason: str | None = None) -> str:
    if status is None:
        return "no_response"
    if status in (401, 403):
        return "rejected"
    if status == 400 and provider_reason == GOOGLE_INVALID_KEY_REASON:
        return "rejected"
    if 200 <= status <= 299:
        return "accepted"
    return "inconclusive"


def expected_old_key_rejected(outcome: str) -> bool | str:
    if outcome == "rejected":
        return True
    if outcome in ("accepted", "identical_to_replacement"):
        return False
    return "unknown"


def expected_replacement_certified(kind: str, read_outcome: str, runner_certification: str | None) -> bool | str:
    if read_outcome == "rejected":
        return False
    if kind == "runner" and runner_certification != "fresh":
        return False
    if read_outcome == "accepted":
        return True
    return "unknown"


def _unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise RetirementRefused("duplicate JSON member")
        result[key] = value
    return result


def _reject_constant(_: str) -> Any:
    raise RetirementRefused("non-standard JSON constant")


def parse_strict_json(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_unique_members, parse_constant=_reject_constant)
    except RetirementRefused:
        raise
    except (json.JSONDecodeError, RecursionError):
        raise RetirementRefused("invalid JSON") from None


def parse_utc(text: object) -> datetime | None:
    if not isinstance(text, str) or len(text) != 20:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def format_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_int(value: object) -> bool:
    return type(value) is int


def _escape(component: str) -> str:
    return component.replace("~", "~0").replace("/", "~1")


def _ptr(*parts: object) -> str:
    return "".join("/" + _escape(str(part)) for part in parts)


# --------------------------------------------------------------------------
# Evidence validator.

TOP_KEYS = {"schema_version", "captured", "source", "items", "dependency_scan", "gate"}
ITEM_KEYS = {
    "name",
    "provider",
    "kind",
    "runner",
    "rotated_at",
    "old_key_rejected",
    "old_probe",
    "replacement_certified",
    "replacement_read",
    "runner_certification",
}
PROBE_KEYS = {"status", "outcome", "provider_reason"}
SCAN_KEYS = {"dependency_tool", "shell_rc", "no_active_reference"}
TOOL_KEYS = {"status", "exit_code", "active_count", "coverage_complete", "permitted_gaps", "permitted_gaps_accepted"}
SOURCE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SHELL_KEYS = {"status", "files_scanned", "errors", "matches"}
MATCH_KEYS = {"location", "line"}
GATE_KEYS = {"all_old_keys_rejected", "all_replacements_certified", "no_active_reference", "gate_met"}

Finding = tuple[str, str]


def _keys(value: object, expected: set[str], where: str, findings: list[Finding]) -> bool:
    if not isinstance(value, dict):
        findings.append((where, "must be an object"))
        return False
    for key in sorted(expected - value.keys()):
        findings.append((where + "/" + _escape(key), "missing member"))
    for key in sorted(value.keys() - expected):
        findings.append((where + "/" + _escape(key), "unexpected member"))
    return not (expected ^ value.keys())


def _validate_probe(
    probe: object, where: str, outcomes: Sequence[str], provider: object, old: bool, findings: list[Finding]
) -> str:
    """Return the probe outcome when the probe is well formed, else ''."""
    if not _keys(probe, PROBE_KEYS, where, findings):
        return ""
    assert isinstance(probe, dict)
    status, outcome, reason = probe["status"], probe["outcome"], probe["provider_reason"]
    ok = True
    if status is not None and not (_is_int(status) and 100 <= status <= 599):
        findings.append((where + "/status", "must be null or an HTTP status"))
        ok = False
    if not isinstance(outcome, str) or outcome not in outcomes:
        findings.append((where + "/outcome", "unknown outcome"))
        ok = False
    if reason is not None and not (
        isinstance(reason, str) and reason in PROVIDER_REASONS and provider == "google" and status == 400
    ):
        findings.append((where + "/provider_reason", "provider reason not allowed here"))
        ok = False
    if not ok:
        return ""
    if status is None:
        allowed = ("no_response", "identical_to_replacement") if old else ("no_response",)
        if outcome not in allowed:
            findings.append((where + "/outcome", "outcome does not match status"))
            return ""
    elif outcome != classify_status(status, reason):
        findings.append((where + "/outcome", "outcome does not match status"))
        return ""
    return str(outcome)


def _validate_item(item: object, index: int, captured: datetime | None, names: set[str], findings: list[Finding]) -> None:
    where = _ptr("items", index)
    if not _keys(item, ITEM_KEYS, where, findings):
        return
    assert isinstance(item, dict)
    name, provider, kind, runner = item["name"], item["provider"], item["kind"], item["runner"]
    if not (isinstance(name, str) and NAME_PATTERN.match(name)):
        findings.append((where + "/name", "invalid credential name"))
    elif name in names:
        findings.append((where + "/name", "duplicate credential name"))
    else:
        names.add(name)
    if not isinstance(provider, str) or provider not in PROVIDERS:
        findings.append((where + "/provider", "unknown provider"))
    certification = item["runner_certification"]
    if not isinstance(kind, str):
        findings.append((where + "/kind", "unknown kind"))
    elif kind == "runner":
        if not isinstance(runner, str) or runner not in RUNNER_PROVIDERS or RUNNER_PROVIDERS[runner] != provider:
            findings.append((where + "/runner", "runner does not match provider"))
        if not isinstance(certification, str) or certification not in CERT_OUTCOMES:
            findings.append((where + "/runner_certification", "unknown certification outcome"))
    elif kind == "integration":
        if runner is not None:
            findings.append((where + "/runner", "must be null for an integration"))
        if certification is not None:
            findings.append((where + "/runner_certification", "must be null for an integration"))
    else:
        findings.append((where + "/kind", "unknown kind"))
    rotated = parse_utc(item["rotated_at"])
    if rotated is None:
        findings.append((where + "/rotated_at", "must be a UTC timestamp"))
    elif captured is not None and rotated.date() > captured.date():
        findings.append((where + "/rotated_at", "after the capture date"))
    old_outcome = _validate_probe(item["old_probe"], where + "/old_probe", PROBE_OUTCOMES_OLD, provider, True, findings)
    read_outcome = _validate_probe(
        item["replacement_read"], where + "/replacement_read", PROBE_OUTCOMES_READ, provider, False, findings
    )
    if old_outcome:
        expected = expected_old_key_rejected(old_outcome)
        actual = item["old_key_rejected"]
        if type(actual) is not type(expected) or actual != expected:
            findings.append((where + "/old_key_rejected", "does not match the old probe"))
    if read_outcome and kind in ("runner", "integration"):
        expected = expected_replacement_certified(
            str(kind), read_outcome, certification if isinstance(certification, str) else None
        )
        actual = item["replacement_certified"]
        if type(actual) is not type(expected) or actual != expected:
            findings.append((where + "/replacement_certified", "does not match the replacement checks"))


def _validate_scan(scan: object, findings: list[Finding]) -> bool | None:
    """Validate dependency_scan; return the expected no_active_reference or None."""
    if not _keys(scan, SCAN_KEYS, "/dependency_scan", findings):
        return None
    assert isinstance(scan, dict)
    expected = True
    tool = scan["dependency_tool"]
    where = "/dependency_scan/dependency_tool"
    if _keys(tool, TOOL_KEYS, where, findings):
        assert isinstance(tool, dict)
        status, code, count = tool["status"], tool["exit_code"], tool["active_count"]
        if not isinstance(status, str) or status not in TOOL_STATUSES:
            findings.append((where + "/status", "unknown status"))
        if code is not None and not _is_int(code):
            findings.append((where + "/exit_code", "must be null or an integer"))
        if type(tool["permitted_gaps_accepted"]) is not bool:
            findings.append((where + "/permitted_gaps_accepted", "must be a boolean"))
        gaps = tool["permitted_gaps"]
        if not (
            isinstance(gaps, list)
            and all(isinstance(gap, str) and SOURCE_NAME.match(gap) for gap in gaps)
            and gaps == sorted(set(gaps))
        ):
            findings.append((where + "/permitted_gaps", "must be a sorted list of unique source names"))
        elif gaps and status == "pass" and tool["permitted_gaps_accepted"] is not True:
            findings.append((where + "/permitted_gaps", "gaps on a pass need permitted_gaps_accepted"))
        complete = tool["coverage_complete"]
        if complete is not None and type(complete) is not bool:
            findings.append((where + "/coverage_complete", "must be null or a boolean"))
        if status == "pass" and not (code == 0 and count == 0 and complete is True):
            findings.append((where, "pass needs exit 0, no active consumers and complete coverage"))
        elif status == "fail" and not (code == 3 and _is_int(count) and count >= 1):
            findings.append((where, "fail needs exit 3 and at least one active consumer"))
        elif status == "incomplete" and code not in (4, 5):
            findings.append((where, "incomplete needs exit 4 or 5"))
        elif status == "error" and count is not None:
            findings.append((where + "/active_count", "must be null on error"))
        if count is not None and not (_is_int(count) and count >= 0):
            findings.append((where + "/active_count", "must be null or a non-negative integer"))
        expected = expected and status == "pass"
    else:
        expected = False
    shell = scan["shell_rc"]
    where = "/dependency_scan/shell_rc"
    if _keys(shell, SHELL_KEYS, where, findings):
        assert isinstance(shell, dict)
        status, scanned, errors, matches = shell["status"], shell["files_scanned"], shell["errors"], shell["matches"]
        for key, value in (("files_scanned", scanned), ("errors", errors)):
            if not (_is_int(value) and value >= 0):
                findings.append((where + "/" + key, "must be a non-negative integer"))
        if not isinstance(status, str) or status not in SHELL_RC_STATUSES:
            findings.append((where + "/status", "unknown status"))
        elif _is_int(errors) and (status == "incomplete") != (errors > 0):
            findings.append((where + "/status", "incomplete exactly when errors occurred"))
        if not isinstance(matches, list):
            findings.append((where + "/matches", "must be a list"))
            expected = False
        else:
            for index, match in enumerate(matches):
                at = where + _ptr("matches", index)
                if _keys(match, MATCH_KEYS, at, findings):
                    assert isinstance(match, dict)
                    location = match["location"]
                    if not (isinstance(location, str) and location.startswith("~/")):
                        findings.append((at + "/location", "must be a ~/ path"))
                    if not (_is_int(match["line"]) and match["line"] >= 0):
                        findings.append((at + "/line", "must be a non-negative integer"))
            expected = expected and not matches
        expected = expected and status == "complete"
    else:
        expected = False
    if type(scan["no_active_reference"]) is not bool or scan["no_active_reference"] != expected:
        findings.append(("/dependency_scan/no_active_reference", "does not match the scan results"))
    return expected


def validate_retirement_evidence(document: object) -> list[Finding]:
    """Return (JSON pointer, fixed reason) pairs; never a value."""
    findings: list[Finding] = []
    if not _keys(document, TOP_KEYS, "", findings):
        return findings
    assert isinstance(document, dict)
    if document["schema_version"] != SCHEMA_VERSION:
        findings.append(("/schema_version", "unsupported schema version"))
    if document["source"] != SOURCE:
        findings.append(("/source", "unexpected source"))
    captured: datetime | None = None
    raw = document["captured"]
    if isinstance(raw, str) and len(raw) == 10:
        try:
            captured = datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError:
            captured = None
    if captured is None:
        findings.append(("/captured", "must be a YYYY-MM-DD date"))
    items = document["items"]
    if not isinstance(items, list) or not items:
        findings.append(("/items", "must be a non-empty list"))
        items = []
    names: set[str] = set()
    for index, item in enumerate(items):
        _validate_item(item, index, captured, names, findings)
    scan_clean = _validate_scan(document["dependency_scan"], findings)
    gate = document["gate"]
    if _keys(gate, GATE_KEYS, "/gate", findings):
        assert isinstance(gate, dict)
        dicts = [item for item in items if isinstance(item, dict)]
        expected_gate = {
            "all_old_keys_rejected": bool(items) and all(item.get("old_key_rejected") is True for item in dicts),
            "all_replacements_certified": bool(items) and all(item.get("replacement_certified") is True for item in dicts),
            "no_active_reference": scan_clean is True,
        }
        expected_gate["gate_met"] = all(expected_gate.values())
        for key, value in expected_gate.items():
            if type(gate[key]) is not bool or gate[key] != value:
                findings.append(("/gate/" + key, "does not match the evidence"))
    try:
        if redact(document) != document:
            findings.append(("", "value changes under redaction"))
    except (TypeError, ValueError):
        findings.append(("", "redaction failed"))
    return findings


# --------------------------------------------------------------------------
# Inputs: manifest and the old dotenv file.


@dataclass(frozen=True)
class ManifestItem:
    name: str
    provider: str
    kind: str
    runner: str | None
    rotated_at: datetime


def parse_manifest(text: str, now: datetime) -> list[ManifestItem]:
    try:
        document = parse_strict_json(text)
    except RetirementRefused:
        raise RetirementRefused("manifest is not valid") from None
    if not isinstance(document, dict) or set(document) != {"items"}:
        raise RetirementRefused("manifest is not valid")
    raw_items = document["items"]
    if not isinstance(raw_items, list) or not raw_items:
        raise RetirementRefused("manifest is not valid")
    result: list[ManifestItem] = []
    seen: set[str] = set()
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise RetirementRefused("manifest is not valid")
        name = raw.get("name")
        if not (isinstance(name, str) and NAME_PATTERN.match(name)):
            raise RetirementRefused("manifest is not valid")
        refused = RetirementRefused("manifest item is not valid: " + name)
        if name in seen:
            raise refused
        seen.add(name)
        kind = raw.get("kind")
        expected = {"name", "provider", "kind", "rotated_at"} | ({"runner"} if kind == "runner" else set())
        if set(raw) != expected or kind not in ("runner", "integration"):
            raise refused
        provider = raw["provider"]
        if not isinstance(provider, str) or provider not in PROVIDERS:
            raise refused
        runner = raw.get("runner")
        if kind == "runner" and (
            not isinstance(runner, str) or runner not in RUNNER_PROVIDERS or RUNNER_PROVIDERS[runner] != provider
        ):
            raise refused
        rotated = parse_utc(raw["rotated_at"])
        if rotated is None or rotated > now:
            raise refused
        result.append(ManifestItem(name, provider, kind, runner if kind == "runner" else None, rotated))
    return result


_ASSIGNMENT = re.compile(r"^(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(.*)$", re.DOTALL)
_SINGLE = re.compile(r"^'([^']*)'[ \t]*(?:#.*)?$", re.DOTALL)
_DOUBLE = re.compile(r'^"([^"\\$]*)"[ \t]*(?:#.*)?$', re.DOTALL)
_UNQUOTED = re.compile(r"^([^\s'\"#$\\]+)(?:[ \t]+#.*|[ \t]*)$", re.DOTALL)


def parse_env_file(text: str, wanted: frozenset[str]) -> dict[str, str]:
    """An exact dotenv subset. Lines for names not in wanted are never parsed."""
    values: dict[str, str] = {}
    # Split on newlines only: str.splitlines would also split inside a quoted
    # value at U+2028, U+0085 or a form feed.
    for raw_line in text.split("\n"):
        line = raw_line.strip(" \t\r")
        match = _ASSIGNMENT.match(line)
        if match is None or match.group(1) not in wanted:
            continue
        name = match.group(1)
        rest = match.group(2).lstrip(" \t")
        value: str | None = None
        for pattern in (_SINGLE, _DOUBLE, _UNQUOTED):
            found = pattern.match(rest)
            if found is not None:
                value = found.group(1)
                break
        if name in values:
            raise RetirementRefused("duplicate assignment in --old-env-file: " + name)
        if rest == "" or value == "":
            raise RetirementRefused("empty value in --old-env-file: " + name)
        if value is None:
            raise RetirementRefused("unsupported or malformed assignment in --old-env-file: " + name)
        values[name] = value
    return values


# --------------------------------------------------------------------------
# HTTP probes.

ProbeResult = tuple[int | None, str | None]
Fetch = Callable[[str, dict[str, str], float], ProbeResult]


def probe_headers(provider: str, value: str) -> dict[str, str]:
    headers = {"User-Agent": USER_AGENT}
    auth = PROVIDERS[provider][1]
    if auth == "bearer":
        headers["Authorization"] = "Bearer " + value
    elif auth == "x-api-key":
        headers["x-api-key"] = value
    else:
        headers["x-goog-api-key"] = value
    if provider == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    if provider == "github":
        headers["Accept"] = "application/vnd.github+json"
    return headers


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect, so the credential is never forwarded."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def google_reason(body: bytes) -> str | None:
    """GOOGLE_INVALID_KEY_REASON when the error body names it, else None."""
    try:
        document = json.loads(body.decode("utf-8"))
        details = document["error"]["details"]
        if any(isinstance(entry, dict) and entry.get("reason") == GOOGLE_INVALID_KEY_REASON for entry in details):
            return GOOGLE_INVALID_KEY_REASON
    except Exception:
        return None
    return None


def default_fetch(url: str, headers: dict[str, str], timeout: float) -> ProbeResult:
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with opener.open(request, timeout=timeout) as response:
            return int(response.status), None
    except urllib.error.HTTPError as error:
        try:
            reason = google_reason(error.read(65536)) if error.code == 400 and "googleapis.com" in url else None
        finally:
            error.close()
        return int(error.code), reason
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, None


def safe_fetch(fetch: Fetch, url: str, headers: dict[str, str]) -> ProbeResult:
    try:
        status, reason = fetch(url, headers, PROBE_TIMEOUT)
    except Exception:
        return None, None
    if not (_is_int(status) and status is not None and 100 <= status <= 599):
        return None, None
    if reason not in PROVIDER_REASONS:
        reason = None
    return status, reason


def _probe(provider: str, value: str, fetch: Fetch) -> dict[str, Any]:
    status, reason = safe_fetch(fetch, PROVIDERS[provider][0], probe_headers(provider, value))
    if provider != "google" or status != 400:
        reason = None
    return {"status": status, "outcome": classify_status(status, reason), "provider_reason": reason}


def probe_old(item: ManifestItem, old: str, replacement: str, fetch: Fetch) -> dict[str, Any]:
    if hmac.compare_digest(old.encode(), replacement.encode()):
        return {"status": None, "outcome": "identical_to_replacement", "provider_reason": None}
    return _probe(item.provider, old, fetch)


def probe_replacement(item: ManifestItem, replacement: str, fetch: Fetch) -> dict[str, Any]:
    return _probe(item.provider, replacement, fetch)


def runner_certification_status(certification: object, item: ManifestItem, now: datetime) -> str:
    """Freshness of the orchestrator certification for item.runner, checked in a fixed order."""
    if not isinstance(certification, dict) or not isinstance(certification.get("runners"), dict):
        return "invalid"
    record = certification["runners"].get(item.runner)
    if record is None:
        return "missing"
    if not isinstance(record, dict):
        return "invalid"
    certified = parse_utc(record.get("certified_at"))
    raw_expiry = record.get("expires_at")
    expires = parse_utc(raw_expiry)
    checks = record.get("checks")
    if certified is None or (raw_expiry is not None and expires is None) or not isinstance(record.get("status"), str):
        return "invalid"
    if not isinstance(checks, list) or not all(isinstance(check, dict) for check in checks):
        return "invalid"
    names = {check.get("name") for check in checks}
    if (
        record["status"] != "certified"
        or not checks
        or any(check.get("status") != "pass" for check in checks)
        or not {"authentication", "live_inference"} <= names
    ):
        return "not_certified"
    if certified > now:
        return "future_timestamp"
    if certified <= item.rotated_at:
        return "predates_rotation"
    if expires is None:
        expires = certified + MAX_CERTIFICATION_AGE
    if expires <= now or expires <= certified:
        return "stale"
    return "fresh"


def build_item(
    item: ManifestItem, old: str, replacement: str, certification: object, fetch: Fetch, now: datetime
) -> dict[str, Any]:
    old_probe = probe_old(item, old, replacement, fetch)
    read = probe_replacement(item, replacement, fetch)
    runner_status = runner_certification_status(certification, item, now) if item.kind == "runner" else None
    return {
        "name": item.name,
        "provider": item.provider,
        "kind": item.kind,
        "runner": item.runner,
        "rotated_at": format_utc(item.rotated_at),
        "old_key_rejected": expected_old_key_rejected(old_probe["outcome"]),
        "old_probe": old_probe,
        "replacement_certified": expected_replacement_certified(item.kind, read["outcome"], runner_status),
        "replacement_read": read,
        "runner_certification": runner_status,
    }


# --------------------------------------------------------------------------
# Dependency scan: the #74 scanner plus shell startup files it does not read.

Runner = Callable[[tuple[str, ...], float, Mapping[str, str]], CommandResult]


def default_run(command: tuple[str, ...], timeout: float, env: Mapping[str, str]) -> CommandResult:
    return run_command(command, timeout, env=env)


def minimal_env(home: Path) -> dict[str, str]:
    """The only environment scan subprocesses get, so Keychain-provided
    credentials in this process are never inherited."""
    return {"PATH": SCAN_PATH, "HOME": str(home), "LC_ALL": "C"}


def scan_shell_rc(home: Path) -> dict[str, Any]:
    """Look for Agent-Engineers in the shell startup files. Fails closed:
    any read error makes the scope incomplete. Line text is never kept."""
    files_scanned = 0
    errors = 0
    matches: list[dict[str, Any]] = []
    for name in SHELL_RC_FILES:
        path = home / name
        location = "~/" + name
        try:
            if path.is_symlink() and NEEDLE.search(os.fsencode(os.readlink(path))):
                matches.append({"location": location, "line": 0})
            data = path.read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            errors += 1
            continue
        files_scanned += 1
        for number, line in enumerate(data.splitlines(), start=1):
            if NEEDLE.search(line):
                matches.append({"location": location, "line": number})
    return {
        "status": "incomplete" if errors else "complete",
        "files_scanned": files_scanned,
        "errors": errors,
        "matches": sorted(matches, key=lambda match: (match["location"], match["line"])),
    }


def run_dependency_tool(repo_root: Path, home: Path, run: Runner, accept_permitted_gaps: bool) -> dict[str, Any]:
    """Run the #74 scanner with --expect-none and read its exit status and report.

    Contract (scripts/scan_agent_engineers_deps.py): exit 0 complete and
    clean, 3 active or possibly active consumers, 4 incomplete coverage, 5
    only permitted root or admin gaps remain, 2 refused to write. The report
    is read for its counts only and removed afterwards; any mismatch between
    the exit status and the report is an error, which blocks the gate."""
    tool = repo_root / DEPENDENCY_TOOL
    workdir = Path(tempfile.mkdtemp(prefix="retirement-scan-"))
    report_path = workdir / "report.json"
    result: dict[str, Any] = {
        "status": "error",
        "exit_code": None,
        "active_count": None,
        "coverage_complete": None,
        "permitted_gaps": [],
        "permitted_gaps_accepted": accept_permitted_gaps,
    }
    try:
        command: tuple[str, ...] = (sys.executable, str(tool), "--output", str(report_path), "--expect-none")
        if accept_permitted_gaps:
            command += ("--accept-permitted-gaps",)
        outcome = run(command, DEPENDENCY_TOOL_TIMEOUT, minimal_env(home))
        if outcome.timed_out or outcome.returncode is None:
            return result
        code = outcome.returncode
        result["exit_code"] = code
        try:
            report = parse_strict_json(report_path.read_text(encoding="utf-8"))
            active = report["active_consumer_count"] + report["possibly_active_consumer_count"]
            complete = report["coverage_complete"]
            gaps = report.get("permitted_gaps", [])
            if not (_is_int(active) and active >= 0 and type(complete) is bool):
                return result
            if not (isinstance(gaps, list) and all(isinstance(gap, str) and SOURCE_NAME.match(gap) for gap in gaps)):
                return result
            result["permitted_gaps"] = sorted(set(gaps))
        except (OSError, UnicodeDecodeError, RetirementRefused, KeyError, TypeError):
            return result
        if code == 0 and active == 0 and complete:
            result.update(status="pass", active_count=0, coverage_complete=True)
        elif code == 3 and active >= 1 and complete:
            result.update(status="fail", active_count=active, coverage_complete=True)
        elif code == 4 and not complete:
            result.update(status="incomplete", active_count=active, coverage_complete=False)
        elif code == 5 and complete and active == 0 and not accept_permitted_gaps:
            result.update(status="incomplete", active_count=0, coverage_complete=True)
        return result
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def scan_dependencies(repo_root: Path, home: Path, run: Runner, accept_permitted_gaps: bool) -> dict[str, Any]:
    tool = run_dependency_tool(repo_root, home, run, accept_permitted_gaps)
    shell = scan_shell_rc(home)
    clean = tool["status"] == "pass" and shell["status"] == "complete" and not shell["matches"]
    return {"dependency_tool": tool, "shell_rc": shell, "no_active_reference": clean}


def build_gate(items: Sequence[Mapping[str, Any]], scan: Mapping[str, Any]) -> dict[str, bool]:
    gate = {
        "all_old_keys_rejected": bool(items) and all(item["old_key_rejected"] is True for item in items),
        "all_replacements_certified": bool(items) and all(item["replacement_certified"] is True for item in items),
        "no_active_reference": scan["no_active_reference"] is True,
    }
    gate["gate_met"] = all(gate.values())
    return gate


# --------------------------------------------------------------------------
# The verify command.


def assert_no_loaded_values(obj: object, values: Iterable[str]) -> None:
    """Refuse when any loaded value appears in any decoded string or member name."""
    needles = [value for value in values if value]
    stack: list[object] = [obj]
    while stack:
        current = stack.pop()
        texts: list[str] = []
        if isinstance(current, str):
            texts.append(current)
        elif isinstance(current, dict):
            texts.extend(str(key) for key in current)
            stack.extend(current.values())
        elif isinstance(current, (list, tuple)):
            stack.extend(current)
        for text in texts:
            if any(needle in text for needle in needles):
                raise RetirementRefused("output would contain a loaded value")


def _check_evidence_with(repo_root: Path) -> Callable[[Path], bool]:
    def check(path: Path) -> bool:
        checker = repo_root / "scripts" / "check_inventories.py"
        if not checker.is_file():
            return False
        result = run_command((sys.executable, str(checker), str(path)), 60.0, env=minimal_env(Path.home()))
        return result.returncode == 0

    return check


@dataclass(frozen=True)
class RetirementDeps:
    fetch: Fetch
    run: Runner
    home: Path
    now: datetime
    environ: Mapping[str, str]
    check_evidence: Callable[[Path], bool]
    repo_root: Path
    stderr: Callable[[str], None]


def _stderr(line: str) -> None:
    print(line, file=sys.stderr)


def default_deps() -> RetirementDeps:
    repo_root = Path(__file__).resolve().parents[2]
    return RetirementDeps(
        fetch=default_fetch,
        run=default_run,
        home=Path.home(),
        now=datetime.now(UTC).replace(microsecond=0),
        environ=os.environ,
        check_evidence=_check_evidence_with(repo_root),
        repo_root=repo_root,
        stderr=_stderr,
    )


def default_output(now: datetime) -> Path:
    return Path("inventories") / f"agent-engineers-retirement-{now.date().isoformat()}.json"


def _check_loaded(values: Iterable[str], names: Iterable[str]) -> None:
    """Refuse values too short to be credentials or contained in a credential
    name, since fixed output text could then repeat them. The refusal names no
    credential."""
    name_list = list(names)
    for value in values:
        if len(value) < MIN_VALUE_LENGTH or any(value in name for name in name_list):
            raise RetirementRefused(f"a loaded value is shorter than {MIN_VALUE_LENGTH} characters or matches a credential name")


def _read(path: Path, option: str) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise RetirementRefused("cannot read " + option) from None


@dataclass(frozen=True)
class _Prepared:
    manifest: list[ManifestItem]
    old: dict[str, str]
    replacements: dict[str, str]
    certification: object
    output: Path


def _preflight(args: argparse.Namespace, deps: RetirementDeps) -> _Prepared:
    manifest = parse_manifest(_read(args.manifest, "--manifest"), deps.now)
    names = frozenset(item.name for item in manifest)
    old = parse_env_file(_read(args.old_env_file, "--old-env-file"), names)
    replacements: dict[str, str] = {}
    _check_loaded(old.values(), names)
    for item in manifest:
        if not old.get(item.name):
            raise RetirementRefused("old value not found in --old-env-file: " + item.name)
        value = deps.environ.get(item.name, "")
        if not value:
            raise RetirementRefused("replacement not in environment: " + item.name + " (run under bin/with-keychain-secrets)")
        replacements[item.name] = value
    _check_loaded(replacements.values(), names)
    certification: object = None
    if any(item.kind == "runner" for item in manifest):
        if args.certification is None:
            raise RetirementRefused("--certification is required for runner credentials")
        try:
            certification = parse_strict_json(_read(args.certification, "--certification"))
        except RetirementRefused:
            raise RetirementRefused("--certification is not valid JSON") from None
    if not (deps.repo_root / DEPENDENCY_TOOL).is_file():
        raise RetirementRefused("dependency scanner scripts/scan_agent_engineers_deps.py is missing")
    if not (deps.repo_root / "scripts" / "check_inventories.py").is_file():
        raise RetirementRefused("scripts/check_inventories.py is missing")
    output: Path = args.output or default_output(deps.now)
    if output.exists() or output.is_symlink():
        raise RetirementRefused("output exists")
    if not output.parent.is_dir():
        raise RetirementRefused("output folder does not exist")
    return _Prepared(manifest, old, replacements, certification, output)


def _write_evidence(document: dict[str, Any], output: Path, check: Callable[[Path], bool]) -> None:
    temp = output.parent / ("." + output.name + "." + secrets.token_hex(8) + ".tmp")
    descriptor = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
        if not check(temp):
            raise RetirementRefused("evidence failed scripts/check_inventories.py")
        try:
            os.link(temp, output)
        except FileExistsError:
            raise RetirementRefused("output exists") from None
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _status(passed: bool) -> str:
    return "passed" if passed else "failed"


def run_verify(args: argparse.Namespace, deps: RetirementDeps) -> tuple[dict[str, Any], int]:
    from .cli import build_envelope

    verbose = deps.stderr if args.verbose else (lambda _line: None)
    prepared = _preflight(args, deps)
    loaded = [*prepared.old.values(), *prepared.replacements.values()]
    if args.dry_run:
        envelope = build_envelope(
            "retire-agent-engineers",
            ok=True,
            changed=False,
            checks=[{"name": "preflight", "status": "passed"}],
            dry_run=True,
            evidence_written=False,
            items=len(prepared.manifest),
            planned_probes=sum(
                1 if hmac.compare_digest(prepared.old[i.name].encode(), prepared.replacements[i.name].encode()) else 2
                for i in prepared.manifest
            ),
        )
        assert_no_loaded_values(envelope, loaded)
        return envelope, 0
    items: list[dict[str, Any]] = []
    for item in prepared.manifest:
        verbose("probing old and replacement values: " + item.name)
        items.append(
            build_item(
                item, prepared.old[item.name], prepared.replacements[item.name], prepared.certification, deps.fetch, deps.now
            )
        )
    verbose("running the dependency scan")
    scan = scan_dependencies(deps.repo_root, deps.home, deps.run, args.accept_permitted_gaps)
    gate = build_gate(items, scan)
    document = {
        "schema_version": SCHEMA_VERSION,
        "captured": deps.now.date().isoformat(),
        "source": SOURCE,
        "items": items,
        "dependency_scan": scan,
        "gate": gate,
    }
    if validate_retirement_evidence(document):
        raise RetirementRefused("evidence failed schema validation")
    assert_no_loaded_values(document, loaded)
    verbose("writing evidence")
    _write_evidence(document, prepared.output, deps.check_evidence)
    rejected = sum(1 for item in items if item["old_key_rejected"] is True)
    certified = sum(1 for item in items if item["replacement_certified"] is True)
    shell = scan["shell_rc"]
    tool = scan["dependency_tool"]
    action = (
        "Review and commit the new agent-engineers-retirement evidence under issue #107."
        if gate["gate_met"]
        else "Fix the items or references the evidence marks as not rejected, not certified, incomplete or active; then rerun."
    )
    envelope = build_envelope(
        "retire-agent-engineers",
        ok=gate["gate_met"],
        changed=True,
        checks=[
            {"name": "preflight", "status": "passed"},
            {
                "name": "old-key-rejection",
                "status": _status(gate["all_old_keys_rejected"]),
                "rejected": rejected,
                "total": len(items),
            },
            {
                "name": "replacement-certification",
                "status": _status(gate["all_replacements_certified"]),
                "certified": certified,
                "total": len(items),
            },
            {
                "name": "dependency-scan",
                "status": _status(gate["no_active_reference"]),
                "dependency_tool": tool["status"],
                "shell_rc_matches": len(shell["matches"]),
                "shell_rc_status": shell["status"],
            },
            {"name": "evidence-check", "status": "passed"},
        ],
        required_user_actions=[action],
        gate_met=gate["gate_met"],
        captured=document["captured"],
        evidence_written=True,
        evidence_sha256=hashlib.sha256((json.dumps(document, indent=2, sort_keys=True) + "\n").encode()).hexdigest(),
    )
    assert_no_loaded_values(envelope, loaded)
    return envelope, 0 if gate["gate_met"] else 1
