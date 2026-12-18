"""verify_archive rejects path traversal and link or device members.

Each malicious archive is checked before anything is extracted: the test
asserts the ValueError and that nothing was written beside the archive, under
the restore root or at the traversal target.
"""

from __future__ import annotations

import hashlib
import io
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _support import tree_snapshot

from agent_platform.backup import BackupManager

PAYLOAD = b"pwned\n"


def regular(name: str) -> tuple[tarfile.TarInfo, bytes | None]:
    info = tarfile.TarInfo(name)
    info.size = len(PAYLOAD)
    return info, PAYLOAD


def special(name: str, kind: bytes, linkname: str = "") -> tuple[tarfile.TarInfo, bytes | None]:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = linkname
    return info, None


def folder(name: str) -> tuple[tarfile.TarInfo, bytes | None]:
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    return info, None


Member = Callable[[Path], tuple[tarfile.TarInfo, bytes | None]]

# Each case is a list of members; the escape target is <tmp>/escape.
UNSAFE_PATHS: dict[str, list[Member]] = {
    "absolute": [lambda tmp: regular(str(tmp / "escape"))],
    "absolute-nested": [lambda tmp: regular(str(tmp / "restore-root" / ".." / "escape"))],
    "dotdot-leading": [lambda tmp: regular("../escape")],
    "dotdot-deep": [lambda tmp: regular("../../../../../../../../escape")],
    "dotdot-inside": [lambda tmp: regular("openclaw/cron/../../../escape")],
    "dotdot-after-dot": [lambda tmp: regular("./openclaw/./../../escape")],
    "dotdot-folder": [lambda tmp: folder("openclaw/.."), lambda tmp: regular("openclaw/ok")],
    "dotdot-trailing-slash": [lambda tmp: folder("../escape/")],
    "dotdot-after-good-member": [
        lambda tmp: regular("openclaw/ok"),
        lambda tmp: regular("openclaw/../escape"),
    ],
}

UNSAFE_MEMBERS: dict[str, list[Member]] = {
    "symlink-outside": [lambda tmp: special("openclaw/link", tarfile.SYMTYPE, "../../escape")],
    "symlink-absolute": [lambda tmp: special("openclaw/link", tarfile.SYMTYPE, str(tmp))],
    "symlink-inside": [lambda tmp: special("openclaw/link", tarfile.SYMTYPE, "cron")],
    "symlink-then-write-through": [
        lambda tmp: special("openclaw/link", tarfile.SYMTYPE, str(tmp)),
        lambda tmp: regular("openclaw/link/escape"),
    ],
    "hardlink-outside": [lambda tmp: special("openclaw/hard", tarfile.LNKTYPE, "../../escape")],
    "hardlink-absolute": [lambda tmp: special("openclaw/hard", tarfile.LNKTYPE, str(tmp / "escape"))],
    "hardlink-inside": [
        lambda tmp: regular("openclaw/a"),
        lambda tmp: special("openclaw/b", tarfile.LNKTYPE, "openclaw/a"),
    ],
    "character-device": [lambda tmp: special("openclaw/null", tarfile.CHRTYPE)],
    "block-device": [lambda tmp: special("openclaw/disk", tarfile.BLKTYPE)],
    "fifo": [lambda tmp: special("openclaw/pipe", tarfile.FIFOTYPE)],
}


class ArchiveMemberTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.work = self.tmp / "checkpoint" / "inner"
        self.work.mkdir(parents=True)
        self.restore_root = self.tmp / "restore-root"
        self.restore_root.mkdir()

    def build(self, name: str, members: list[Member]) -> Path:
        path = self.work / f"{name}.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for make in members:
                info, data = make(self.tmp)
                archive.addfile(info, io.BytesIO(data) if data is not None else None)
        return path

    def assert_rejected(self, cases: dict[str, list[Member]], message: str) -> None:
        for name, members in cases.items():
            for restore_root in (None, self.restore_root):
                with self.subTest(case=name, restore_root=restore_root):
                    archive = self.build(name, members)
                    before = tree_snapshot(self.tmp)
                    with self.assertRaisesRegex(ValueError, message):
                        BackupManager.verify_archive(archive, {"ok": "0" * 64},
                                                     restore_root=restore_root)
                    self.assertEqual(tree_snapshot(self.tmp), before)
                    self.assertFalse((self.tmp / "escape").exists())
                    archive.unlink()

    def test_unsafe_paths_are_rejected_before_extraction(self) -> None:
        self.assert_rejected(UNSAFE_PATHS, "^Unsafe archive path: ")

    def test_link_and_device_members_are_rejected_before_extraction(self) -> None:
        self.assert_rejected(UNSAFE_MEMBERS, "^Unsafe archive member: ")

    def test_safe_archive_still_verifies(self) -> None:
        """Control case: the table above fails for the member, not the harness."""
        archive = self.build("safe", [lambda tmp: folder("openclaw"),
                                      lambda tmp: regular("openclaw/ok")])
        expected = {"ok": hashlib.sha256(PAYLOAD).hexdigest()}
        BackupManager.verify_archive(archive, expected, restore_root=self.restore_root)
        # The disposable restore folder is gone again.
        self.assertEqual(list(self.restore_root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
