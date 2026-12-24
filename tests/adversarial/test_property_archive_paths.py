"""Generated archive member names and types against verify_archive.

The table-driven cases are in test_archive_members.py. A failing case says how
to repeat it (see _properties.py).
"""

from __future__ import annotations

import hashlib
import io
import random
import string
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _properties import check_property
from _support import tree_snapshot

from agent_platform.backup import BackupManager

CASES = 60
# Lower case only: names that differ in case collide on macOS.
NAME_CHARACTERS = string.ascii_lowercase + string.digits + " -_.$;&|<>()[]{}'\"`*?!#%~=+,@^:\\"
SAFE_PREFIXES = ("", "-", "--", " ", ".", "..", "$(", "`", "~", "*")


def part(rng: random.Random) -> str:
    """One safe path component: never empty, "." or ".."."""
    name = rng.choice(SAFE_PREFIXES) + "".join(rng.choices(NAME_CHARACTERS, k=rng.randint(1, 12)))
    return name if name not in (".", "..") else name + "x"


def parts(rng: random.Random, minimum: int = 0) -> list[str]:
    return [part(rng) for _ in range(rng.randint(minimum, 4))]


def absolute_name(rng: random.Random, tmp: Path) -> str:
    # Half the names point inside tmp, where the snapshot would see a write.
    base = str(tmp) if rng.random() < 0.5 else ""
    return base + "/" + "/".join(parts(rng, 1))


def dotdot_name(rng: random.Random) -> str:
    components = parts(rng)
    for _ in range(rng.randint(1, 3)):
        components.insert(rng.randint(0, len(components)), "..")
    return rng.choice(("", "./", "openclaw/")) + "/".join(components)


def add_file(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    archive.addfile(info, io.BytesIO(data))


class ArchivePathPropertyTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.work = self.tmp / "checkpoint" / "inner"
        self.work.mkdir(parents=True)
        self.restore_root = self.tmp / "restore-root"
        self.restore_root.mkdir()
        self.archive = self.work / "case.tar.gz"

    def assert_rejected(self, rng: random.Random, bad: tarfile.TarInfo, message: str) -> None:
        """Put bad among safe members and expect nothing to change."""
        position = rng.randint(0, 2)
        with tarfile.open(self.archive, "w:gz") as archive:
            for index in range(3):
                if index == position:
                    archive.addfile(bad, io.BytesIO(b"x" * bad.size) if bad.isreg() else None)
                else:
                    add_file(archive, f"openclaw/ok{index}", b"ok")
        restore_root = rng.choice((None, self.restore_root))
        before = tree_snapshot(self.tmp)
        with self.assertRaises(ValueError, msg=repr(bad.name)) as caught:
            BackupManager.verify_archive(self.archive, {}, restore_root=restore_root)
        self.assertTrue(str(caught.exception).startswith(message), f"{bad.name!r}: {caught.exception}")
        self.assertEqual(tree_snapshot(self.tmp), before, repr(bad.name))
        self.archive.unlink()

    def assert_unsafe_path(self, rng: random.Random, name: str) -> None:
        info = tarfile.TarInfo(name)
        info.size = 1
        self.assert_rejected(rng, info, "Unsafe archive path: ")

    def test_absolute_names_are_rejected(self) -> None:
        check_property(
            self, "absolute-names", CASES, lambda rng: self.assert_unsafe_path(rng, absolute_name(rng, self.tmp))
        )

    def test_dotdot_names_are_rejected(self) -> None:
        check_property(self, "dotdot-names", CASES, lambda rng: self.assert_unsafe_path(rng, dotdot_name(rng)))

    def test_link_and_device_members_are_rejected(self) -> None:
        def check(rng: random.Random) -> None:
            info = tarfile.TarInfo("/".join(["openclaw", *parts(rng, 1)]))
            info.type = rng.choice((tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE))
            if info.issym() or info.islnk():
                info.linkname = rng.choice((str(self.tmp / "escape"), "../../escape", "openclaw/ok0", "/".join(parts(rng, 1))))
            self.assert_rejected(rng, info, "Unsafe archive member: ")

        check_property(self, "link-and-device-members", CASES, check)

    def test_safe_names_verify(self) -> None:
        def check(rng: random.Random) -> None:
            expected: dict[str, str] = {}
            with tarfile.open(self.archive, "w:gz") as archive:
                for index in range(rng.randint(1, 6)):
                    # The numbered folder keeps names unique, and keeps one
                    # member's file from being another member's folder.
                    relative = "/".join([f"{index}{part(rng)}", *parts(rng)])
                    data = rng.randbytes(rng.randint(0, 64))
                    add_file(archive, f"openclaw/{relative}", data)
                    expected[relative] = hashlib.sha256(data).hexdigest()
            restore_root = rng.choice((None, self.restore_root))
            before = sorted(path.relative_to(self.tmp) for path in self.tmp.rglob("*"))
            BackupManager.verify_archive(self.archive, expected, restore_root=restore_root)
            self.assertEqual(sorted(path.relative_to(self.tmp) for path in self.tmp.rglob("*")), before)
            self.archive.unlink()

        check_property(self, "safe-names", CASES, check)


if __name__ == "__main__":
    unittest.main()
