"""Cache immutable bytes only while every Linux inode and change time is unchanged."""

from .fs_utils import LOCK, check
from .publication import snapshot

_cache = None


def stamp(root):
    check(not (root / "ledger.pending").exists(), "projection incomplete")
    paths = [root / "publication.json"]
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


def generation(root, *, ledger=None):
    global _cache
    with LOCK:
        from .freshness import verify

        verify(root, ledger=ledger)
        current = stamp(root)
        if _cache is None or current != _cache[0]:
            data = snapshot(root, isolate=True, ledger=ledger)
            check(current == stamp(root), "concurrent change")
            _cache = current, data
        return _cache[1].copy()
