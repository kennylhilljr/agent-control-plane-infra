"""Tests for the local system sources of scripts/scan_agent_engineers_deps.py.

Every test is hermetic: the home folder, the system launchd folders and the
crontab paths are temporary, every command is answered by a fake that fails
the test on an unexpected argument tuple, and the module's real run_command,
shutil.which and Path.home are patched to raise.
"""

from __future__ import annotations

import io
import json
import os
import plistlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any, Callable
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from agent_platform.inventory import CommandResult  # noqa: E402

REDACTED = "<redacted>"
FAKE_PAT = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
FAKE_SK = "sk-" + "Z9y8X7w6V5u4T3s2R1q0P9o8"
LOGIN_KEY = "osascript"


def ok(stdout: str = "") -> CommandResult:
    return CommandResult(0, stdout, "", False)


def fail(stderr: str = "", code: int = 1) -> CommandResult:
    return CommandResult(code, "", stderr, False)


def load_module() -> Any:
    scripts = str(REPO_ROOT / "scripts")
    sys.path.insert(0, scripts)
    try:
        import scan_agent_engineers_deps as module
    finally:
        sys.path.remove(scripts)
    return module


Answer = CommandResult | Callable[[tuple[str, ...]], CommandResult]


class FakeRun:
    """Answers only the argument tuples it was given; anything else fails the test."""

    def __init__(self, answers: dict[Any, Answer]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, argv: tuple[str, ...], timeout: float = 5.0) -> CommandResult:
        assert isinstance(argv, tuple), argv
        assert timeout > 0
        self.calls.append(argv)
        key: Any = argv
        if key not in self.answers and argv[0] == LOGIN_KEY:
            key = LOGIN_KEY
        if key not in self.answers:
            raise AssertionError(f"unexpected command {argv!r}")
        answer = self.answers[key]
        return answer(argv) if callable(answer) else answer


GITHUB = "repos/kennylhilljr/Agent-Engineers"


def gh(path: str) -> tuple[str, ...]:
    return ("gh", "api", "-X", "GET", path)


def workflows_page(page: int) -> tuple[str, ...]:
    return gh(f"{GITHUB}/actions/workflows?per_page=100&page={page}")


def list_page(endpoint: str, page: int) -> tuple[str, ...]:
    return gh(f"{GITHUB}/{endpoint}?per_page=100&page={page}")


def default_answers() -> dict[Any, Answer]:
    return {
        ("launchctl", "list"): ok("PID\tStatus\tLabel\n-\t0\tcom.apple.example"),
        ("launchctl", "print", "system"): ok("system = {\n\tservices = {\n\t\t0\t-\tcom.apple.sysexample\n\t}\n}"),
        ("crontab", "-l"): fail("crontab: no crontab for tester"),
        LOGIN_KEY: ok("[]"),
        ("sfltool", "dumpbtm"): fail("Error obtaining right system.privilege.admin\nauthorization failed"),
        ("ps", "-axww", "-o", "pid=,ppid=,command="): ok(
            "    1     0 /sbin/launchd\n  100     1 /bin/zsh -l\n  200   100 python3 scan"
        ),
        ("openclaw", "cron", "list", "--all", "--json", "--timeout", "15000"): ok(json.dumps({"jobs": []})),
        gh(GITHUB): ok(json.dumps({"archived": False, "visibility": "private", "name": "x"})),
        workflows_page(1): ok(json.dumps({"total_count": 0, "workflows": []})),
        list_page("hooks", 1): ok("[]"),
        list_page("keys", 1): ok("[]"),
    }


TOOLS = {"sfltool", "openclaw", "gh"}


class ScannerTestCase(unittest.TestCase):
    """Builds a scanner over temporary roots with clean default answers."""

    def setUp(self) -> None:
        self.module = load_module()
        for target in ("run_command", "shutil.which", "Path.home"):
            patcher = mock.patch.object(*self._target(target), side_effect=AssertionError(f"real {target} used"))
            patcher.start()
            self.addCleanup(patcher.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        # Every path the report can mention lives under the fake home, so it is
        # written as ~/... even when TMPDIR itself is under a real home folder.
        self.home = self.tmp / "h"
        self.system = self.home / "system"
        self.agents = self.system / "Library" / "LaunchAgents"
        self.daemons = self.system / "Library" / "LaunchDaemons"
        self.system_crontab = self.system / "etc" / "crontab"
        self.root_crontab = self.system / "tabs" / "root"
        for folder in (self.home / "Library" / "LaunchAgents", self.agents, self.daemons):
            folder.mkdir(parents=True)
        self.openclaw = self.home / ".openclaw"
        self.openclaw.mkdir()
        (self.openclaw / "openclaw.json").write_text('{"gateway": {"port": 1}}', encoding="utf-8")
        self.github = self.home / "Documents" / "GitHub"
        self.legacy = self.github / "agent-engineers"
        self.legacy.mkdir(parents=True)
        (self.legacy / "pyproject.toml").write_text('[project]\nname = "agent-engineers"\n', encoding="utf-8")
        (self.github / "openclaw-ecc-orchestrator").mkdir()
        (self.github / "openclaw-ecc-orchestrator" / "README.md").write_text("orchestrator\n", encoding="utf-8")
        self.answers = default_answers()
        self.tools = set(TOOLS)

    def _target(self, name: str) -> tuple[Any, str]:
        if name == "run_command":
            return self.module, "run_command"
        if name == "shutil.which":
            return self.module.shutil, "which"
        return self.module.Path, "home"

    def scanner(self, **overrides: Any) -> Any:
        self.fake = FakeRun(self.answers)
        options: dict[str, Any] = {
            "run": self.fake,
            "locate": lambda name: f"/usr/bin/{name}" if name in self.tools else None,
            "home": self.home,
            "system_launchd_agents": self.agents,
            "system_launchd_daemons": self.daemons,
            "system_crontab": self.system_crontab,
            "root_crontab": self.root_crontab,
            "uid": 501,
            "own_pid": 200,
        }
        options.update(overrides)
        return self.module.DependencyScanner(**options)

    def scan(self, **overrides: Any) -> dict[str, Any]:
        report: dict[str, Any] = self.scanner(**overrides).scan()
        return report

    def status(self, report: dict[str, Any], name: str) -> str:
        matches = [record for record in report["scanned_sources"] if record["source"] == name]
        self.assertEqual(len(matches), 1, name)
        result: str = matches[0]["status"]
        return result

    def record(self, report: dict[str, Any], name: str) -> dict[str, Any]:
        result: dict[str, Any] = next(record for record in report["scanned_sources"] if record["source"] == name)
        return result

    def consumers(self, report: dict[str, Any], kind: str | None = None) -> list[dict[str, Any]]:
        return [item for item in report["consumers"] if kind is None or item["kind"] == kind]

    def write_plist(self, folder: Path, name: str, payload: dict[str, Any]) -> Path:
        path = folder / f"{name}.plist"
        path.write_bytes(plistlib.dumps(payload))
        return path

    def assert_clean_file(self, report: dict[str, Any]) -> Path:
        out = self.tmp / "out" / "report.json"
        self.assertEqual(self.module.write_report(report, out), 0)
        scripts = str(REPO_ROOT / "scripts")
        sys.path.insert(0, scripts)
        try:
            import check_inventories
        finally:
            sys.path.remove(scripts)
        self.assertEqual(check_inventories.check_file(out, "report.json"), [])
        text = out.read_text(encoding="utf-8")
        self.assertNotIn(str(self.home), text)
        self.assertNotIn(str(self.home.resolve()), text)
        return out


class CleanScanTests(ScannerTestCase):
    def test_clean_scan_has_every_source_once_and_complete_coverage(self) -> None:
        report = self.scan()
        names = [record["source"] for record in report["scanned_sources"]]
        self.assertEqual(names, list(self.module.REQUIRED_SOURCES))
        self.assertTrue(report["coverage_complete"])
        self.assertEqual(report["permitted_gaps"], ["background-task-management", "github-apps"])
        self.assertEqual(report["consumers"], [])
        self.assertEqual(report["github_repository"], {"archived": False, "visibility": "private"})
        self.assertIn({"match": "substring", "term": "agent-engineers"}, report["search_terms"])
        self.assertIn("launchctl list", report["commands"])
        self.assertEqual(self.status(report, "launchctl-system-domain"), "scanned")
        self.assertIn("file absent", self.record(report, "root-crontab")["notes"])
        self.assert_clean_file(report)


class LaunchdTests(ScannerTestCase):
    def test_environment_value_match_is_found_but_not_recorded(self) -> None:
        secret_path = "/opt/agent-engineers/private-value-xyz"
        self.write_plist(
            self.home / "Library" / "LaunchAgents",
            "com.example.worker",
            {
                "Label": "com.example.worker",
                "ProgramArguments": ["/bin/sh", "run.sh"],
                "EnvironmentVariables": {"X": secret_path},
            },
        )
        report = self.scan()
        [consumer] = self.consumers(report, "launchd-agent")
        self.assertEqual(consumer["identifier"], "com.example.worker")
        self.assertEqual(consumer["activity"], "possibly-active")
        self.assertEqual(consumer["proposed_action"], "disable")
        self.assertIn("gui/501", consumer["undo"])
        self.assertNotIn(secret_path, json.dumps(report))
        self.assertNotIn("private-value-xyz", self.assert_clean_file(report).read_text(encoding="utf-8"))

    def test_global_agent_gets_gui_undo_and_daemon_gets_system_undo(self) -> None:
        self.write_plist(self.agents, "com.global", {"Label": "com.global.agent-engineers", "Program": "/usr/bin/true"})
        self.write_plist(self.daemons, "com.daemon", {"Label": "com.daemon.agent-engineers", "Program": "/usr/bin/true"})
        report = self.scan()
        [agent] = self.consumers(report, "launchd-agent")
        [daemon] = self.consumers(report, "launchd-daemon")
        self.assertIn("launchctl bootstrap gui/501", agent["undo"])
        self.assertNotIn("bootstrap system", agent["undo"])
        self.assertIn("sudo launchctl bootstrap system", daemon["undo"])
        self.assertEqual(agent["checkpoint"], "copy of the plist")

    def test_malformed_plist_with_term_is_possibly_active(self) -> None:
        (self.agents / "broken.plist").write_bytes(b"<plist><dict><key>Label</key><string>agent-engineers")
        report = self.scan()
        [consumer] = self.consumers(report, "launchd-agent")
        self.assertEqual(consumer["identifier"], "broken.plist")
        self.assertEqual(consumer["activity"], "possibly-active")
        self.assertIn("plist did not parse", consumer["evidence"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can read mode 000 files")
    def test_unreadable_plist_makes_source_partial(self) -> None:
        path = self.write_plist(self.home / "Library" / "LaunchAgents", "locked", {"Label": "locked"})
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        report = self.scan()
        self.assertEqual(self.status(report, "launchd-user-agents"), "partial")
        self.assertEqual(
            self.record(report, "launchd-user-agents")["skipped"],
            [{"path": "~/Library/LaunchAgents/locked.plist", "reason": "unreadable"}],
        )
        self.assertFalse(report["coverage_complete"])

    def test_loaded_label_is_active_and_disabled_unloaded_is_inactive(self) -> None:
        folder = self.home / "Library" / "LaunchAgents"
        self.write_plist(folder, "a", {"Label": "com.agent-engineers.loaded", "Program": "/bin/x", "RunAtLoad": True})
        self.write_plist(folder, "b", {"Label": "com.agent-engineers.off", "Program": "/bin/y", "Disabled": True})
        self.answers[("launchctl", "list")] = ok("PID\tStatus\tLabel\n12\t0\tcom.agent-engineers.loaded")
        report = self.scan()
        by_id = {item["identifier"]: item for item in self.consumers(report, "launchd-agent")}
        self.assertEqual(by_id["com.agent-engineers.loaded"]["activity"], "active")
        self.assertIn("RunAtLoad", by_id["com.agent-engineers.loaded"]["description"])
        self.assertEqual(by_id["com.agent-engineers.off"]["activity"], "inactive")
        self.assertEqual(by_id["com.agent-engineers.off"]["proposed_action"], "leave")
        self.assertEqual(self.consumers(report, "launchd-loaded"), [])

    def test_disabled_job_with_unknown_load_state_is_possibly_active(self) -> None:
        self.write_plist(self.home / "Library" / "LaunchAgents", "b", {"Label": "com.agent-engineers.off", "Disabled": True})
        self.answers[("launchctl", "list")] = fail("boom")
        report = self.scan()
        [consumer] = self.consumers(report, "launchd-agent")
        self.assertEqual(consumer["activity"], "possibly-active")
        self.assertIn("load state unknown", consumer["evidence"])
        self.assertEqual(self.status(report, "launchctl-list"), "not scanned (unavailable)")
        self.assertFalse(report["coverage_complete"])

    def test_loaded_job_without_plist_has_domain_specific_recovery(self) -> None:
        self.answers[("launchctl", "list")] = ok("PID\tStatus\tLabel\n12\t0\tcom.agent-engineers.ghost")
        self.answers[("launchctl", "print", "system")] = ok(
            "system = {\n\tservices = {\n\t\t0\t-\tcom.agent-engineers.sysghost\n\t}\n\tother = {\n\t}\n}"
        )
        report = self.scan()
        by_id = {item["identifier"]: item for item in self.consumers(report, "launchd-loaded")}
        self.assertIn("launchctl print gui/501/com.agent-engineers.ghost", by_id["com.agent-engineers.ghost"]["checkpoint"])
        self.assertIn(
            "sudo launchctl print system/com.agent-engineers.sysghost", by_id["com.agent-engineers.sysghost"]["checkpoint"]
        )
        self.assertEqual(by_id["com.agent-engineers.ghost"]["activity"], "active")

    def test_system_domain_permission_failure_is_root_gap_and_generic_failure_is_unavailable(self) -> None:
        self.answers[("launchctl", "print", "system")] = fail("Operation not permitted")
        self.assertEqual(self.status(self.scan(), "launchctl-system-domain"), "not scanned (needs root)")
        self.answers[("launchctl", "print", "system")] = fail("Could not find /var/root/x: not permitted to guess")
        self.assertEqual(self.status(self.scan(), "launchctl-system-domain"), "not scanned (unavailable)")
        self.answers[("launchctl", "print", "system")] = ok("system = {\n}")
        self.assertEqual(self.status(self.scan(), "launchctl-system-domain"), "partial")
        self.answers[("launchctl", "print", "system")] = fail("Bad request.")
        report = self.scan()
        self.assertEqual(self.status(report, "launchctl-system-domain"), "not scanned (unavailable)")
        self.assertFalse(report["coverage_complete"])

    def test_unparsable_launchctl_list_is_partial(self) -> None:
        self.answers[("launchctl", "list")] = ok("garbage")
        report = self.scan()
        self.assertEqual(self.status(report, "launchctl-list"), "partial")
        self.assertFalse(report["coverage_complete"])

    def test_daemon_load_state_comes_from_system_domain(self) -> None:
        self.write_plist(self.daemons, "d", {"Label": "com.agent-engineers.d", "Program": "/bin/d"})
        self.answers[("launchctl", "print", "system")] = ok("services = {\n\t\t0\t-\tcom.agent-engineers.d\n}")
        report = self.scan()
        [daemon] = self.consumers(report, "launchd-daemon")
        self.assertEqual(daemon["activity"], "active")
        self.assertEqual(self.consumers(report, "launchd-loaded"), [])

    def test_missing_system_folder_is_scanned_with_note(self) -> None:
        report = self.scan(system_launchd_daemons=self.system / "absent")
        self.assertEqual(self.status(report, "launchd-daemons"), "scanned")
        self.assertIn("folder absent", self.record(report, "launchd-daemons")["notes"])


class CronTests(ScannerTestCase):
    def test_crontab_match_records_line_number_not_text(self) -> None:
        self.answers[("crontab", "-l")] = ok(
            "MAILTO=x\n0 * * * * /opt/agent-engineers/run --flag-value-9\n# 1 * * * * agent_engineers old"
        )
        report = self.scan()
        by_id = {item["identifier"]: item for item in self.consumers(report, "cron")}
        self.assertEqual(by_id["crontab line 2"]["activity"], "active")
        self.assertEqual(by_id["crontab line 3"]["activity"], "inactive")
        self.assertIn("crontab -l", by_id["crontab line 2"]["checkpoint"])
        self.assertNotIn("flag-value-9", json.dumps(report))

    def test_no_crontab_is_scanned_and_other_failures_are_unavailable(self) -> None:
        report = self.scan()
        self.assertEqual(self.status(report, "user-crontab"), "scanned")
        self.answers[("crontab", "-l")] = fail("crontab: tmp/tmp.123: Permission denied")
        self.assertEqual(self.status(self.scan(), "user-crontab"), "not scanned (unavailable)")

    def test_system_and_root_crontabs_restore_their_own_targets(self) -> None:
        self.system_crontab.parent.mkdir(parents=True)
        self.system_crontab.write_text("0 0 * * * root agent-engineers\n", encoding="utf-8")
        self.root_crontab.parent.mkdir(parents=True)
        self.root_crontab.write_text("0 0 * * * agent-engineers\n", encoding="utf-8")
        report = self.scan()
        by_id = {item["identifier"]: item for item in self.consumers(report, "cron")}
        self.assertIn("sudo cp <saved copy> ~/system/etc/crontab", by_id["system crontab line 1"]["undo"])
        self.assertIn("crontab -u root", by_id["root crontab line 1"]["undo"])
        self.assertNotIn("crontab -l saved", by_id["root crontab line 1"]["checkpoint"].replace("-u root -l", ""))

    def test_root_crontab_permission_error_is_root_gap(self) -> None:
        with mock.patch.object(self.module.Path, "read_text", side_effect=PermissionError):
            report = self.scan()
        self.assertEqual(self.status(report, "root-crontab"), "not scanned (needs root)")
        self.assertEqual(self.status(report, "system-crontab"), "partial")


class LoginAndBackgroundTests(ScannerTestCase):
    def test_login_item_matched_by_path_and_by_launcher_content(self) -> None:
        launcher = self.system / "innocent.command"
        launcher.write_text("#!/bin/sh\ncd ~/Documents/GitHub/agent-engineers && ./start\n", encoding="utf-8")
        items = [
            {"name": "Helper", "path": "/Applications/agent-engineers/Helper"},
            {"name": "Starter", "path": str(launcher)},
            {"name": "Unrelated", "path": "/Applications/Calculator.app"},
        ]
        self.answers[LOGIN_KEY] = ok(json.dumps(items))
        report = self.scan()
        by_id = {item["identifier"]: item for item in self.consumers(report, "login-item")}
        self.assertEqual(set(by_id), {"Helper", "Starter"})
        self.assertIn("match in path", by_id["Helper"]["evidence"])
        self.assertIn("match in target", by_id["Starter"]["evidence"])

    def test_login_item_app_bundle_identifier_matches(self) -> None:
        app = self.system / "Thing.app" / "Contents"
        app.mkdir(parents=True)
        (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.agent-engineers.thing"}))
        self.answers[LOGIN_KEY] = ok(json.dumps([{"name": "Thing", "path": str(app.parent)}]))
        [item] = self.consumers(self.scan(), "login-item")
        self.assertIn("match in target", item["evidence"])

    def test_osascript_failure_is_unavailable_and_incomplete(self) -> None:
        self.answers[LOGIN_KEY] = fail("Not authorized to send Apple events")
        report = self.scan()
        self.assertEqual(self.status(report, "login-items"), "not scanned (unavailable)")
        self.assertFalse(report["coverage_complete"])
        self.answers[LOGIN_KEY] = ok("not json")
        self.assertEqual(self.status(self.scan(), "login-items"), "not scanned (unavailable)")

    def test_background_items_privilege_generic_and_success(self) -> None:
        self.assertEqual(self.status(self.scan(), "background-task-management"), "not scanned (needs root)")
        self.answers[("sfltool", "dumpbtm")] = fail("unknown failure")
        self.assertEqual(self.status(self.scan(), "background-task-management"), "not scanned (unavailable)")
        self.answers[("sfltool", "dumpbtm")] = ok("item a\n\nitem agent-engineers here\n")
        report = self.scan()
        [item] = self.consumers(report, "background-item")
        self.assertEqual(item["identifier"], "btm item 2")
        self.assertIn("sfltool dumpbtm", item["checkpoint"])
        self.assertIn("Allow in the Background", item["undo"])
        self.tools.discard("sfltool")
        self.assertEqual(self.status(self.scan(), "background-task-management"), "not scanned (unavailable)")


class ProcessTests(ScannerTestCase):
    def test_processes_exclude_self_and_ancestors_and_omit_arguments(self) -> None:
        self.answers[("ps", "-axww", "-o", "pid=,ppid=,command=")] = ok(
            "    1     0 /sbin/launchd\n"
            "   50     1 /bin/zsh -c agent-engineers-parent\n"
            "  100    50 /bin/zsh -c 'python3 scripts/scan_agent_engineers_deps.py"
            " --output inventories/agent-engineers-dependencies-x.json'\n"
            "  200   100 python3 scripts/scan_agent_engineers_deps.py\n"
            "  300     1 /usr/bin/python3 /opt/agent-engineers/daemon.py --secret-arg-1\n"
            "  400     1 /opt/agent-engineers/bin/worker\n"
        )
        report = self.scan()
        by_id = {item["identifier"]: item for item in self.consumers(report, "process")}
        self.assertEqual(set(by_id), {"pid 50", "pid 300", "pid 400"})
        self.assertIn("ancestor of the scanner", by_id["pid 50"]["evidence"])
        self.assertIn("match in arguments (not recorded)", by_id["pid 300"]["evidence"])
        self.assertNotIn("match in arguments (not recorded)", by_id["pid 400"]["evidence"])
        self.assertEqual(by_id["pid 300"]["description"], "running process python3")
        self.assertNotIn("secret-arg-1", json.dumps(report))
        self.assertIn("saved outside the repository", by_id["pid 300"]["checkpoint"])


class ProcessTableTests(ScannerTestCase):
    def test_missing_own_pid_makes_processes_partial(self) -> None:
        self.answers[("ps", "-axww", "-o", "pid=,ppid=,command=")] = ok("    1     0 /sbin/launchd")
        report = self.scan()
        self.assertEqual(self.status(report, "processes"), "partial")
        self.assertFalse(report["coverage_complete"])


class TermTests(ScannerTestCase):
    def test_short_terms_match_as_tokens_and_tiny_terms_are_dropped(self) -> None:
        (self.legacy / "pyproject.toml").write_text(
            '[project]\nname = "agent-engineers"\n[project.scripts]\naeng = "x:y"\nab = "x:z"\n', encoding="utf-8"
        )
        self.answers[("crontab", "-l")] = ok("0 * * * * aeng run\n0 * * * * beaengine\n")
        report = self.scan()
        self.assertIn({"match": "token", "term": "aeng"}, report["search_terms"])
        self.assertEqual(report["dropped_term_count"], 1)
        self.assertIn("identifiers under 3 characters cannot be searched", self.record(report, "legacy-identifiers")["notes"])
        self.assertEqual([item["identifier"] for item in self.consumers(report, "cron")], ["crontab line 1"])

    def test_derived_terms_from_package_plist_and_bin(self) -> None:
        (self.legacy / "package.json").write_text(
            json.dumps({"name": "legacy-dashboard", "bin": {"legacyctl": "x"}}), encoding="utf-8"
        )
        (self.legacy / "bin").mkdir()
        (self.legacy / "bin" / "ae-start").write_text("", encoding="utf-8")
        self.write_plist(self.legacy, "job", {"Label": "com.legacy.job"})
        terms = {entry["term"] for entry in self.scan()["search_terms"]}
        self.assertTrue({"legacy-dashboard", "legacyctl", "ae-start", "com.legacy.job"} <= terms)

    def test_missing_legacy_checkout_makes_coverage_incomplete(self) -> None:
        for child in self.legacy.iterdir():
            child.unlink()
        self.legacy.rmdir()
        report = self.scan()
        self.assertEqual(self.status(report, "legacy-identifiers"), "not scanned (unavailable)")
        self.assertFalse(report["coverage_complete"])

    def test_malformed_legacy_metadata_makes_coverage_incomplete(self) -> None:
        (self.legacy / "pyproject.toml").write_text("[project\nname=", encoding="utf-8")
        (self.legacy / "package.json").write_text("[1, 2]", encoding="utf-8")
        report = self.scan()
        self.assertEqual(self.status(report, "legacy-identifiers"), "partial")
        self.assertEqual(len(self.record(report, "legacy-identifiers")["skipped"]), 2)
        out = self.tmp / "o.json"
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.module.main(["--output", str(out), "--expect-none"], scanner=self.scanner()), 4)


class SanitizingTests(ScannerTestCase):
    def test_credential_shaped_names_are_redacted(self) -> None:
        self.write_plist(self.agents, "cred", {"Label": f"agent-engineers.{FAKE_PAT}", "Program": "/bin/x"})
        self.answers[LOGIN_KEY] = ok(json.dumps([{"name": f"agent-engineers {FAKE_SK}", "path": "/x"}]))
        self.answers[("ps", "-axww", "-o", "pid=,ppid=,command=")] = ok(f"  300     1 /opt/agent-engineers/{FAKE_PAT}")
        report = self.scan()
        text = json.dumps(report)
        self.assertNotIn(FAKE_PAT, text)
        self.assertNotIn(FAKE_SK, text)
        self.assertEqual(self.consumers(report, "launchd-agent")[0]["identifier"], REDACTED)
        self.assertEqual(self.consumers(report, "login-item")[0]["identifier"], REDACTED)
        self.assertEqual(self.consumers(report, "process")[0]["description"], REDACTED)
        self.assert_clean_file(report)

    def test_secret_shapes(self) -> None:
        shaped = self.module.is_secret_shaped
        self.assertTrue(shaped("gho_" + "a" * 24))
        self.assertTrue(shaped("xoxb-" + "1234567890-abc"))
        self.assertTrue(shaped("AKIA" + "ABCDEFGHIJ123456"))
        self.assertTrue(shaped("path/" + "Ab3" * 10))
        self.assertFalse(shaped("agent-engineers-dependencies-2026-12-18"))
        self.assertFalse(shaped("job 1b4e28ba-2fa1-11d2-883f-0016d3cca427 nightly"))
        self.assertFalse(shaped(REDACTED))

    def test_write_report_refuses_unsafe_values_without_printing_them(self) -> None:
        out = self.tmp / "refused" / "report.json"
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = self.module.write_report({"schema_version": "1.0", "x": [FAKE_PAT], "y": str(self.home) + "/z"}, out)
        self.assertEqual(code, 2)
        self.assertFalse(out.exists())
        self.assertNotIn(FAKE_PAT, stderr.getvalue())
        self.assertIn("/x/0", stderr.getvalue())

    def test_main_returns_2_when_write_is_refused(self) -> None:
        scanner = self.scanner()
        with mock.patch.object(scanner, "scan", return_value={"schema_version": "1.0", "x": FAKE_PAT}):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(self.module.main(["--output", str(self.tmp / "r.json")], scanner=scanner), 2)


class MainTests(ScannerTestCase):
    def run_main(self, *flags: str, scanner: Any = None) -> int:
        out = self.tmp / "cli" / "report.json"
        with redirect_stderr(io.StringIO()):
            code: int = self.module.main(["--output", str(out), *flags], scanner=scanner or self.scanner())
        self.assertTrue(out.exists())
        return code

    def test_expect_none_exit_codes(self) -> None:
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.run_main("--expect-none"), 5)
        self.assertEqual(self.run_main("--expect-none", "--accept-permitted-gaps"), 0)
        self.answers[("crontab", "-l")] = ok("0 * * * * agent-engineers")
        self.assertEqual(self.run_main("--expect-none", "--accept-permitted-gaps"), 3)
        self.answers[LOGIN_KEY] = fail("x")
        self.assertEqual(self.run_main("--expect-none", "--accept-permitted-gaps"), 4)

    def test_unavailable_source_gives_4_even_with_zero_consumers(self) -> None:
        self.tools.discard("openclaw")
        self.assertEqual(self.run_main("--expect-none"), 4)

    def test_skip_github_runs_no_gh_and_is_incomplete(self) -> None:
        scanner = self.scanner()
        out = self.tmp / "skip.json"
        with redirect_stderr(io.StringIO()):
            code = self.module.main(["--output", str(out), "--skip-github", "--expect-none"], scanner=scanner)
        self.assertEqual(code, 4)
        self.assertFalse(any(call[0] == "gh" for call in self.fake.calls))
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertFalse(report["coverage_complete"])
        self.assertEqual(self.status(report, "github-workflows"), "not scanned (skipped by flag)")

    def test_main_builds_default_scanner(self) -> None:
        fake_scanner = mock.Mock()
        fake_scanner.scan.return_value = self.scan()
        with mock.patch.object(self.module, "DependencyScanner", return_value=fake_scanner) as factory:
            with redirect_stderr(io.StringIO()):
                self.assertEqual(self.module.main(["--output", str(self.tmp / "d.json"), "--skip-github"]), 0)
        factory.assert_called_once_with(skip_github=True)

    def test_default_dependencies_are_resolved_from_module(self) -> None:
        with mock.patch.object(self.module, "run_command", return_value=ok()) as run:
            scanner = self.module.DependencyScanner(home=self.home, locate=lambda name: None)
        self.assertIs(scanner.run, run)
        self.assertEqual(scanner.system_launchd_daemons, Path("/Library/LaunchDaemons"))


if __name__ == "__main__":
    unittest.main()
