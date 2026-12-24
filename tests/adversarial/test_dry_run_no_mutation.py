"""Backup and inventory dry runs leave everything on disk untouched.

Each case hashes a whole temporary root before and after `backup --dry-run`
(source tree, destination, staging folder and TMPDIR) or `inventory --dry-run`
(output paths, TMPDIR and a real Git repository) and asserts that no entry was
created, deleted, written, chmodded or touched.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _support import openai_key, tree_snapshot

from agent_platform import cli
from agent_platform.backup import BackupManager
from agent_platform.inventory import CommandResult, InventoryCollector, run_command

RECIPIENT = "age1" + "q" * 58


def build_source(source: Path) -> None:
    """A small OpenClaw-like state tree with the awkward entry kinds."""
    (source / "cron").mkdir(parents=True)
    (source / "cron" / "jobs.json").write_text('{"jobs": []}\n', encoding="utf-8")
    (source / "agents" / "main" / "sessions").mkdir(parents=True)
    (source / "agents" / "main" / "sessions" / "s1.jsonl").write_text("{}\n", encoding="utf-8")
    (source / "openclaw.json").write_text('{"gateway": {}}\n', encoding="utf-8")
    (source / "empty").mkdir()
    (source / "private.json").write_text("{}\n", encoding="utf-8")
    os.chmod(source / "private.json", 0o600)
    # Excluded top-level folders and a credential-shaped name.
    (source / "logs").mkdir()
    (source / "logs" / "gateway.log").write_text("line\n", encoding="utf-8")
    (source / "tmp").mkdir()
    (source / "tmp" / "scratch").write_text("x\n", encoding="utf-8")
    (source / "credentials").mkdir()
    (source / "credentials" / (openai_key() + ".json")).write_text("{}\n", encoding="utf-8")
    # Symlinks: inside, dangling, to a folder and out of the tree.
    os.symlink("cron/jobs.json", source / "jobs-link")
    os.symlink("missing-target", source / "dangling")
    os.symlink("agents", source / "agents-link")
    os.symlink("/", source / "root-link")


class _FailingRun:
    """Records every command and fails it; never runs a real tool.

    As the `run` of an unencrypted backup it makes the `mount` check fail
    closed; as the `run` of an encrypted backup it would make age fail.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, command: tuple[str, ...], timeout: float = 5.0) -> CommandResult:
        self.calls.append(tuple(command))
        return CommandResult(1, "", "not available in tests", False)


class InventoryDryRunNoMutationTests(unittest.TestCase):
    """`inventory --dry-run` against a real Git repository with a stale index.

    Only the Git commands on that repository are real; `locate` and every other
    command are fakes, so Claude, Codex and OpenClaw never run.
    """

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.repository = self.root / "repo"
        self.work = self.root / "work"
        tmpdir = self.root / "tmpdir"
        for folder in (self.home, self.repository, self.work, tmpdir):
            folder.mkdir()
        git = shutil.which("git")
        assert git is not None, "git is required"
        self.git = git
        # Built from scratch so no GIT_* variable or user config leaks in.
        self.git_env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
        tracked = self.repository / "tracked.txt"
        tracked.write_text("content\n", encoding="utf-8")
        self.run_git("init", "--quiet")
        self.run_git("add", "tracked.txt")
        self.run_git("-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "--quiet", "-m", "initial")
        # Same content, different file time: the index's cached stat is stale.
        os.utime(tracked, (1_000_000_000, 1_000_000_000))
        self.real_calls: list[tuple[str, ...]] = []
        for patcher in (
            mock.patch.object(tempfile, "tempdir", str(tmpdir)),
            mock.patch.dict(os.environ, {"TMPDIR": str(tmpdir), "HOME": str(self.home)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_git(self, *args: str) -> None:
        command = (self.git, "-C", str(self.repository), *args)
        subprocess.run(command, env=self.git_env, check=True, capture_output=True, timeout=30)

    def run_fake(self, command: tuple[str, ...], timeout: float) -> CommandResult:
        if command[:3] == ("git", "-C", str(self.repository)):
            self.real_calls.append(command)
            return run_command((self.git, *command[1:]), timeout, env=self.git_env)
        return CommandResult(1, "", "not available in tests", False)

    def collector(self, *, repositories: list[Path]) -> InventoryCollector:
        return InventoryCollector(
            locate=lambda name: f"/fake/{name}", run=self.run_fake, home=self.home, repositories=repositories
        )

    def test_inventory_dry_run_changes_nothing(self) -> None:
        present = self.root / "present.json"
        present.write_text("previous inventory\n", encoding="utf-8")
        outputs: dict[str, list[str]] = {
            "missing": ["--output", str(self.root / "missing.json")],
            "parent-missing": ["--output", str(self.root / "nested" / "deeper" / "out.json")],
            "present": ["--output", str(present)],
            "default": [],
        }
        for name, output in outputs.items():
            for extra in ([], ["--json"], ["--verbose"], ["--json", "--verbose"]):
                with self.subTest(output=name, extra=extra):
                    argv = ["inventory", "--dry-run", "--repository", str(self.repository), *output, *extra]
                    before = tree_snapshot(self.root)
                    stdout = io.StringIO()
                    with (
                        contextlib.chdir(self.work),
                        mock.patch.object(cli, "InventoryCollector", self.collector),
                        contextlib.redirect_stdout(stdout),
                        contextlib.redirect_stderr(io.StringIO()),
                    ):
                        status = cli.main(argv)
                    after = tree_snapshot(self.root)
                    self.assertEqual(status, 0)
                    changed = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
                    self.assertEqual(changed, [], "dry run changed these entries")
                    document = json.loads(stdout.getvalue())
                    if "--json" in extra:
                        self.assertIs(document["changed"], False)
                    else:
                        self.assertEqual(document["repositories"][0]["status"], "ready")
                        self.assertFalse(document["repositories"][0]["dirty"])
        self.assertTrue(any("status" in command for command in self.real_calls))

    def test_dry_run_with_a_symlink_loop_output_fails_without_changes(self) -> None:
        loop = self.root / "loop"
        os.symlink("loop", loop)
        cases = {
            "file": loop,
            "parent": loop / "out.json",
            # stat() stops at the missing folder; resolving drops it and reaches the loop.
            "after-missing-folder": self.root / "missing" / ".." / "loop",
        }
        for name, output in cases.items():
            with self.subTest(loop=name):
                argv = ["inventory", "--dry-run", "--json", "--repository", str(self.repository), "--output", str(output)]
                before = tree_snapshot(self.root)
                stdout, stderr = io.StringIO(), io.StringIO()
                with (
                    mock.patch.object(cli, "InventoryCollector", self.collector),
                    contextlib.redirect_stdout(stdout),
                    contextlib.redirect_stderr(stderr),
                ):
                    status = cli.main(argv)
                self.assertEqual(tree_snapshot(self.root), before)
                self.assertEqual((status, stderr.getvalue()), (1, ""))
                envelope = json.loads(stdout.getvalue())
                self.assertIs(envelope["ok"], False)
                self.assertIs(envelope["changed"], False)
                self.assertEqual(envelope["error"], f"{os.strerror(errno.ELOOP)}: {output}")

    def test_plain_git_status_would_rewrite_the_stale_index(self) -> None:
        """The fixture is stale enough for the unchanged index above to mean something."""
        index = self.repository / ".git" / "index"
        before = index.read_bytes()
        self.run_git("status", "--porcelain=v1")
        self.assertNotEqual(index.read_bytes(), before)


class DryRunNoMutationTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "home" / ".openclaw"
        self.tmpdir = self.root / "tmpdir"
        self.staging = self.root / "staging"
        self.tmpdir.mkdir()
        self.staging.mkdir()
        build_source(self.source)
        # Any temporary file a dry run might create lands under the hashed root.
        patcher = mock.patch.object(tempfile, "tempdir", str(self.tmpdir))
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"TMPDIR": str(self.tmpdir), "HOME": str(self.root / "home")})
        env.start()
        self.addCleanup(env.stop)
        self.fake = _FailingRun()

    @contextlib.contextmanager
    def assert_untouched(self) -> Iterator[None]:
        before = tree_snapshot(self.root)
        yield
        after = tree_snapshot(self.root)
        changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
        self.assertEqual(changed, [], "dry run changed these entries")

    def destinations(self) -> dict[str, Callable[[], Path]]:
        def missing() -> Path:
            return self.root / "backups" / "nested" / "missing"

        def empty() -> Path:
            path = self.root / "backups-empty"
            path.mkdir(exist_ok=True)
            return path

        def populated() -> Path:
            path = self.root / "backups-populated"
            old = path / "openclaw-20260101T000000.000000Z"
            old.mkdir(parents=True, exist_ok=True)
            (old / "manifest.json").write_text("{}\n", encoding="utf-8")
            return path

        return {"missing": missing, "empty": empty, "populated": populated}

    def test_manager_dry_run_changes_nothing(self) -> None:
        options: dict[str, Callable[[Path], BackupManager]] = {
            "allow-unencrypted": lambda d: BackupManager(self.source, d, allow_unencrypted=True),
            "confirmed-local": lambda d: BackupManager(self.source, d),
            "encrypted": lambda d: BackupManager(
                self.source, d, encrypt_to=(RECIPIENT,), locate=lambda name: "/fake/age", run=self.fake, staging_root=self.staging
            ),
            "encrypted-default-staging": lambda d: BackupManager(
                self.source, d, encrypt_to=(RECIPIENT,), locate=lambda name: "/fake/age", run=self.fake
            ),
        }
        for dest_name, make_destination in self.destinations().items():
            destination = make_destination()
            for option_name, make_manager in options.items():
                with self.subTest(destination=dest_name, option=option_name):
                    self.fake = _FailingRun()
                    manager = make_manager(destination)
                    with mock.patch("agent_platform.backup.is_on_local_filesystem", return_value=True), self.assert_untouched():
                        result = manager.create(dry_run=True)
                    self.assertFalse(result.changed)
                    self.assertFalse(result.verified)
                    self.assertFalse(result.checkpoint_dir.exists())
                    self.assertEqual(result.file_count, 5)
                    self.assertEqual(result.link_count, 4)
                    # age is never invoked by a dry run.
                    self.assertEqual(self.fake.calls, [])

    def test_cli_dry_run_changes_nothing(self) -> None:
        fake = _FailingRun()

        def manager(*args: Any, **kwargs: Any) -> BackupManager:
            # The CLI builds BackupManager with the real locate and run; the
            # fakes keep the encrypted case from looking up or running age.
            return BackupManager(*args, locate=lambda name: "/fake/age", run=fake, staging_root=self.staging, **kwargs)

        for dest_name, make_destination in self.destinations().items():
            destination = make_destination()
            for extra in (
                [*options, *verbose]
                for options in (["--allow-unencrypted"], [], ["--encrypt-to", RECIPIENT])
                for verbose in ([], ["--verbose"])
            ):
                with self.subTest(destination=dest_name, extra=extra):
                    stdout, stderr = io.StringIO(), io.StringIO()
                    argv = [
                        "backup",
                        "--dry-run",
                        "--json",
                        "--source",
                        str(self.source),
                        "--backup-dir",
                        str(destination),
                        *extra,
                    ]
                    with (
                        mock.patch("agent_platform.backup.is_on_local_filesystem", return_value=True),
                        mock.patch("agent_platform.cli.BackupManager", side_effect=manager),
                        contextlib.redirect_stdout(stdout),
                        contextlib.redirect_stderr(stderr),
                        self.assert_untouched(),
                    ):
                        status = cli.main(argv)
                    self.assertEqual(status, 0)
                    self.assertEqual("backup: finished" in stderr.getvalue(), "--verbose" in extra)
                    envelope = json.loads(stdout.getvalue())
                    self.assertTrue(envelope["ok"])
                    self.assertFalse(envelope["changed"])
                    checks = {check["name"]: check["status"] for check in envelope["checks"]}
                    self.assertEqual(checks["disposable-restore"], "not-run")
                    if extra[:1] == ["--encrypt-to"]:
                        self.assertEqual(checks["age-encryption"], "not-run")
        self.assertEqual(fake.calls, [])

    def test_refused_dry_run_changes_nothing(self) -> None:
        """A dry run that fails preflight also leaves everything as it was."""
        cases: dict[str, Callable[[], BackupManager]] = {
            "overlapping-destination": lambda: BackupManager(self.source, self.source / "backups", allow_unencrypted=True),
            "not-confirmed-local": lambda: BackupManager(self.source, self.root / "backups", run=_FailingRun()),
            "synchronized": lambda: BackupManager(self.source, self.root / "Dropbox" / "backups"),
            "bad-recipient": lambda: BackupManager(self.source, self.root / "backups", encrypt_to=("age1; rm -rf /",)),
            "missing-age": lambda: BackupManager(
                self.source, self.root / "backups", encrypt_to=(RECIPIENT,), locate=lambda name: None
            ),
            "staging-in-destination": lambda: BackupManager(
                self.source,
                self.root / "backups",
                encrypt_to=(RECIPIENT,),
                locate=lambda name: "/fake/age",
                run=_FailingRun(),
                staging_root=self.root / "backups",
            ),
        }
        (self.root / "backups").mkdir()
        (self.root / "Dropbox" / "backups").mkdir(parents=True)
        for name, make_manager in cases.items():
            with self.subTest(case=name):
                manager = make_manager()
                with self.assert_untouched(), self.assertRaises(ValueError):
                    manager.create(dry_run=True)

    def test_snapshot_detects_mutations(self) -> None:
        """The snapshot is sensitive enough for the checks above to mean something."""
        target = self.source / "cron" / "jobs.json"
        mutations: dict[str, Callable[[], None]] = {
            "write": lambda: target.write_text('{"jobs": [1]}\n', encoding="utf-8"),
            "chmod": lambda: os.chmod(target, 0o640),
            "touch": lambda: os.utime(target, ns=(1, 1)),
            "create": lambda: (self.root / "backups-new").mkdir(),
            "delete": lambda: (self.source / "tmp" / "scratch").unlink(),
            "relink": lambda: (os.unlink(self.source / "dangling"), os.symlink("other", self.source / "dangling")),
            "tmpfile": lambda: os.close(tempfile.mkstemp()[0]),
        }
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                before = tree_snapshot(self.root)
                mutate()
                self.assertNotEqual(tree_snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
