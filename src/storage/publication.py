"""Offline readers only accept a complete, source-bound generation."""

import json
import os
import tempfile
from pathlib import Path

from .freshness import verify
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
        check(
            not (root / "ledger.pending").exists(), "workbench reconciliation pending"
        )
        verify(root, logs=True)
        before = source_digest(root)
        candidate = indexes(root)
        with tempfile.TemporaryDirectory(dir=root, prefix=".staging-") as tmp:
            stage = Path(tmp) / "indexes"
            for name, payload in candidate.items():
                atomic(stage / name, payload)
            hashes = {key: digest(value) for key, value in candidate.items()}
            check(len(hashes) == 4 and inventory(stage) == hashes, "incomplete indexes")
            check(before == source_digest(root), "source changed during rebuild")
            verify(root, logs=True)
            # The public directory only appears after all checks have succeeded.
            atomic(
                root / "publication.json",
                encode(
                    dict(status="ready", source=before, files=hashes, review_schema=2)
                ),
            )
            try:
                stage.rename(root / "indexes")
                if os.name == "nt":
                    return
                fd = os.open(root, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                invalidate(root)
                raise


def _verify_review_rows(root, data, isolated=frozenset()):
    """Reject even an old table set resealed against a newer review log."""
    from .indexer import indexes

    reviewed = {
        p.parent.name
        for p in (root / "docs").glob("*/reviews.jsonl")
        if p.stat().st_size
    }
    reviewed.difference_update(isolated)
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


def isolate_run_damage(root, inventory_now, expected):
    """Allow only damage attributable to immutable files in a registered run.

    Prove the rest of the tree still hashes to this generation. Never substitute
    recovered hashes into the store or return rows from damaged documents.
    """
    import logging

    docs = root / "docs"
    restored = inventory_now.copy()
    isolated = set()
    for doc in docs.iterdir():
        manifest = read(doc / "manifest.json")
        for rid, metadata_hash in manifest["runs"].items():
            prefix = doc.name + "/runs/" + rid + "/"
            path = prefix + "run.json"
            check(restored.get(path) == metadata_hash, "untrusted run metadata")
            for name, checksum in read(docs / path)["files"].items():
                if restored.get(prefix + name) != checksum:
                    isolated.add(doc.name)
                    restored[prefix + name] = checksum
    check(
        isolated and digest(encode(restored)) == expected, "unattributed source drift"
    )
    logging.getLogger(__name__).error(
        "withheld damaged run documents %s", sorted(isolated)
    )
    return isolated


def snapshot(root):
    with LOCK:
        return _read_snapshot(root, isolate=False)


def _read_snapshot(root, *, isolate):
    """Caller holds LOCK or revalidates the full tree before exposing bytes."""
    check(
        not (root / "ledger.pending").exists(), "workbench reconciliation pending"
    )
    verify(root, logs=True)
    path = root / "publication.json"
    check(path.is_file(), "unpublished indexes")
    state = read(path)
    check(
        state.get("review_schema") == 2
        and state.get("status") == "ready"
        and (root / "indexes").is_dir(),
        "indexes unavailable",
    )
    files = inventory(root / "docs")
    isolated = set()
    if digest(encode(files)) != state["source"]:
        check(isolate, "source drift")
        isolated = isolate_run_damage(root, files, state["source"])
    current = root / "indexes"
    check(
        set(state["files"]) == {p.name for p in current.iterdir()}
        and len(state["files"]) == 4,
        "partial generation",
    )
    data = {name: (current / name).read_bytes() for name in state["files"]}
    check({k: digest(v) for k, v in data.items()} == state["files"], "index drift")
    if isolated:
        data = {
            name: b"".join(
                line
                for line in raw.splitlines(keepends=True)
                if json.loads(line)["doc_id"] not in isolated
            )
            for name, raw in data.items()
        }
    _verify_review_rows(root, data, isolated)
    return data


def consume(root, name):
    return [json.loads(row) for row in snapshot(root)[name].splitlines()]
