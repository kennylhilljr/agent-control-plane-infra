"""Unit tests for src/agent_platform/retirement.py (issue #80).

No network, no real scanner, no real home: probes use a fake fetch, the
dependency scanner is a fake run callable and every path is a temporary
folder.
"""

from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _retirement_fixtures import (  # noqa: E402
    NOW,
    FakeFetch,
    FakeRun,
    certification_document,
    new_anthropic,
    new_github,
    old_anthropic,
    old_github,
    scanner_report,
)

from agent_platform import retirement as r  # noqa: E402
from agent_platform.inventory import run_command  # noqa: E402

RUNNER_ITEM = r.ManifestItem("ANTHROPIC_API_KEY", "anthropic", "runner", "claude", r.parse_utc("2026-12-17T09:00:00Z") or NOW)
GITHUB_ITEM = r.ManifestItem("GH_LEGACY_TOKEN", "github", "integration", None, r.parse_utc("2026-12-17T09:00:00Z") or NOW)


def valid_document() -> dict[str, Any]:
    fetch = FakeFetch()
    items = [
        r.build_item(RUNNER_ITEM, old_anthropic(), new_anthropic(), certification_document(), fetch, NOW),
        r.build_item(GITHUB_ITEM, old_github(), new_github(), None, fetch, NOW),
    ]
    scan = {
        "dependency_tool": {
            "status": "pass",
            "exit_code": 0,
            "active_count": 0,
            "coverage_complete": True,
            "permitted_gaps": [],
            "permitted_gaps_accepted": False,
        },
        "shell_rc": {"status": "complete", "files_scanned": 2, "errors": 0, "matches": []},
        "no_active_reference": True,
    }
    return {
        "schema_version": "1.0",
        "captured": "2026-12-18",
        "source": r.SOURCE,
        "items": items,
        "dependency_scan": scan,
        "gate": r.build_gate(items, scan),
    }


def pointers(document: Any) -> set[str]:
    return {location for location, _ in r.validate_retirement_evidence(document)}


class EvidenceSchemaTests(unittest.TestCase):
    def test_valid_document_has_no_findings(self) -> None:
        document = valid_document()
        self.assertEqual(r.validate_retirement_evidence(document), [])
        self.assertTrue(document["gate"]["gate_met"])

    def test_valid_document_passes_check_inventories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "agent-engineers-retirement-2026-12-18.json"
            path.write_text(json.dumps(valid_document(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "check_inventories.py"), str(path)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout)

    def run_checker(self, path: Path) -> tuple[int, list[dict[str, str]]]:
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "check_inventories.py"), str(path)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return result.returncode, json.loads(result.stdout)

    def test_checker_rejects_tampered_evidence(self) -> None:
        tampered = valid_document()
        tampered["items"][0]["old_probe"].update(status=200, outcome="accepted")
        with tempfile.TemporaryDirectory() as tmp:
            for name, document in (
                ("agent-engineers-retirement-2026-12-18.json", tampered),
                ("renamed.json", tampered),
                ("agent-engineers-retirement-2026-12-19.json", {"schema_version": "1.0", "captured": "2026-12-19", "x/y": 1}),
            ):
                with self.subTest(name):
                    path = Path(tmp) / name
                    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
                    code, findings = self.run_checker(path)
                    self.assertEqual(code, 1)
                    self.assertTrue(any(f["reason"].startswith("retirement: ") for f in findings), findings)
            self.assertIn("/x~1y", {f["pointer"] for f in findings})
            other = Path(tmp) / "unrelated-2026-12-18.json"
            other.write_text(json.dumps({"schema_version": "1.0", "captured": "2026-12-18"}), encoding="utf-8")
            self.assertEqual(self.run_checker(other), (0, []))

    def test_non_string_members_do_not_raise(self) -> None:
        document = valid_document()
        document["items"][0].update(provider=[], kind={}, runner_certification=[])
        document["items"][1]["old_probe"].update(outcome=[], provider_reason={})
        document["dependency_scan"]["dependency_tool"]["status"] = []
        document["dependency_scan"]["shell_rc"]["status"] = {}
        found = pointers(document)
        for expected in ("/items/0/provider", "/items/0/kind", "/items/1/old_probe/outcome", "/dependency_scan/shell_rc/status"):
            self.assertIn(expected, found)
        manifest = {"items": [{"name": "KEY_A", "provider": [], "kind": "integration", "rotated_at": "2026-12-17T09:00:00Z"}]}
        with self.assertRaises(r.RetirementRefused):
            r.parse_manifest(json.dumps(manifest), NOW)
        manifest["items"][0].update(provider="anthropic", kind="runner", runner=["claude"])
        with self.assertRaises(r.RetirementRefused):
            r.parse_manifest(json.dumps(manifest), NOW)

    def mutate(self, change: Any) -> set[str]:
        document = valid_document()
        change(document)
        return pointers(document)

    def test_each_rule(self) -> None:
        def item(index: int, **values: Any) -> Any:
            def apply(document: dict[str, Any]) -> None:
                document["items"][index].update(values)

            return apply

        def probe(index: int, key: str, **values: Any) -> Any:
            def apply(document: dict[str, Any]) -> None:
                document["items"][index][key].update(values)

            return apply

        def scan(path: tuple[str, ...], value: Any) -> Any:
            def apply(document: dict[str, Any]) -> None:
                target = document["dependency_scan"]
                for part in path[:-1]:
                    target = target[part]
                target[path[-1]] = value

            return apply

        cases: list[tuple[str, Any, str]] = [
            ("missing key", lambda d: d.pop("source"), "/source"),
            ("extra key", lambda d: d.update(extra=1), "/extra"),
            ("bad captured", lambda d: d.update(captured="2026-13-01"), "/captured"),
            ("bad schema", lambda d: d.update(schema_version="2.0"), "/schema_version"),
            ("bad source", lambda d: d.update(source="hand"), "/source"),
            ("empty items", lambda d: d.update(items=[]), "/items"),
            ("rotated after captured", item(0, rotated_at="2026-12-19T00:00:00Z"), "/items/0/rotated_at"),
            ("date-only rotated", item(0, rotated_at="2026-12-17"), "/items/0/rotated_at"),
            ("duplicate name", item(1, name="ANTHROPIC_API_KEY"), "/items/1/name"),
            ("lowercase name", item(0, name="anthropic"), "/items/0/name"),
            ("unknown provider", item(1, provider="acme"), "/items/1/provider"),
            ("runner provider mismatch", item(0, provider="openai"), "/items/0/runner"),
            ("unknown certification", item(0, runner_certification="great"), "/items/0/runner_certification"),
            ("integration with runner", item(1, runner="claude"), "/items/1/runner"),
            ("integration with certification", item(1, runner_certification="fresh"), "/items/1/runner_certification"),
            ("unknown kind", item(1, kind="other"), "/items/1/kind"),
            ("rejected with 200", probe(0, "old_probe", status=200), "/items/0/old_probe/outcome"),
            ("rejected with 429", probe(0, "old_probe", status=429), "/items/0/old_probe/outcome"),
            ("rejected outcome with 500", probe(0, "old_probe", status=500), "/items/0/old_probe/outcome"),
            ("status 700", probe(0, "old_probe", status=700), "/items/0/old_probe/status"),
            ("status True", probe(0, "old_probe", status=True), "/items/0/old_probe/status"),
            ("unknown outcome", probe(0, "old_probe", outcome="maybe"), "/items/0/old_probe/outcome"),
            (
                "reason on anthropic",
                probe(0, "old_probe", status=400, provider_reason="API_KEY_INVALID"),
                "/items/0/old_probe/provider_reason",
            ),
            (
                "identical on read",
                probe(1, "replacement_read", status=None, outcome="identical_to_replacement"),
                "/items/1/replacement_read/outcome",
            ),
            ("null status rejected", probe(0, "old_probe", status=None), "/items/0/old_probe/outcome"),
            ("old_key_rejected 1", item(0, old_key_rejected=1), "/items/0/old_key_rejected"),
            ("old_key_rejected false", item(0, old_key_rejected=False), "/items/0/old_key_rejected"),
            ("certified with stale", item(0, runner_certification="stale"), "/items/0/replacement_certified"),
            (
                "certified with no response",
                probe(1, "replacement_read", status=None, outcome="no_response"),
                "/items/1/replacement_certified",
            ),
            ("tool pass with count", scan(("dependency_tool", "active_count"), 2), "/dependency_scan/dependency_tool"),
            ("tool unknown status", scan(("dependency_tool", "status"), "great"), "/dependency_scan/dependency_tool/status"),
            ("tool exit string", scan(("dependency_tool", "exit_code"), "0"), "/dependency_scan/dependency_tool/exit_code"),
            (
                "tool gaps not bool",
                scan(("dependency_tool", "permitted_gaps_accepted"), 0),
                "/dependency_scan/dependency_tool/permitted_gaps_accepted",
            ),
            (
                "tool coverage string",
                scan(("dependency_tool", "coverage_complete"), "yes"),
                "/dependency_scan/dependency_tool/coverage_complete",
            ),
            (
                "tool negative count",
                scan(("dependency_tool", "active_count"), -1),
                "/dependency_scan/dependency_tool/active_count",
            ),
            ("shell errors without incomplete", scan(("shell_rc", "errors"), 1), "/dependency_scan/shell_rc/status"),
            ("shell bad status", scan(("shell_rc", "status"), "done"), "/dependency_scan/shell_rc/status"),
            ("shell negative files", scan(("shell_rc", "files_scanned"), -1), "/dependency_scan/shell_rc/files_scanned"),
            ("shell matches not list", scan(("shell_rc", "matches"), {}), "/dependency_scan/shell_rc/matches"),
            (
                "shell home path",
                scan(("shell_rc", "matches"), [{"location": "/Users/x/.zshrc", "line": 1}]),
                "/dependency_scan/shell_rc/matches/0/location",
            ),
            (
                "shell bad line",
                scan(("shell_rc", "matches"), [{"location": "~/.zshrc", "line": -2}]),
                "/dependency_scan/shell_rc/matches/0/line",
            ),
            (
                "clean with match",
                scan(("shell_rc", "matches"), [{"location": "~/.zshrc", "line": 3}]),
                "/dependency_scan/no_active_reference",
            ),
            ("gate mismatch", lambda d: d["gate"].update(gate_met=False), "/gate/gate_met"),
            ("gate wrong type", lambda d: d["gate"].update(no_active_reference=1), "/gate/no_active_reference"),
            ("redaction", lambda d: d["items"][0].update(api_key=True), "/items/0/api_key"),
        ]
        for label, change, expected in cases:
            with self.subTest(label):
                self.assertIn(expected, self.mutate(change))

    def test_incomplete_scans_block_the_gate(self) -> None:
        cases = [
            {
                "status": "incomplete",
                "exit_code": 4,
                "active_count": 0,
                "coverage_complete": False,
                "permitted_gaps": [],
                "permitted_gaps_accepted": False,
            },
            {
                "status": "error",
                "exit_code": None,
                "active_count": None,
                "coverage_complete": None,
                "permitted_gaps": [],
                "permitted_gaps_accepted": False,
            },
            {
                "status": "fail",
                "exit_code": 3,
                "active_count": 1,
                "coverage_complete": True,
                "permitted_gaps": [],
                "permitted_gaps_accepted": False,
            },
        ]
        for tool in cases:
            with self.subTest(tool["status"]):
                document = valid_document()
                document["dependency_scan"]["dependency_tool"] = tool
                self.assertIn("/dependency_scan/no_active_reference", pointers(document))
                document["dependency_scan"]["no_active_reference"] = False
                document["gate"] = r.build_gate(document["items"], document["dependency_scan"])
                self.assertEqual(r.validate_retirement_evidence(document), [])
                self.assertFalse(document["gate"]["gate_met"])

    def test_wrong_shapes_are_reported_once(self) -> None:
        self.assertEqual(r.validate_retirement_evidence([]), [("", "must be an object")])
        document = valid_document()
        document["items"] = [1]
        document["dependency_scan"] = []
        document["gate"] = None
        found = pointers(document)
        self.assertTrue({"/items/0", "/dependency_scan", "/gate"} <= found)
        document = valid_document()
        document["dependency_scan"]["dependency_tool"] = []
        document["dependency_scan"]["shell_rc"] = []
        self.assertTrue({"/dependency_scan/dependency_tool", "/dependency_scan/shell_rc"} <= pointers(document))
        document = valid_document()
        document["items"][0]["old_probe"] = []
        self.assertIn("/items/0/old_probe", pointers(document))

    def test_pointer_escaping(self) -> None:
        document = valid_document()
        document["a/b~c"] = 1
        self.assertIn("/a~1b~0c", pointers(document))

    def test_google_reason_is_consistent(self) -> None:
        item = r.ManifestItem("GEMINI_API_KEY", "google", "integration", None, NOW - timedelta(days=1))
        fetch = FakeFetch({"old": (400, "API_KEY_INVALID")})
        built = r.build_item(item, "old", "new", None, fetch, NOW)
        self.assertEqual(built["old_probe"], {"status": 400, "outcome": "rejected", "provider_reason": "API_KEY_INVALID"})
        self.assertIs(built["old_key_rejected"], True)
        document = valid_document()
        document["items"].append(built)
        document["gate"] = r.build_gate(document["items"], document["dependency_scan"])
        self.assertEqual(r.validate_retirement_evidence(document), [])


class HelperTests(unittest.TestCase):
    def test_classify_status(self) -> None:
        self.assertEqual(r.classify_status(None), "no_response")
        self.assertEqual(r.classify_status(401), "rejected")
        self.assertEqual(r.classify_status(403), "rejected")
        self.assertEqual(r.classify_status(400), "inconclusive")
        self.assertEqual(r.classify_status(400, "API_KEY_INVALID"), "rejected")
        self.assertEqual(r.classify_status(204), "accepted")
        for status in (302, 429, 500, 503):
            self.assertEqual(r.classify_status(status), "inconclusive")

    def test_expected_values(self) -> None:
        self.assertIs(r.expected_old_key_rejected("rejected"), True)
        self.assertIs(r.expected_old_key_rejected("accepted"), False)
        self.assertIs(r.expected_old_key_rejected("identical_to_replacement"), False)
        self.assertEqual(r.expected_old_key_rejected("no_response"), "unknown")
        self.assertEqual(r.expected_old_key_rejected("inconclusive"), "unknown")
        self.assertIs(r.expected_replacement_certified("runner", "rejected", "fresh"), False)
        self.assertIs(r.expected_replacement_certified("runner", "accepted", "stale"), False)
        self.assertIs(r.expected_replacement_certified("runner", "accepted", "fresh"), True)
        self.assertIs(r.expected_replacement_certified("integration", "accepted", None), True)
        self.assertEqual(r.expected_replacement_certified("integration", "inconclusive", None), "unknown")

    def test_parse_strict_json(self) -> None:
        self.assertEqual(r.parse_strict_json('{"a": 1}'), {"a": 1})
        for text in ('{"a": 1, "a": 2}', '{"a": NaN}', '{"secretvalue": '):
            with self.subTest(text):
                with self.assertRaises(r.RetirementRefused) as caught:
                    r.parse_strict_json(text)
                self.assertTrue(str(caught.exception).startswith(r.REFUSED_PREFIX))
                self.assertNotIn("secretvalue", str(caught.exception))

    def test_parse_utc(self) -> None:
        self.assertIsNotNone(r.parse_utc("2026-12-17T09:00:00Z"))
        for value in ("2026-12-17", "2026-12-17T09:00:00+00:00", "2026-12-32T09:00:00Z", 5, None):
            self.assertIsNone(r.parse_utc(value))


class ManifestTests(unittest.TestCase):
    def base(self) -> dict[str, Any]:
        return {
            "items": [
                {
                    "name": "ANTHROPIC_API_KEY",
                    "provider": "anthropic",
                    "kind": "runner",
                    "runner": "claude",
                    "rotated_at": "2026-12-17T09:00:00Z",
                },
                {"name": "GH_LEGACY_TOKEN", "provider": "github", "kind": "integration", "rotated_at": "2026-12-17T09:00:00Z"},
            ]
        }

    def test_valid(self) -> None:
        items = r.parse_manifest(json.dumps(self.base()), NOW)
        self.assertEqual([item.name for item in items], ["ANTHROPIC_API_KEY", "GH_LEGACY_TOKEN"])
        self.assertEqual(items[0].runner, "claude")
        self.assertIsNone(items[1].runner)

    def test_refusals(self) -> None:
        def edit(index: int, **values: Any) -> str:
            document = self.base()
            document["items"][index].update(values)
            return json.dumps(document)

        def drop(index: int, key: str) -> str:
            document = self.base()
            del document["items"][index][key]
            return json.dumps(document)

        cases = {
            "not json": ("{", "manifest is not valid"),
            "extra top": (json.dumps({**self.base(), "x": 1}), "manifest is not valid"),
            "empty": (json.dumps({"items": []}), "manifest is not valid"),
            "item not object": (json.dumps({"items": [1]}), "manifest is not valid"),
            "lowercase": (edit(0, name="anthropic_key"), "manifest is not valid"),
            "extra key": (edit(1, note="x"), "manifest item is not valid: GH_LEGACY_TOKEN"),
            "unknown provider": (edit(1, provider="acme"), "manifest item is not valid: GH_LEGACY_TOKEN"),
            "duplicate": (edit(1, name="ANTHROPIC_API_KEY"), "manifest item is not valid: ANTHROPIC_API_KEY"),
            "runner mismatch": (edit(0, provider="openai"), "manifest item is not valid: ANTHROPIC_API_KEY"),
            "runner on integration": (edit(1, runner="claude"), "manifest item is not valid: GH_LEGACY_TOKEN"),
            "missing runner": (drop(0, "runner"), "manifest item is not valid: ANTHROPIC_API_KEY"),
            "bad kind": (edit(1, kind="other"), "manifest item is not valid: GH_LEGACY_TOKEN"),
            "future": (edit(0, rotated_at="2026-12-19T00:00:00Z"), "manifest item is not valid: ANTHROPIC_API_KEY"),
            "date only": (edit(0, rotated_at="2026-12-17"), "manifest item is not valid: ANTHROPIC_API_KEY"),
        }
        for label, (text, message) in cases.items():
            with self.subTest(label):
                with self.assertRaises(r.RetirementRefused) as caught:
                    r.parse_manifest(text, NOW)
                self.assertEqual(str(caught.exception), r.REFUSED_PREFIX + message)


class EnvFileTests(unittest.TestCase):
    WANTED = frozenset({"KEY_A"})

    def parse(self, line: str) -> dict[str, str]:
        return r.parse_env_file(line + "\n", self.WANTED)

    def test_supported_forms(self) -> None:
        for line, value in (
            ("KEY_A=abc123", "abc123"),
            ("export KEY_A=abc123", "abc123"),
            ("  KEY_A = abc123  ", "abc123"),
            ("KEY_A='a b#c' # comment", "a b#c"),
            ("KEY_A='abc'#comment", "abc"),
            ('KEY_A="a b" # comment', "a b"),
            ("KEY_A=abc # comment", "abc"),
        ):
            with self.subTest(line):
                self.assertEqual(self.parse(line), {"KEY_A": value})

    def test_refusals_never_show_the_value(self) -> None:
        for line, reason in (
            ("KEY_A=abc#x", "unsupported or malformed assignment"),
            ("KEY_A='unclosedvalue", "unsupported or malformed assignment"),
            ('KEY_A="a\\\\bvalue"', "unsupported or malformed assignment"),
            ('KEY_A="$HOMEvalue"', "unsupported or malformed assignment"),
            ("KEY_A=two words", "unsupported or malformed assignment"),
            ("KEY_A=", "empty value"),
            ("KEY_A=''", "empty value"),
        ):
            with self.subTest(line):
                with self.assertRaises(r.RetirementRefused) as caught:
                    self.parse(line)
                message = str(caught.exception)
                self.assertEqual(message, r.REFUSED_PREFIX + reason + " in --old-env-file: KEY_A")
                self.assertNotIn("value", message.replace("--old-env-file", "").replace("empty value", ""))

    def test_duplicate_and_other_names(self) -> None:
        with self.assertRaises(r.RetirementRefused) as caught:
            r.parse_env_file("KEY_A=one\nKEY_A=two\n", self.WANTED)
        self.assertIn("duplicate assignment", str(caught.exception))
        self.assertEqual(r.parse_env_file("OTHER='broken\nKEY_B=$X\nKEY_A=ok\n", self.WANTED), {"KEY_A": "ok"})


class ProbeTests(unittest.TestCase):
    def test_headers(self) -> None:
        self.assertEqual(
            r.probe_headers("anthropic", "v1"),
            {"User-Agent": r.USER_AGENT, "x-api-key": "v1", "anthropic-version": "2023-06-01"},
        )
        self.assertEqual(r.probe_headers("google", "v2"), {"User-Agent": r.USER_AGENT, "x-goog-api-key": "v2"})
        self.assertEqual(
            r.probe_headers("github", "v3"),
            {"User-Agent": r.USER_AGENT, "Authorization": "Bearer v3", "Accept": "application/vnd.github+json"},
        )

    def test_no_redirect(self) -> None:
        self.assertIsNone(r._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://elsewhere.invalid/"))

    def test_default_fetch_maps_errors(self) -> None:
        class Response:
            status = 200

            def __enter__(self) -> Response:
                return self

            def __exit__(self, *args: object) -> None:
                return None

        target = "urllib.request.OpenerDirector.open"
        with mock.patch(target, return_value=Response()):
            self.assertEqual(r.default_fetch("https://api.openai.com/v1/models", {}, 1.0), (200, None))
        error = urllib.error.HTTPError("https://api.openai.com/", 401, "no", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]
        with mock.patch(target, side_effect=error):
            self.assertEqual(r.default_fetch("https://api.openai.com/v1/models", {}, 1.0), (401, None))
        body = json.dumps({"error": {"details": [{"reason": "API_KEY_INVALID"}]}}).encode()
        error = urllib.error.HTTPError("https://g/", 400, "bad", {}, io.BytesIO(body))  # type: ignore[arg-type]
        with mock.patch(target, side_effect=error):
            self.assertEqual(r.default_fetch(r.PROVIDERS["google"][0], {}, 1.0), (400, "API_KEY_INVALID"))
        error = urllib.error.HTTPError("https://g/", 400, "bad", {}, io.BytesIO(b"not json"))  # type: ignore[arg-type]
        with mock.patch(target, side_effect=error):
            self.assertEqual(r.default_fetch(r.PROVIDERS["google"][0], {}, 1.0), (400, None))
        with mock.patch(target, side_effect=urllib.error.URLError("down")):
            self.assertEqual(r.default_fetch("https://api.openai.com/v1/models", {}, 1.0), (None, None))

    def test_google_reason(self) -> None:
        self.assertIsNone(r.google_reason(b'{"error": {"details": [{"reason": "OTHER"}]}}'))
        self.assertIsNone(r.google_reason(b"\xff"))

    def test_safe_fetch(self) -> None:
        def boom(*_: Any) -> Any:
            raise RuntimeError("leak")

        self.assertEqual(r.safe_fetch(boom, "u", {}), (None, None))
        self.assertEqual(r.safe_fetch(lambda *_: (True, None), "u", {}), (None, None))
        self.assertEqual(r.safe_fetch(lambda *_: (999, None), "u", {}), (None, None))
        self.assertEqual(r.safe_fetch(lambda *_: (400, "weird"), "u", {}), (400, None))

    def test_probe_old(self) -> None:
        for status, outcome in (
            (401, "rejected"),
            (403, "rejected"),
            (200, "accepted"),
            (429, "inconclusive"),
            (500, "inconclusive"),
            (302, "inconclusive"),
            (None, "no_response"),
        ):
            with self.subTest(status):
                fetch = FakeFetch({"old": (status, None)})
                self.assertEqual(r.probe_old(GITHUB_ITEM, "old", "new", fetch)["outcome"], outcome)
                self.assertEqual(fetch.calls[0][2], r.PROBE_TIMEOUT)
        fetch = FakeFetch()
        self.assertEqual(r.probe_old(GITHUB_ITEM, "same", "same", fetch)["outcome"], "identical_to_replacement")
        self.assertEqual(fetch.calls, [])

    def test_reason_ignored_for_other_providers(self) -> None:
        fetch = FakeFetch({"old": (400, "API_KEY_INVALID")})
        self.assertEqual(
            r.probe_old(GITHUB_ITEM, "old", "new", fetch), {"status": 400, "outcome": "inconclusive", "provider_reason": None}
        )


class CertificationTests(unittest.TestCase):
    def status(self, document: Any, item: r.ManifestItem = RUNNER_ITEM) -> str:
        return r.runner_certification_status(document, item, NOW)

    def test_outcomes(self) -> None:
        self.assertEqual(self.status(certification_document()), "fresh")
        self.assertEqual(self.status({"runners": {}}), "missing")
        self.assertEqual(self.status([]), "invalid")
        self.assertEqual(self.status({"runners": {"claude": 1}}), "invalid")
        self.assertEqual(self.status(certification_document(certified_at="2026-12-18")), "invalid")
        self.assertEqual(self.status(certification_document(expires_at="soon")), "invalid")
        self.assertEqual(self.status(certification_document(checks="all")), "invalid")
        self.assertEqual(self.status(certification_document(status="failed")), "not_certified")
        failing = certification_document()
        failing["runners"]["claude"]["checks"][2]["status"] = "fail"
        self.assertEqual(self.status(failing), "not_certified")
        no_live = certification_document(checks=[{"name": "authentication", "status": "pass"}])
        self.assertEqual(self.status(no_live), "not_certified")
        self.assertEqual(self.status(certification_document(certified_at="2026-12-18T12:00:01Z")), "future_timestamp")
        same_day = r.ManifestItem(
            "ANTHROPIC_API_KEY", "anthropic", "runner", "claude", r.parse_utc("2026-12-18T08:00:01Z") or NOW
        )
        self.assertEqual(self.status(certification_document(), same_day), "predates_rotation")
        self.assertEqual(self.status(certification_document(expires_at="2026-12-18T11:00:00Z")), "stale")
        self.assertEqual(self.status(certification_document(expires_at=None)), "fresh")
        old = r.ManifestItem("ANTHROPIC_API_KEY", "anthropic", "runner", "claude", r.parse_utc("2026-12-01T00:00:00Z") or NOW)
        self.assertEqual(self.status(certification_document(certified_at="2026-12-02T00:00:00Z", expires_at=None), old), "stale")


class DependencyScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_run_command_env(self) -> None:
        code = "import os,sys; sys.stdout.write(os.environ.get('RETIREMENT_ENV_PROBE', 'missing'))"
        with mock.patch.dict(os.environ, {"RETIREMENT_ENV_PROBE": "present"}):
            self.assertEqual(run_command((sys.executable, "-c", code), 30, env=r.minimal_env(self.home)).stdout, "missing")
            self.assertEqual(run_command((sys.executable, "-c", code), 30).stdout, "present")

    def test_tool_contract(self) -> None:
        cases = [
            (FakeRun(0, scanner_report()), "pass", 0),
            (FakeRun(3, scanner_report(active=1, possibly=1)), "fail", 2),
            (FakeRun(4, scanner_report(complete=False)), "incomplete", 0),
            (FakeRun(5, scanner_report()), "incomplete", 0),
            (FakeRun(0, scanner_report(possibly=1)), "error", None),
            (FakeRun(0, scanner_report(complete=False)), "error", None),
            (FakeRun(3, scanner_report()), "error", None),
            (FakeRun(2, scanner_report()), "error", None),
            (FakeRun(1, scanner_report()), "error", None),
            (FakeRun(0, raw="not json"), "error", None),
            (FakeRun(0, raw='{"coverage_complete": true}'), "error", None),
            (
                FakeRun(0, raw='{"active_consumer_count": "0", "possibly_active_consumer_count": 0, "coverage_complete": true}'),
                "error",
                None,
            ),
            (FakeRun(0, timed_out=True), "error", None),
        ]
        for run, status, count in cases:
            with self.subTest(status=status, code=run.code, raw=run.raw):
                result = r.run_dependency_tool(REPO_ROOT, self.home, run, False)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["active_count"], count)
                command, timeout, env = run.calls[0]
                self.assertEqual(env, r.minimal_env(self.home))
                self.assertIn("--expect-none", command)
                self.assertNotIn("--accept-permitted-gaps", command)
                self.assertFalse(Path(command[command.index("--output") + 1]).parent.exists())

    def test_permitted_gaps_flag(self) -> None:
        report = {**scanner_report(), "permitted_gaps": ["root-crontab", "github-apps"]}
        run = FakeRun(0, report)
        result = r.run_dependency_tool(REPO_ROOT, self.home, run, True)
        self.assertEqual(result["status"], "pass")
        self.assertTrue(result["permitted_gaps_accepted"])
        self.assertEqual(result["permitted_gaps"], ["github-apps", "root-crontab"])
        bad = {**scanner_report(), "permitted_gaps": ["Bad Name"]}
        self.assertEqual(r.run_dependency_tool(REPO_ROOT, self.home, FakeRun(0, bad), True)["status"], "error")
        self.assertIn("--accept-permitted-gaps", run.calls[0][0])
        self.assertEqual(r.run_dependency_tool(REPO_ROOT, self.home, FakeRun(5, scanner_report()), True)["status"], "error")

    def test_missing_report(self) -> None:
        def run(command: tuple[str, ...], timeout: float, env: Any) -> Any:
            from agent_platform.inventory import CommandResult

            return CommandResult(0, "", "", False)

        self.assertEqual(r.run_dependency_tool(REPO_ROOT, self.home, run, False)["status"], "error")

    def test_shell_rc(self) -> None:
        (self.home / ".zshrc").write_text("export PATH=x\nsource ~/Agent-Engineers/env.sh\n", encoding="utf-8")
        (self.home / ".profile").write_bytes(b"\xff\xfe agent_engineers\n")
        target = Path(self.tmp.name) / "agent-engineers-rc"
        target.write_text("echo hi\n", encoding="utf-8")
        (self.home / ".bashrc").symlink_to(target)
        result = r.scan_shell_rc(self.home)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["files_scanned"], 3)
        self.assertEqual(
            result["matches"],
            [{"location": "~/.bashrc", "line": 0}, {"location": "~/.profile", "line": 1}, {"location": "~/.zshrc", "line": 2}],
        )

    def test_shell_rc_fails_closed(self) -> None:
        (self.home / ".zshrc").mkdir()
        result = r.scan_shell_rc(self.home)
        self.assertEqual((result["status"], result["errors"]), ("incomplete", 1))
        scan = r.scan_dependencies(REPO_ROOT, self.home, FakeRun(0, scanner_report()), False)
        self.assertFalse(scan["no_active_reference"])

    def test_scan_clean(self) -> None:
        scan = r.scan_dependencies(REPO_ROOT, self.home, FakeRun(0, scanner_report()), False)
        self.assertTrue(scan["no_active_reference"])
        document = valid_document()
        document["dependency_scan"] = scan
        document["gate"] = r.build_gate(document["items"], scan)
        self.assertEqual(r.validate_retirement_evidence(document), [])


class LoadedValueTests(unittest.TestCase):
    def test_refuses_strings_and_names(self) -> None:
        for obj in ({"a": ["x secret y"]}, {"key secret": 1}, ("secret",)):
            with self.subTest(obj):
                with self.assertRaises(r.RetirementRefused):
                    r.assert_no_loaded_values(obj, ["secret"])
        r.assert_no_loaded_values({"a": ["clean", 1, None]}, ["secret", ""])

    def test_build_item_never_contains_values(self) -> None:
        document = copy.deepcopy(valid_document())
        r.assert_no_loaded_values(document, [old_anthropic(), new_anthropic(), old_github(), new_github()])


if __name__ == "__main__":
    unittest.main()
