"""Phase 3 binding and immutable review journal. SQLite holds a replayable event index."""

import json
import os
from contextlib import contextmanager

from filelock import FileLock

from .fs_utils import DATA, ROOT, atomic, check, digest, encode, read


def ledger_path(base):
    marker = base / "phase3.json"
    if not marker.exists():
        check(
            not (base / "ontology-data/operations").exists(), "missing cutover marker"
        )
        return base / "wb/demo.sqlite"
    status = read(marker)
    check(status in ("v2", "legacy"), "unknown cutover state")
    return (
        base / "ontology-data/operations/workbench.sqlite"
        if status == "v2"
        else base / "wb/rollback.sqlite"
    )


def lease(base):
    return FileLock(str(base / ".phase3.lock"), timeout=0, thread_local=False)


@contextmanager
def service(path, home):
    if not os.getenv("ONTOLOGY_DATA_ROOT"):
        yield
        return
    with lease(DATA):
        check(not (DATA / "stopped.json").exists(), "maintenance fence")
        check(
            not (ROOT / "operations").exists() or (DATA / "phase3.json").is_file(),
            "missing binding",
        )
        if (DATA / "phase3.json").exists():
            check(
                path == ledger_path(DATA)
                and path.resolve() == path
                and path.is_file()
                and home.resolve() == DATA / "wb/storage"
                and os.getenv("STORAGE_READ_MODE") == read(DATA / "phase3.json"),
                "mismatched service binding",
            )
        yield


def events(db):
    return [
        list(r) for r in db.execute("SELECT seq,batch,event FROM events ORDER BY seq")
    ]


def journal(base):
    return base / "ontology-data/operations/journal"


def history(base):
    path = journal(base)
    check(path.resolve() == path and path.is_dir(), "redirected journal")
    seed = read(path / "seed.json")
    rows = seed["events"]
    check(
        all(r[0] == i for i, r in enumerate(rows, 1))
        and len(rows) == seed["count"]
        and digest(encode(rows)) == seed["digest"],
        "seed drift",
    )
    prev = seed["digest"]
    for p in sorted(path.glob("*.entry")):
        check(p.resolve() == p and p.stat().st_nlink == 1, "redirected entry")
        item = read(p)
        seq = len(rows) + 1
        check(
            p.name == f"{seq:020}.entry"
            and item["prev"] == prev
            and item["event"][0] == seq
            and item["digest"] == digest(encode(item["body"]))
            and item["body"]["event"] == item["event"]
            and item["body"]["prev"] == prev,
            "journal conflict",
        )
        rows.append(item["event"])
        prev = item["digest"]
    return rows, prev


def verify_log(db, base=DATA):
    from .o1_journal import verify

    verify(db, base)
    if (base / "phase3.json").exists():
        check(history(base)[0] == events(db), "review journal mismatch")


def append(db, before):
    if not (DATA / "phase3.json").exists():
        return
    old, prev = history(DATA)
    rows = events(db)
    check(
        (before[0] or 0) == len(old)
        and rows[: len(old)] == old
        and len(rows) <= len(old) + 1,
        "nonappend review",
    )
    if rows == old:
        return
    seq, batch, payload = rows[-1]
    check(seq == len(rows), "event gap")
    job_id = json.loads(payload).get("job_id")
    job = (
        list(
            db.execute("SELECT id,batch,job FROM jobs WHERE id=?", (job_id,)).fetchone()
        )
        if job_id
        else None
    )
    head = db.execute("SELECT state FROM heads WHERE batch=?", (batch,)).fetchone()[0]
    body = {"event": rows[-1], "prev": prev, "head": head, "job": job}
    p = journal(DATA) / f"{seq:020}.entry"
    check(not p.exists(), "duplicate event")
    atomic(
        p,
        encode(
            {
                "event": rows[-1],
                "prev": prev,
                "body": body,
                "digest": digest(encode(body)),
            }
        ),
    )


def recover(db):
    """Only a single journal-first commit may be outstanding under BEGIN IMMEDIATE."""
    from .o1_journal import restore

    restore(db)
    rows, _ = history(DATA)
    actual = events(db)
    if rows == actual:
        return
    check(
        (ROOT / "ledger.pending").is_file() and actual == rows[:-1],
        "not a recoverable tail",
    )
    seq, batch, payload = rows[-1]
    body = read(journal(DATA) / f"{seq:020}.entry")["body"]
    if body["job"]:
        db.execute("INSERT INTO jobs VALUES(?,?,?,NULL)", body["job"])
    db.execute("INSERT INTO events VALUES(?,?,?)", (seq, batch, payload))
    db.execute("INSERT OR REPLACE INTO heads VALUES(?,?)", (batch, body["head"]))
    verify_log(db)
