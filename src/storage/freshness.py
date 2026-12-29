"""Check the authoritative workbench even on a warm manifest cache hit."""

import json
import sqlite3
from contextlib import closing, contextmanager

from .fs_utils import check, digest, encode, lines, read


def binding(db):
    events = list(
        map(tuple, db.execute("SELECT seq,batch,event FROM events ORDER BY seq"))
    )
    heads = dict(db.execute("SELECT batch,state FROM heads"))
    active = dict(db.execute("SELECT document_id,result_sha256 FROM active_results"))
    ready = sorted(
        s + ":" + r
        for s, r in db.execute(
            "SELECT document_id,result_sha256 FROM preparations WHERE status='ready'"
        )
    )
    from .o1_journal import managed, rows

    decisions = rows(db)
    enrolled = managed(db)
    return dict(
        **({"o1_managed": digest(encode(enrolled))} if enrolled else {}),
        **({"o1": digest(encode(decisions))} if decisions else {}),
        events=digest(encode(events)),
        heads=digest(encode(heads)),
        active=active,
        ready=ready,
    )


def baseline(root):
    frozen = read(root / "ledger.json")
    return {
        "events": digest(
            encode([(e["seq"], e["batch"], e["event"]) for e in frozen["events"]])
        ),
        "heads": digest(encode({h["batch"]: h["state"] for h in frozen["heads"]})),
        "active": {
            r["document_id"]: r["result_sha256"] for r in frozen["active_results"]
        },
        "ready": sorted(
            c["document_id"] + ":" + c["result_sha256"]
            for c in frozen["candidates"]
            if c["task_id"]
        ),
    }


def check_authority(db):
    """Reconciliation cannot bless a missing preparation or a detached review head."""
    invalid = db.execute("""
        SELECT 1 FROM active_results a
        LEFT JOIN candidates c USING(document_id,result_sha256)
        LEFT JOIN preparations p USING(document_id,result_sha256)
        WHERE c.document_id IS NULL
           OR (c.task_id IS NOT NULL AND coalesce(p.status,'') != 'ready')
        LIMIT 1
    """).fetchone()
    check(not invalid, "active candidate not ready")
    expected = {}
    for batch, raw in db.execute("SELECT batch,event FROM events ORDER BY seq"):
        event = json.loads(raw)
        status = expected.get(batch, (0, "pending"))[1]
        if event["action"] == "patch":
            status = "in_review"
        elif event["action"] == "review":
            status = event["command"]["review"]
        expected[batch] = (event["version"], status)
    for batch, raw in db.execute("SELECT batch,state FROM heads"):
        state = json.loads(raw)["summary"]
        check(
            expected.pop(batch, (0, "pending")) == (state["version"], state["review"]),
            "review head mismatch",
        )
    check(not expected, "missing review head")


@contextmanager
def _authority(dbpath, ledger):
    # A pending DELETE-journal commit waits for the first reader and blocks
    # new readers. Both warm and cold O1 checks must use that first snapshot.
    if ledger is not None:
        main = next(
            row[2] for row in ledger.execute("PRAGMA database_list") if row[1] == "main"
        )
        check(
            ledger.in_transaction and main == str(dbpath), "foreign or inactive ledger"
        )
        yield ledger
        return
    with closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        yield db


def verify(root, *, logs=False, ledger=None):
    if root.name != "ontology-data":
        check(ledger is None, "invalid ledger root")
        return
    from .cutover import ledger_path, verify_log

    dbpath = ledger_path(root.parent)
    marker = root / "projected_ledger.json"
    if not marker.exists() and not (root / "ledger.json").exists():
        check(ledger is None and not dbpath.exists(), "unbound workbench ledger")
        return  # standalone CLI corpus
    check(
        dbpath.is_file() and dbpath.resolve() == dbpath, "missing authoritative ledger"
    )
    expected = read(marker) if marker.exists() else baseline(root)
    with _authority(dbpath, ledger) as db:
        verify_log(db, root.parent)
        actual = binding(db)
        check(actual == expected, "unprojected ledger change")
        check_authority(db)
    if logs:
        history = sorted(
            (e["seq"], e["batch"], e["event"])
            for p in (root / "docs").glob("*/reviews.jsonl")
            for e in lines(p)
        )
        check(
            digest(encode(history)) == actual["events"], "projection history mismatch"
        )
        for p in (root / "docs").glob("*/reviews.jsonl"):
            backup = root.parent / "backups/storage-phase01" / p.parent.name / p.name
            check(
                (backup.read_bytes() if backup.exists() else b"") == p.read_bytes(),
                "review backup mismatch",
            )
