"""A backup dry run leaves the source, the destination and TMPDIR untouched.

Each case hashes a whole temporary root (source tree, destination, staging
folder and TMPDIR) before and after `backup --dry-run` and asserts that no
entry was created, deleted, written, chmodded or touched.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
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
from agent_platform.inventory import CommandResult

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
            for extra in (["--allow-unencrypted"], [], ["--encrypt-to", RECIPIENT]):
                with self.subTest(destination=dest_name, extra=extra):
                    stdout = io.StringIO()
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
                        self.assert_untouched(),
                    ):
                        status = cli.main(argv)
                    self.assertEqual(status, 0)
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
