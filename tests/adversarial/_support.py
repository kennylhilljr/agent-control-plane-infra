"""Shared helpers for the adversarial tests.

Credential-shaped fixtures are built at runtime so the repository stays clean
for gitleaks.
"""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path


def openai_key(fill: str = "Q") -> str:
    return "sk-" + fill * 40


def github_token(fill: str = "R") -> str:
    return "ghp" + "_" + fill * 36


def bearer(fill: str = "T") -> str:
    return "Bearer " + fill * 30


def pem_block() -> str:
    dashes = "-" * 5
    return f"{dashes}BEGIN PRIVATE KEY{dashes}\nAAAA\n{dashes}END PRIVATE KEY{dashes}\n"


Entry = tuple[str, int, int, int, str]


def tree_snapshot(root: Path) -> dict[str, Entry]:
    """Every entry under root (root included), without following symlinks.

    Each entry records the file type, permission bits, size, modification time
    and content: a SHA-256 for regular files, the target for symlinks and the
    sorted child names for folders. Any write, create, delete, chmod or touch
    under root changes the snapshot.
    """
    entries: dict[str, Entry] = {}

    def visit(path: Path) -> None:
        info = os.lstat(path)
        relative = path.relative_to(root).as_posix()
        if stat.S_ISLNK(info.st_mode):
            content = "link:" + os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            content = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
        elif stat.S_ISDIR(info.st_mode):
            children = sorted(os.listdir(path))
            content = "dir:" + "\0".join(children)
        else:
            content = "other"
        entries[relative] = (
            content,
            stat.S_IFMT(info.st_mode),
            stat.S_IMODE(info.st_mode),
            info.st_size if not stat.S_ISDIR(info.st_mode) else 0,
            str(info.st_mtime_ns),
        )
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(os.listdir(path)):
                visit(path / child)

    visit(root)
    return entries
