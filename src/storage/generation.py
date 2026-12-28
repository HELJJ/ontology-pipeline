"""Cache immutable bytes only while every Linux inode and change time is unchanged."""

from contextlib import contextmanager
from threading import Lock

from .freshness import verify
from .fs_utils import LOCK, check
from .publication import _read_snapshot

_cache = None


def stamp(root):
    check(not (root / "ledger.pending").exists(), "projection incomplete")
    paths = [root / "publication.json"]
    paths.extend(
        root / name
        for name in ("ledger.json", "projected_ledger.json", "projected_active.json")
        if (root / name).exists()
    )
    backups = root.parent / "backups/storage-phase01"
    paths.extend(sorted(backups.glob("*/reviews.jsonl")))
    for name in ("indexes", "docs"):
        base = root / name
        paths.append(base)
        paths.extend(sorted(base.rglob("*")))

    def entry(path):
        st = path.lstat()
        return (
            path,
            st.st_dev,
            st.st_ino,
            st.st_mode,
            st.st_size,
            st.st_mtime_ns,
            st.st_ctime_ns,
        )

    return tuple(map(entry, paths))


_loader = Lock()


@contextmanager
def pinned_generation(root):
    """Serialize cold scans only with other consumers, never with writers."""
    global _cache
    with _loader:
        with LOCK:
            current = stamp(root)
            verify(root)
            if _cache is not None and current == _cache[0]:
                yield _cache[1].copy()
                return
        data = _read_snapshot(root, isolate=True)
        with LOCK:
            check(current == stamp(root), "concurrent change")
            verify(root, logs=True)
            _cache = current, data
            yield data.copy()


def generation(root):
    with pinned_generation(root) as data:
        return data
