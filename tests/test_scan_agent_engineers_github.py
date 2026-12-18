"""Tests for the GitHub sources of the dependency scanner (fakes only, no network)."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_scan_agent_engineers_deps import (  # noqa: E402
    FAKE_PAT,
    GITHUB,
    REDACTED,
    ScannerTestCase,
    fail,
    gh,
    list_page,
    ok,
    workflows_page,
)


def workflow(number: int, state: str = "active", name: str | None = None) -> dict[str, Any]:
    return {"id": number, "name": name or f"wf {number}", "path": f".github/workflows/w{number}.yml", "state": state, "url": "u"}


def hook(number: int, url: str = "https://hooks.example.com/path/x?key=1", active: bool = True) -> dict[str, Any]:
    return {"id": number, "active": active, "events": ["push", "issues"], "config": {"url": url, "secret": "s3cr3t-value"}}


class GitHubTestCase(ScannerTestCase):
    def by_id(self, report: dict[str, Any], kind: str) -> dict[str, dict[str, Any]]:
        return {item["identifier"]: item for item in self.consumers(report, kind)}


class WorkflowTests(GitHubTestCase):
    def test_two_pages_are_collected(self) -> None:
        self.answers[workflows_page(1)] = ok(json.dumps({"total_count": 103, "workflows": [workflow(i) for i in range(100)]}))
        self.answers[workflows_page(2)] = ok(
            json.dumps({"total_count": 103, "workflows": [workflow(i) for i in range(100, 103)]})
        )
        report = self.scan()
        self.assertEqual(len(self.consumers(report, "github-workflow")), 103)
        self.assertEqual(self.status(report, "github-workflows"), "scanned")
        self.assertIn(f"gh api -X GET {GITHUB}/actions/workflows?per_page=100&page=2", report["commands"])

    def test_page_two_failure_is_partial(self) -> None:
        self.answers[workflows_page(1)] = ok(json.dumps({"total_count": 103, "workflows": [workflow(i) for i in range(100)]}))
        self.answers[workflows_page(2)] = fail("HTTP 502")
        report = self.scan()
        self.assertEqual(self.status(report, "github-workflows"), "partial")
        self.assertFalse(report["coverage_complete"])

    def test_total_count_larger_than_collected_is_partial(self) -> None:
        self.answers[workflows_page(1)] = ok(json.dumps({"total_count": 5, "workflows": [workflow(1)]}))
        self.answers[workflows_page(2)] = ok(json.dumps({"total_count": 5, "workflows": []}))
        self.assertEqual(self.status(self.scan(), "github-workflows"), "partial")

    def test_malformed_page_one_is_unavailable(self) -> None:
        for body in ('{"total_count": "1", "workflows": []}', '{"total_count": 1, "workflows": [{"id": 1}]}', "nope", "[]"):
            self.answers[workflows_page(1)] = ok(body)
            self.assertEqual(self.status(self.scan(), "github-workflows"), "not scanned (unavailable)")

    def test_workflow_states(self) -> None:
        workflows = [workflow(1, "active"), workflow(2, "disabled_manually"), workflow(3, "mystery_state")]
        self.answers[workflows_page(1)] = ok(json.dumps({"total_count": 3, "workflows": workflows}))
        found = self.by_id(self.scan(), "github-workflow")
        self.assertEqual(found[".github/workflows/w1.yml"]["activity"], "active")
        self.assertEqual(found[".github/workflows/w1.yml"]["proposed_action"], "disable")
        self.assertEqual(found[".github/workflows/w1.yml"]["undo"], "gh workflow enable 1 --repo kennylhilljr/Agent-Engineers")
        self.assertEqual(found[".github/workflows/w2.yml"]["activity"], "inactive")
        self.assertEqual(found[".github/workflows/w2.yml"]["proposed_action"], "leave")
        self.assertEqual(found[".github/workflows/w3.yml"]["activity"], "possibly-active")

    def test_page_limit_without_final_page_is_partial(self) -> None:
        self.answers[workflows_page(1)] = ok(json.dumps({"total_count": 10_000, "workflows": [workflow(1)]}))
        with mock.patch.object(self.module, "MAX_PAGES", 1):
            self.assertEqual(self.status(self.scan(), "github-workflows"), "partial")


class WebhookAndKeyTests(GitHubTestCase):
    def test_webhook_keeps_host_only(self) -> None:
        self.answers[list_page("hooks", 1)] = ok(json.dumps([hook(7)]))
        report = self.scan()
        [item] = self.consumers(report, "github-webhook")
        self.assertEqual(item["identifier"], "hook 7")
        self.assertEqual(item["description"], "events issues, push, host hooks.example.com")
        text = json.dumps(report)
        for leaked in ("/path/x", "key=1", "s3cr3t-value"):
            self.assertNotIn(leaked, text)
        self.assert_clean_file(report)

    def test_webhooks_on_second_page(self) -> None:
        self.answers[list_page("hooks", 1)] = ok(json.dumps([hook(i, active=False) for i in range(100)]))
        self.answers[list_page("hooks", 2)] = ok(json.dumps([hook(500)]))
        found = self.by_id(self.scan(), "github-webhook")
        self.assertEqual(len(found), 101)
        self.assertEqual(found["hook 500"]["activity"], "active")
        self.assertEqual(found["hook 1"]["activity"], "inactive")

    def test_webhook_page_limit_is_partial(self) -> None:
        self.answers[list_page("hooks", 1)] = ok(json.dumps([hook(i) for i in range(100)]))
        with mock.patch.object(self.module, "MAX_PAGES", 1):
            self.assertEqual(self.status(self.scan(), "github-webhooks"), "partial")

    def test_malformed_webhook_item_is_partial_without_aborting(self) -> None:
        broken = {"id": 9, "active": True, "events": ["push"], "config": {}}
        self.answers[list_page("hooks", 1)] = ok(json.dumps([broken, {"id": "x"}, hook(3)]))
        report = self.scan()
        self.assertEqual(self.status(report, "github-webhooks"), "partial")
        self.assertIn("hook 3", self.by_id(report, "github-webhook"))
        self.assertIn("url missing", self.by_id(report, "github-webhook")["hook 9"]["evidence"])
        self.assertEqual(self.status(report, "github-deploy-keys"), "scanned")

    def test_admin_failures_are_admin_gaps_and_workflows_still_scan(self) -> None:
        self.answers[list_page("hooks", 1)] = fail("gh: Must have admin rights to Repository. (HTTP 403)")
        self.answers[list_page("keys", 1)] = fail("gh: Not Found (HTTP 404)")
        self.answers[workflows_page(1)] = ok(json.dumps({"total_count": 1, "workflows": [workflow(1)]}))
        report = self.scan()
        self.assertEqual(self.status(report, "github-webhooks"), "not scanned (needs admin)")
        self.assertEqual(self.status(report, "github-deploy-keys"), "not scanned (needs admin)")
        self.assertEqual(len(self.consumers(report, "github-workflow")), 1)
        for text in ("connection reset", "gh: API rate limit exceeded (HTTP 403)", "gh: Bad credentials (HTTP 401)", "HTTP 403"):
            self.answers[list_page("hooks", 1)] = fail(text)
            self.assertEqual(self.status(self.scan(), "github-webhooks"), "not scanned (unavailable)", text)

    def test_deploy_keys_and_later_page_failure(self) -> None:
        keys = [{"id": i, "title": f"k{i}", "read_only": True, "key": "ssh-ed25519 AAAA"} for i in range(100)]
        self.answers[list_page("keys", 1)] = ok(json.dumps(keys))
        self.answers[list_page("keys", 2)] = fail("HTTP 500")
        report = self.scan()
        found = self.by_id(report, "github-deploy-key")
        self.assertEqual(found["key 5"]["description"], "title k5, read-only true")
        self.assertEqual(found["key 5"]["activity"], "possibly-active")
        self.assertEqual(self.status(report, "github-deploy-keys"), "partial")
        self.assertNotIn("ssh-ed25519", json.dumps(report))


class GitHubGeneralTests(GitHubTestCase):
    def test_apps_are_always_an_admin_gap_and_installation_is_never_called(self) -> None:
        report = self.scan()
        self.assertEqual(self.status(report, "github-apps"), "not scanned (needs admin)")
        self.assertFalse(any(call[-1].endswith("/installation") for call in self.fake.calls))
        self.assertIn(
            "operator: list installed apps in the repository Settings, GitHub Apps", self.record(report, "github-apps")["notes"]
        )

    def test_missing_gh_marks_all_github_sources_unavailable(self) -> None:
        self.tools.discard("gh")
        report = self.scan()
        for name in self.module.GITHUB_SOURCES:
            self.assertEqual(self.status(report, name), "not scanned (unavailable)")
        self.assertFalse(any(call[0] == "gh" for call in self.fake.calls))

    def test_skip_github_runs_no_gh(self) -> None:
        report = self.scan(skip_github=True)
        self.assertFalse(any(call[0] == "gh" for call in self.fake.calls))
        for name in self.module.GITHUB_SOURCES:
            self.assertEqual(self.status(report, name), "not scanned (skipped by flag)")

    def test_credential_shaped_strings_are_redacted(self) -> None:
        self.answers[workflows_page(1)] = ok(
            json.dumps({"total_count": 1, "workflows": [workflow(1, name=f"deploy {FAKE_PAT}")]})
        )
        keys = [{"id": 1, "title": FAKE_PAT, "read_only": False}]
        self.answers[list_page("keys", 1)] = ok(json.dumps(keys))
        report = self.scan()
        self.assertNotIn(FAKE_PAT, json.dumps(report))
        self.assertEqual(self.consumers(report, "github-workflow")[0]["description"], REDACTED)
        self.assertEqual(self.consumers(report, "github-deploy-key")[0]["description"], REDACTED)
        self.assert_clean_file(report)

    def test_repository_shape(self) -> None:
        report = self.scan()
        self.assertEqual(report["github_repository"], {"archived": False, "visibility": "private"})
        self.answers[gh(GITHUB)] = ok(json.dumps({"archived": "no"}))
        report = self.scan()
        self.assertEqual(self.status(report, "github-repository"), "not scanned (unavailable)")
        self.assertEqual(report["github_repository"], {})

    def test_only_permitted_gaps_with_disabled_workflows(self) -> None:
        self.answers[workflows_page(1)] = ok(json.dumps({"total_count": 1, "workflows": [workflow(1, "disabled_manually")]}))
        self.answers[list_page("hooks", 1)] = fail("gh: Must have admin rights to Repository. (HTTP 403)")
        report = self.scan()
        self.assertTrue(report["coverage_complete"])
        self.assertEqual(report["permitted_gaps"], ["background-task-management", "github-apps", "github-webhooks"])
        out = self.tmp / "gaps.json"
        with redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(self.module.main(["--output", str(out), "--expect-none"], scanner=self.scanner()), 5)
        self.assertIn("permitted gaps remain", stderr.getvalue())
        with redirect_stderr(io.StringIO()):
            code = self.module.main(["--output", str(out), "--expect-none", "--accept-permitted-gaps"], scanner=self.scanner())
        self.assertEqual(code, 0)
        self.assert_clean_file(json.loads(out.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
