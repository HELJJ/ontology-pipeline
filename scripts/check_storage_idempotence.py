"""Repeat only an already verified import and compare every byte and mtime."""

from src.storage.fs_utils import BACKUP, LEGACY, LOCK, ROOT, check, sha
from src.storage.migration import execute


def snapshot():
    return {
        p: (sha(p), p.stat().st_mtime_ns, p.stat().st_ino)
        for root in (ROOT, BACKUP, LEGACY)
        for p in root.rglob("*")
        if p.is_file()
    }


if __name__ == "__main__":
    with LOCK:
        execute("verify")
        before = snapshot()
        execute("apply")
        check(snapshot() == before, "content, timestamp or inode drift")
        print("Identical files including backups and legacy:", len(before))
