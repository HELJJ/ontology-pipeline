"""Offline readers only accept a complete, source-bound generation."""

import json
import os
import tempfile
from pathlib import Path

from .fs_utils import LEGACY, LOCK, atomic, check, digest, encode, inventory, read


def source_digest(root):
    docs = root / "docs"
    check(docs.is_dir() and any(docs.iterdir()), "empty collection")
    return digest(encode(inventory(docs)))


def invalidate(root):
    # Withdraw the entire public directory, including for readers of raw paths.
    check(not root.resolve().is_relative_to(LEGACY.parent), "protected source or trial")
    live = root / "indexes"
    if live.exists():
        check(live.is_dir() and not live.is_symlink(), "invalid indexes path")
        retired = Path(tempfile.mkdtemp(dir=root, prefix=".withdrawn-"))
        live.rename(retired / "indexes")
    atomic(root / "publication.json", encode({"status": "blocked"}))


def publish(root):
    from .indexer import indexes

    with LOCK:
        invalidate(root)
        check(not (root/"ledger.pending").exists(),"workbench reconciliation pending")
        before = source_digest(root)
        candidate = indexes(root)
        with tempfile.TemporaryDirectory(dir=root, prefix=".staging-") as tmp:
            stage = Path(tmp) / "indexes"
            for name, payload in candidate.items():
                atomic(stage / name, payload)
            hashes = {key: digest(value) for key, value in candidate.items()}
            check(len(hashes) == 4 and inventory(stage) == hashes, "incomplete indexes")
            check(before == source_digest(root), "source changed during rebuild")
            # The public directory only appears after all checks have succeeded.
            atomic(
                root / "publication.json",
                encode(
                    dict(status="ready", source=before, files=hashes, review_schema=2)
                ),
            )
            try:
                stage.rename(root / "indexes")
                fd = os.open(root, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                invalidate(root)
                raise


def _verify_review_rows(root, data):
    """Reject even an old table set resealed against a newer review log."""
    from .indexer import indexes

    reviewed = {
        p.parent.name
        for p in (root / "docs").glob("*/reviews.jsonl")
        if p.stat().st_size
    }
    expected = {name: bytearray() for name in data}
    for key in sorted(reviewed):
        for name, payload in indexes(root, only=key).items():
            expected[name].extend(payload)
    for name, payload in data.items():
        actual = b"".join(
            row
            for row in payload.splitlines(keepends=True)
            if json.loads(row)["doc_id"] in reviewed
        )
        check(actual == expected[name], "review projection drift", name)


def snapshot(root):
    with LOCK:
        check(not (root/"ledger.pending").exists(),"workbench reconciliation pending")
        path = root / "publication.json"
        check(path.is_file(), "unpublished indexes")
        state = read(path)
        check(
            state.get("review_schema") == 2
            and state.get("status") == "ready"
            and (root / "indexes").is_dir(),
            "indexes unavailable",
        )
        check(state["source"] == source_digest(root), "source drift")
        current = root / "indexes"
        check(
            set(state["files"]) == {p.name for p in current.iterdir()}
            and len(state["files"]) == 4,
            "partial generation",
        )
        data = {name: (current / name).read_bytes() for name in state["files"]}
        check({k: digest(v) for k, v in data.items()} == state["files"], "index drift")
        _verify_review_rows(root, data)
        return data


def consume(root, name):
    return [json.loads(row) for row in snapshot(root)[name].splitlines()]
