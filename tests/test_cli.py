from __future__ import annotations

import errno
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Iterator
from unittest import mock

from agent_platform import cli
from agent_platform.backup import CORRUPT_ARCHIVE_MESSAGE, BackupManager, BackupResult
from agent_platform.inventory import CommandResult, InventoryCollector
from agent_platform.schema import load_schema, validate

REPO_ROOT = Path(__file__).resolve().parents[1]
INVENTORIES = REPO_ROOT / "inventories"
COMMON_KEYS = {
    "ok",
    "operation",
    "changed",
    "checks",
    "warnings",
    "required_user_actions",
    "rollback_checkpoint",
}
CHECKSUM_ERROR = "Disposable restore checksums do not match source snapshot"
CONTENT_MARKER = "SYNTHETIC-CONTENT-MARKER-7f3a"
_INVENTORY_SNAPSHOT: dict[str, bytes] = {}


# Unencrypted backups ask `mount` whether the destination is local. These
# tests are not about that check (tests/test_backup_mounts.py is), so a fake
# answers "local" instead of running the real tool.
_LOCAL_MOUNT_PATCH = mock.patch("agent_platform.backup.is_on_local_filesystem", return_value=True)


def _snapshot_inventories() -> dict[str, bytes]:
    return {str(path.relative_to(INVENTORIES)): path.read_bytes() for path in sorted(INVENTORIES.rglob("*")) if path.is_file()}


def setUpModule() -> None:
    _LOCAL_MOUNT_PATCH.start()
    _INVENTORY_SNAPSHOT.update(_snapshot_inventories())


def tearDownModule() -> None:
    _LOCAL_MOUNT_PATCH.stop()
    if _snapshot_inventories() != _INVENTORY_SNAPSHOT:
        raise AssertionError("CLI tests changed files under inventories/")
    status = subprocess.run(
        ("git", "status", "--porcelain", "inventories/"),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if status.returncode != 0 or status.stdout:
        raise AssertionError("git status --porcelain inventories/ is not clean")


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = cli.main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


@contextmanager
def fixture_root() -> Iterator[Path]:
    """A disposable folder under /tmp, never the operator's home."""
    with tempfile.TemporaryDirectory(prefix="acp-cli-test-", dir="/tmp") as directory:
        yield Path(directory).resolve()


def make_source(root: Path) -> Path:
    source = root / "source"
    (source / "cron").mkdir(parents=True)
    (source / "openclaw.json").write_text('{"mode":"test"}')
    (source / "cron" / "jobs.json").write_text('{"jobs":[]}')
    return source


def partial_write(path: Path, *args: Any, **kwargs: Any) -> int:
    """Stands in for Path.write_text: writes a fragment, then fails."""
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("{")
    raise OSError(errno.ENOSPC, "No space left on device", str(path))


class FakeCollector:
    data: dict[str, Any] = {"schema_version": "1.0", "tools": {"git": {"present": True}}}
    error: BaseException | None = None
    calls: list[list[Path]] = []

    def __init__(self, *, repositories: list[Path]) -> None:
        FakeCollector.calls.append(list(repositories))

    def collect(self) -> dict[str, Any]:
        if FakeCollector.error is not None:
            raise FakeCollector.error
        return dict(FakeCollector.data)


class CliTestCase(unittest.TestCase):
    def assert_envelope(self, envelope: dict[str, Any], operation: str) -> None:
        self.assertTrue(COMMON_KEYS <= set(envelope), envelope)
        self.assertEqual(envelope["operation"], operation)
        self.assertIsInstance(envelope["checks"], list)
        self.assertIsInstance(envelope["warnings"], list)
        self.assertEqual(envelope["required_user_actions"], [])

    def assert_json_failure(self, result: tuple[int, str, str], operation: str, *, changed: bool) -> dict[str, Any]:
        code, stdout, stderr = result
        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        self.assertNotIn("Traceback", stdout)
        envelope = json.loads(stdout)
        self.assert_envelope(envelope, operation)
        self.assertIs(envelope["ok"], False)
        self.assertIs(envelope["changed"], changed)
        self.assertEqual(envelope["checks"], [{"name": "command-execution", "status": "failed"}])
        self.assertIsNone(envelope["rollback_checkpoint"])
        self.assertIsInstance(envelope["error"], str)
        self.assertNotIn("\n", envelope["error"])
        return envelope

    def assert_text_failure(self, result: tuple[int, str, str]) -> str:
        code, stdout, stderr = result
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertNotIn("Traceback", stderr)
        self.assertEqual(stderr.count("\n"), 1)
        self.assertTrue(stderr.endswith("\n"))
        return stderr


class BackupCliTests(CliTestCase):
    def test_corrupt_archive_message_is_shown(self) -> None:
        """test_corrupt_archive_message_is_shown: safe_error_message passes
        the corrupt compressed stream message through unchanged."""
        self.assertEqual(cli.safe_error_message(ValueError(CORRUPT_ARCHIVE_MESSAGE)), CORRUPT_ARCHIVE_MESSAGE)

    def test_dry_run_json_success_has_all_envelope_keys(self) -> None:
        with fixture_root() as root:
            source = make_source(root)
            destination = root / "backups"
            code, stdout, stderr = run_cli(
                ["backup", "--source", str(source), "--backup-dir", str(destination), "--dry-run", "--json"]
            )
            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            envelope = json.loads(stdout)
            self.assert_envelope(envelope, "backup")
            self.assertIs(envelope["ok"], True)
            self.assertIs(envelope["changed"], False)
            self.assertFalse(destination.exists())

    def test_missing_source_json(self) -> None:
        with fixture_root() as root:
            missing = root / "does-not-exist"
            destination = root / "backups"
            envelope = self.assert_json_failure(
                run_cli(["backup", "--source", str(missing), "--backup-dir", str(destination), "--dry-run", "--json"]),
                "backup",
                changed=False,
            )
            self.assertIn("OpenClaw state directory not found", envelope["error"])
            self.assertIn(str(missing), envelope["error"])
            self.assertEqual(envelope["warnings"], [])
            self.assertFalse(destination.exists())

    def test_missing_source_text(self) -> None:
        with fixture_root() as root:
            missing = root / "does-not-exist"
            stderr = self.assert_text_failure(
                run_cli(["backup", "--source", str(missing), "--backup-dir", str(root / "backups")])
            )
            self.assertIn("OpenClaw state directory not found", stderr)

    def test_group_readable_destination_is_refused(self) -> None:
        with fixture_root() as root:
            source = make_source(root)
            destination = root / "backups"
            destination.mkdir()
            destination.chmod(0o755)
            argv = ["backup", "--source", str(source), "--backup-dir", str(destination)]
            envelope = self.assert_json_failure(run_cli([*argv, "--json"]), "backup", changed=False)
            self.assertIn("Backup root must not grant group/other access", envelope["error"])
            self.assertEqual(list(destination.iterdir()), [])
            stderr = self.assert_text_failure(run_cli(argv))
            self.assertIn("Backup root must not grant group/other access", stderr)

    def test_regular_file_destination_is_refused(self) -> None:
        with fixture_root() as root:
            source = make_source(root)
            destination = root / "backups"
            destination.write_text("not a directory")
            envelope = self.assert_json_failure(
                run_cli(["backup", "--source", str(source), "--backup-dir", str(destination), "--json"]),
                "backup",
                changed=False,
            )
            self.assertIn(str(destination), envelope["error"])
            self.assertIn("Not a directory", envelope["error"])

    def _controlled_result(self, root: Path) -> BackupResult:
        checkpoint = root / "backups" / "openclaw-20260101T000000.000000Z"
        return BackupResult(True, True, 2, checkpoint, checkpoint / "openclaw-state.tar.gz", checkpoint / "manifest.json", 1)

    def test_success_output_is_unchanged_in_both_modes(self) -> None:
        with fixture_root() as root:
            result = self._controlled_result(root)
            expected = (
                json.dumps(
                    {
                        "ok": True,
                        "operation": "backup",
                        "changed": True,
                        "checks": [
                            {"name": "file-enumeration", "status": "passed", "count": 2},
                            {"name": "symlinks-recorded-not-followed", "status": "passed", "count": 1},
                            {"name": "disposable-restore", "status": "passed"},
                            {"name": "age-encryption", "status": "skipped"},
                        ],
                        "warnings": [
                            "Live logs and the tmp/ scratch directory are intentionally excluded from rollback state.",
                            "The archive is not encrypted; keep it on an encrypted, access-controlled "
                            "volume that is not synchronized, or pass --encrypt-to.",
                        ],
                        "required_user_actions": [],
                        "rollback_checkpoint": str(result.checkpoint_dir),
                        "archive": str(result.archive),
                        "manifest": str(result.manifest),
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n"
            )
            manager = mock.Mock()
            manager.return_value.create.return_value = result
            with mock.patch.object(cli, "BackupManager", manager):
                for extra in ([], ["--json"]):
                    code, stdout, stderr = run_cli(["backup", "--backup-dir", str(root / "backups"), *extra])
                    self.assertEqual((code, stdout, stderr), (0, expected, ""))

    def test_unexpected_exceptions_propagate(self) -> None:
        with fixture_root() as root:
            manager = mock.Mock()
            manager.return_value.create.side_effect = RuntimeError("unexpected")
            with mock.patch.object(cli, "BackupManager", manager):
                with self.assertRaises(RuntimeError):
                    run_cli(["backup", "--backup-dir", str(root / "backups"), "--json"])

    def test_overlapping_destination_returns_envelope(self) -> None:
        with fixture_root() as root:
            source = make_source(root)
            envelope = self.assert_json_failure(
                run_cli(["backup", "--source", str(source), "--backup-dir", str(source / "backups"), "--dry-run", "--json"]),
                "backup",
                changed=False,
            )
            self.assertIn("must not overlap the source", envelope["error"])
            self.assertIn(str(source), envelope["error"])
            self.assertFalse((source / "backups").exists())

    def test_source_change_returns_envelope(self) -> None:
        with fixture_root() as root:
            source = make_source(root)
            destination = root / "backups"

            def hook(manager: BackupManager) -> None:
                (source / "cron" / "new.json").write_text("{}")

            with mock.patch.object(BackupManager, "_after_enumeration", autospec=True, side_effect=hook):
                envelope = self.assert_json_failure(
                    run_cli(["backup", "--source", str(source), "--backup-dir", str(destination), "--json"]),
                    "backup",
                    changed=True,
                )
            self.assertIn("cron/new.json", envelope["error"])
            self.assertIn("Stop the Gateway and retry.", envelope["error"])

    def _checksum_failure(self, root: Path, destination: Path) -> dict[str, Any]:
        source = make_source(root)
        argv = ["backup", "--source", str(source), "--backup-dir", str(destination), "--json"]
        preflight = run_cli([*argv, "--dry-run"])
        self.assertEqual(preflight[0], 0)
        with mock.patch.object(BackupManager, "verify_archive", side_effect=ValueError(CHECKSUM_ERROR)):
            envelope = self.assert_json_failure(run_cli(argv), "backup", changed=True)
        self.assertEqual(envelope["error"], CHECKSUM_ERROR)
        return envelope

    def _leftover_checkpoints(self, destination: Path, known: set[str]) -> list[Path]:
        return [path for path in sorted(destination.iterdir()) if path.name not in known]

    def test_checksum_failure_reports_change_and_leftover_checkpoint(self) -> None:
        with fixture_root() as root:
            destination = root / "new-root" / "backups"
            envelope = self._checksum_failure(root, destination)
            leftovers = self._leftover_checkpoints(destination, set())
            self.assertEqual(len(leftovers), 1)
            self.assertTrue((leftovers[0] / "openclaw-state.tar.gz").is_file())
            self.assertEqual(len(envelope["warnings"]), 1)
            self.assertIn(str(leftovers[0]), envelope["warnings"][0])
            self.assertIn("not a verified rollback checkpoint", envelope["warnings"][0])

    def test_checksum_failure_in_existing_root_names_only_new_checkpoint(self) -> None:
        with fixture_root() as root:
            destination = root / "backups"
            destination.mkdir(mode=0o700)
            destination.chmod(0o700)
            older = destination / "openclaw-20200101T000000.000000Z"
            older.mkdir(mode=0o700)
            envelope = self._checksum_failure(root, destination)
            leftovers = self._leftover_checkpoints(destination, {older.name})
            self.assertEqual(len(leftovers), 1)
            self.assertTrue((leftovers[0] / "openclaw-state.tar.gz").is_file())
            self.assertEqual(len(envelope["warnings"]), 1)
            self.assertIn(str(leftovers[0]), envelope["warnings"][0])
            self.assertNotIn(str(older), envelope["warnings"][0])

    def test_checksum_failure_text_mode_mentions_leftover(self) -> None:
        with fixture_root() as root:
            source = make_source(root)
            destination = root / "backups"
            with mock.patch.object(BackupManager, "verify_archive", side_effect=ValueError(CHECKSUM_ERROR)):
                stderr = self.assert_text_failure(run_cli(["backup", "--source", str(source), "--backup-dir", str(destination)]))
            self.assertIn(CHECKSUM_ERROR, stderr)
            self.assertIn("not a verified rollback checkpoint", stderr)

    def test_unsafe_archive_message_is_one_line(self) -> None:
        with fixture_root() as root:
            source = make_source(root)
            error = ValueError("Unsafe archive member: openclaw/evil\nsecond line")
            with mock.patch.object(BackupManager, "verify_archive", side_effect=error):
                envelope = self.assert_json_failure(
                    run_cli(["backup", "--source", str(source), "--backup-dir", str(root / "backups"), "--json"]),
                    "backup",
                    changed=True,
                )
            self.assertEqual(envelope["error"], "Unsafe archive member: openclaw/evil second line")

    def test_unknown_value_error_does_not_disclose_contents(self) -> None:
        errors = [
            ValueError(f"invalid literal for int() with base 10: '{CONTENT_MARKER}'"),
            json.JSONDecodeError("Expecting value", f"{CONTENT_MARKER} payload", 0),
            UnicodeDecodeError("utf-8", CONTENT_MARKER.encode(), 0, 1, CONTENT_MARKER),
        ]
        with fixture_root() as root:
            for error in errors:
                manager = mock.Mock()
                manager.return_value.create.side_effect = error
                with mock.patch.object(cli, "BackupManager", manager):
                    argv = ["backup", "--backup-dir", str(root / "backups")]
                    for result in (run_cli(argv), run_cli([*argv, "--json"])):
                        self.assertEqual(result[0], 1)
                        self.assertNotIn(CONTENT_MARKER, result[1] + result[2])
                        self.assertNotIn("Traceback", result[1] + result[2])

    def test_os_error_text_does_not_disclose_contents(self) -> None:
        errors = [
            OSError(CONTENT_MARKER),
            PermissionError(f"Permission denied: {CONTENT_MARKER}"),
            OSError(errno.EIO, CONTENT_MARKER),
            OSError(errno.EIO, CONTENT_MARKER, "/tmp/acp-file"),
        ]
        with fixture_root() as root:
            for error in errors:
                manager = mock.Mock()
                manager.return_value.create.side_effect = error
                with mock.patch.object(cli, "BackupManager", manager):
                    argv = ["backup", "--backup-dir", str(root / "backups")]
                    envelope = self.assert_json_failure(run_cli([*argv, "--json"]), "backup", changed=False)
                    self.assertNotIn(CONTENT_MARKER, json.dumps(envelope))
                    stderr = self.assert_text_failure(run_cli(argv))
                    self.assertNotIn(CONTENT_MARKER, stderr)
            manager = mock.Mock()
            manager.return_value.create.side_effect = errors[-1]
            with mock.patch.object(cli, "BackupManager", manager):
                envelope = self.assert_json_failure(
                    run_cli(["backup", "--backup-dir", str(root / "backups"), "--json"]),
                    "backup",
                    changed=False,
                )
            self.assertEqual(envelope["error"], f"{os.strerror(errno.EIO)}: /tmp/acp-file")

    def test_inspection_failure_warns_without_claiming_a_change(self) -> None:
        with fixture_root() as root:
            destination = root / "backups"
            denied = PermissionError(errno.EACCES, "Permission denied", str(destination))
            with mock.patch.object(cli, "_missing_ancestors", side_effect=denied):
                envelope = self.assert_json_failure(
                    run_cli(["backup", "--source", str(root / "missing"), "--backup-dir", str(destination), "--json"]),
                    "backup",
                    changed=False,
                )
            self.assertIn("OpenClaw state directory not found", envelope["error"])
            self.assertEqual(len(envelope["warnings"]), 1)
            self.assertIn(f"Could not inspect {destination}", envelope["warnings"][0])

    def test_unresolvable_paths_return_an_envelope(self) -> None:
        gone = FileNotFoundError(errno.ENOENT, "No such file or directory")
        for argv in (
            ["backup", "--backup-dir", "relative-backups", "--source", "missing", "--json"],
            ["inventory", "--output", "relative/out.json", "--repository", "repo", "--json"],
        ):
            collector = mock.Mock()
            collector.return_value.collect.side_effect = gone
            with (
                mock.patch.object(Path, "resolve", side_effect=gone),
                mock.patch.object(os.path, "abspath", side_effect=gone),
                mock.patch.object(cli, "InventoryCollector", collector),
            ):
                envelope = self.assert_json_failure(run_cli(argv), argv[0], changed=False)
            self.assertEqual(envelope["error"], os.strerror(errno.ENOENT))


class InventoryCliTests(CliTestCase):
    def setUp(self) -> None:
        FakeCollector.error = None
        FakeCollector.calls = []
        patcher = mock.patch.object(cli, "InventoryCollector", FakeCollector)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.enterContext(fixture_root())
        self.repository = self.root / "repo"
        self.repository.mkdir()

    def argv(self, output: Path, *extra: str) -> list[str]:
        return ["inventory", "--output", str(output), "--repository", str(self.repository), *extra]

    def test_json_success_writes_output_and_envelope(self) -> None:
        output = self.root / "out.json"
        code, stdout, stderr = run_cli(self.argv(output, "--json"))
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(output.read_text()), FakeCollector.data)
        self.assertEqual(output.read_text(), json.dumps(FakeCollector.data, indent=2, sort_keys=True) + "\n")
        envelope = json.loads(stdout)
        self.assert_envelope(envelope, "inventory")
        self.assertEqual(
            envelope,
            {
                "ok": True,
                "operation": "inventory",
                "changed": True,
                "checks": [{"name": "sanitized-inventory", "status": "passed"}],
                "warnings": [],
                "required_user_actions": [],
                "rollback_checkpoint": None,
                "output": str(output.resolve()),
            },
        )
        self.assertEqual(FakeCollector.calls, [[self.repository]])

    def test_text_success_prints_inventory_data(self) -> None:
        output = self.root / "out.json"
        code, stdout, stderr = run_cli(self.argv(output))
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(stdout, json.dumps(FakeCollector.data, indent=2, sort_keys=True) + "\n")
        self.assertEqual(json.loads(output.read_text()), FakeCollector.data)

    def test_failure_before_mutation(self) -> None:
        output = self.root / "nested" / "out.json"
        FakeCollector.error = PermissionError(errno.EACCES, "Permission denied", str(self.repository))
        envelope = self.assert_json_failure(run_cli(self.argv(output, "--json")), "inventory", changed=False)
        self.assertEqual(envelope["error"], f"Permission denied: {self.repository}")
        self.assertFalse(output.parent.exists())
        stderr = self.assert_text_failure(run_cli(self.argv(output)))
        self.assertIn(f"Permission denied: {self.repository}", stderr)

    def test_failure_after_output_parent_created(self) -> None:
        output = self.root / "nested" / "out.json"

        def refuse(path: Path, *args: Any, **kwargs: Any) -> int:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))

        with mock.patch.object(Path, "write_text", refuse):
            envelope = self.assert_json_failure(run_cli(self.argv(output, "--json")), "inventory", changed=True)
        self.assertEqual(envelope["error"], f"Permission denied: {output}")
        self.assertTrue(output.parent.is_dir())
        self.assertFalse(output.exists())

    def test_failure_after_partial_nested_directory_creation(self) -> None:
        output = self.root / "a" / "b" / "out.json"

        def partial_mkdir(path: Path, *args: Any, **kwargs: Any) -> None:
            os.mkdir(self.root / "a")
            raise PermissionError(errno.EACCES, "Permission denied", str(path))

        with mock.patch.object(Path, "mkdir", partial_mkdir):
            self.assert_json_failure(run_cli(self.argv(output, "--json")), "inventory", changed=True)
        self.assertTrue((self.root / "a").is_dir())
        self.assertFalse((self.root / "a" / "b").exists())

    def test_partial_write_to_new_file(self) -> None:
        output = self.root / "out.json"
        with mock.patch.object(Path, "write_text", partial_write):
            envelope = self.assert_json_failure(run_cli(self.argv(output, "--json")), "inventory", changed=True)
        self.assertEqual(envelope["error"], f"No space left on device: {output}")

    def test_partial_write_to_existing_file(self) -> None:
        output = self.root / "out.json"
        output.write_text("previous inventory\n")
        with mock.patch.object(Path, "write_text", partial_write):
            envelope = self.assert_json_failure(run_cli(self.argv(output, "--json")), "inventory", changed=True)
            stderr = self.assert_text_failure(run_cli(self.argv(output)))
        self.assertNotIn("previous inventory", json.dumps(envelope) + stderr)
        self.assertIn("No space left on device", stderr)

    def test_conversion_errors_do_not_disclose_contents(self) -> None:
        output = self.root / "out.json"
        for error in (
            ValueError(f"could not convert string to float: '{CONTENT_MARKER}'"),
            UnicodeDecodeError("utf-8", CONTENT_MARKER.encode(), 0, 1, "invalid start byte"),
        ):
            FakeCollector.error = error
            for argv in (self.argv(output), self.argv(output, "--json")):
                code, stdout, stderr = run_cli(argv)
                self.assertEqual(code, 1)
                self.assertNotIn(CONTENT_MARKER, stdout + stderr)
                self.assertNotIn("Traceback", stdout + stderr)
        self.assertFalse(output.exists())


# Built at runtime so no credential-shaped literal is committed.
PLANTED_SECRET = "sk-" + "Z" * 40
PLANTED_RECIPIENT = "age1" + "q" * 58


class InventoryDryRunTests(CliTestCase):
    def setUp(self) -> None:
        FakeCollector.error = None
        FakeCollector.calls = []
        patcher = mock.patch.object(cli, "InventoryCollector", FakeCollector)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.enterContext(fixture_root())

    def test_json_dry_run_reports_planned_path_and_writes_nothing(self) -> None:
        output = self.root / "nested" / "out.json"
        code, stdout, stderr = run_cli(["inventory", "--dry-run", "--json", "--output", str(output)])
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(
            json.loads(stdout),
            {
                "ok": True,
                "operation": "inventory",
                "changed": False,
                "checks": [{"name": "sanitized-inventory", "status": "passed"}],
                "warnings": [],
                "required_user_actions": [],
                "rollback_checkpoint": None,
                "output": str(output),
            },
        )
        self.assertFalse(output.parent.exists())

    def test_text_dry_run_prints_inventory_data(self) -> None:
        output = self.root / "out.json"
        code, stdout, stderr = run_cli(["inventory", "--dry-run", "--output", str(output)])
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout), FakeCollector.data)
        self.assertFalse(output.exists())

    def test_dry_run_failure_reports_no_change(self) -> None:
        output = self.root / "out.json"

        def fail(collector: FakeCollector) -> dict[str, Any]:
            # Another writer creating the file is not a change made by a dry run.
            output.write_text("other\n")
            raise PermissionError(errno.EACCES, "Permission denied", str(self.root))

        with mock.patch.object(FakeCollector, "collect", fail):
            envelope = self.assert_json_failure(
                run_cli(["inventory", "--dry-run", "--json", "--output", str(output)]), "inventory", changed=False
            )
        self.assertEqual(envelope["warnings"], [])


class VerboseTests(CliTestCase):
    def setUp(self) -> None:
        self.root = self.enterContext(fixture_root())
        self.home = self.root / "home-marker"
        self.repository = self.home / "repo-marker"
        self.repository.mkdir(parents=True)
        self.enterContext(
            mock.patch.dict(os.environ, {"HOME": str(self.home), "OPENAI_API_KEY": PLANTED_SECRET, "ANTHROPIC_API_KEY": ""})
        )
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
            os.environ.pop(name, None)

    def assert_clean(self, stderr: str) -> None:
        for planted in (PLANTED_SECRET, PLANTED_RECIPIENT, CONTENT_MARKER, str(self.root), "marker", "~", "/"):
            self.assertNotIn(planted, stderr)

    def fake_collector(self, *, repositories: list[Path]) -> InventoryCollector:
        def run(command: tuple[str, ...], timeout: float) -> CommandResult:
            planted = f"{CONTENT_MARKER} {PLANTED_SECRET} {PLANTED_RECIPIENT} {self.home}/x"
            if command == ("claude", "plugin", "list", "--json"):
                return CommandResult(0, json.dumps([{"id": f"ecc@{planted}", "version": planted}]), "", False)
            if command == ("codex", "--version"):
                return CommandResult(1, "", planted, False)
            if command[0] == "git" and "status" in command:
                return CommandResult(0, f" M {planted}", "", False)
            return CommandResult(0, planted, "", False)

        return InventoryCollector(
            locate=lambda name: None if name in ("groq", "codex-missing") else f"{self.home}/bin/{name}",
            run=run,
            home=self.home,
            repositories=repositories,
        )

    def test_inventory_lines_hold_only_fixed_words_and_counts(self) -> None:
        output = self.root / "out.json"
        argv = ["inventory", "--json", "--output", str(output), "--repository", str(self.repository)]
        expected = [
            "inventory: collection started",
            "inventory: runners ready=6 missing=1 timeout=0 error=1",
            "inventory: providers configured=1",
            "inventory: ECC plugin claude detected",
            "inventory: ECC plugin codex unknown",
            "inventory: repositories count=1",
        ]
        with mock.patch.object(cli, "InventoryCollector", self.fake_collector):
            for extra, last in ((["--dry-run"], "output not written"), ([], "output written")):
                with self.subTest(extra=extra):
                    quiet = run_cli([*argv, *extra])
                    code, stdout, stderr = run_cli([*argv, *extra, "--verbose"])
                    self.assertEqual((quiet[0], quiet[2], code), (0, "", 0))
                    self.assertEqual(stdout, quiet[1])
                    self.assertEqual(json.loads(stdout)["operation"], "inventory")
                    self.assertEqual(stderr.splitlines(), [*expected, f"inventory: {last}"])
                    self.assert_clean(stderr)

    def test_inventory_failures_print_only_the_start_line(self) -> None:
        argv = ["inventory", "--output", str(self.root / "out.json"), "--repository", str(self.repository), "--verbose"]
        with mock.patch.object(cli, "InventoryCollector", self.fake_collector):
            with mock.patch.object(Path, "write_text", partial_write):
                code, stdout, stderr = run_cli([*argv, "--json"])
                self.assertEqual((code, stderr), (1, "inventory: collection started\n"))
                self.assertIs(json.loads(stdout)["ok"], False)
                code, stdout, stderr = run_cli(argv)
        lines = stderr.splitlines()
        self.assertEqual((code, stdout, len(lines)), (1, "", 2))
        self.assertEqual(lines[0], "inventory: collection started")
        self.assertTrue(lines[1].startswith("agent-platform inventory: error: "))

    def backup_argv(self) -> list[str]:
        source = make_source(self.home)
        (source / f"{CONTENT_MARKER}-{PLANTED_SECRET}.json").write_text(f"{PLANTED_SECRET} {PLANTED_RECIPIENT}")
        os.symlink("openclaw.json", source / "link-marker")
        return ["backup", "--source", str(source), "--backup-dir", str(self.root / "backups-marker"), "--json", "--verbose"]

    def test_backup_lines_hold_only_fixed_words_and_counts(self) -> None:
        argv = self.backup_argv()

        def manager(*args: Any, **kwargs: Any) -> BackupManager:
            # An explicit staging folder keeps the case independent of where TMPDIR is.
            return BackupManager(*args, locate=lambda name: "/fake/age", staging_root=self.root / "staging", **kwargs)

        (self.root / "staging").mkdir()
        cases = (
            (["--dry-run", "--encrypt-to", PLANTED_RECIPIENT], "not-run", "not-run"),
            (["--allow-unencrypted"], "passed", "skipped"),
        )
        with mock.patch.object(cli, "BackupManager", manager):
            for extra, restore, encryption in cases:
                with self.subTest(extra=extra):
                    code, stdout, stderr = run_cli([*argv, *extra])
                    self.assertEqual(code, 0)
                    self.assertIs(json.loads(stdout)["ok"], True)
                    self.assertEqual(
                        stderr.splitlines(),
                        [
                            "backup: started",
                            "backup: files=3 links=1",
                            f"backup: restore check {restore}",
                            f"backup: encryption {encryption}",
                            "backup: finished",
                        ],
                    )
                    self.assert_clean(stderr)

    def test_backup_stdout_is_the_same_without_the_flag(self) -> None:
        argv = [*self.backup_argv(), "--dry-run"]
        stamp = r"openclaw-\d{8}T\d{6}\.\d{6}Z"
        loud = run_cli(argv)[1]
        quiet = run_cli([item for item in argv if item != "--verbose"])
        self.assertEqual(quiet[2], "")
        self.assertEqual(re.sub(stamp, "STAMP", loud), re.sub(stamp, "STAMP", quiet[1]))

    def test_backup_failure_prints_only_the_start_line(self) -> None:
        argv = self.backup_argv()
        with mock.patch.object(BackupManager, "verify_archive", side_effect=ValueError(CHECKSUM_ERROR)):
            code, stdout, stderr = run_cli(argv)
        self.assertEqual((code, stderr), (1, "backup: started\n"))
        self.assertEqual(json.loads(stdout)["error"], CHECKSUM_ERROR)


class DefaultRepositoryTests(unittest.TestCase):
    def test_no_default_repository_is_the_archived_agent_engineers(self) -> None:
        for path in cli.DEFAULT_REPOSITORIES:
            with self.subTest(path=path):
                self.assertNotIn("agent-engineers", path.lower())

    def test_committed_latest_inventory_still_validates(self) -> None:
        schema = load_schema(REPO_ROOT / "schemas" / "inventory.schema.json")
        document = json.loads((INVENTORIES / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(list(validate(document, schema)), [])


class TemporaryDirectoryVariantTests(CliTestCase):
    """The suite must pass with TMPDIR=/tmp and TMPDIR=$HOME/.openclaw/tmp.
    The second case uses a disposable home under /tmp, not the real one."""

    @contextmanager
    def tmpdir(self, path: Path) -> Iterator[None]:
        path.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(tempfile, "tempdir", str(path)), mock.patch.dict(os.environ, {"TMPDIR": str(path)}):
            yield

    def _exercise(self, root: Path) -> None:
        source = make_source(root)
        destination = root / "backups"
        code, stdout, stderr = run_cli(["backup", "--source", str(source), "--backup-dir", str(destination), "--json"])
        self.assertEqual((code, stderr), (0, ""))
        envelope = json.loads(stdout)
        self.assertIs(envelope["ok"], True)
        self.assertEqual(envelope["checks"][2], {"name": "disposable-restore", "status": "passed"})
        self.assert_json_failure(
            run_cli(["backup", "--source", str(root / "missing"), "--backup-dir", str(root / "other"), "--json"]),
            "backup",
            changed=False,
        )

    def test_tmpdir_under_tmp(self) -> None:
        with fixture_root() as root:
            with self.tmpdir(root / "tmp"):
                self._exercise(root)
                self.assertEqual(tempfile.gettempdir(), str(root / "tmp"))

    def test_tmpdir_under_disposable_home_openclaw_tmp(self) -> None:
        with fixture_root() as root:
            home = root / "home"
            with self.tmpdir(home / ".openclaw" / "tmp"), mock.patch.dict(os.environ, {"HOME": str(home)}):
                self._exercise(root)
                self.assertEqual(tempfile.gettempdir(), str(home / ".openclaw" / "tmp"))


if __name__ == "__main__":
    unittest.main()
