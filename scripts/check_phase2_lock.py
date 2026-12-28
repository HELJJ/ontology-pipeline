"""A worker waiting for publication must not retain a SQLite read transaction."""

import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

from scripts.check_phase2_write import clone
from src.ontology.release import Request, read_release
from src.storage.freshness import verify
from src.storage.fs_utils import DATA, LOCK, ROOT


def main():
    os.environ["STORAGE_READ_MODE"] = "v2"
    root = DATA / "wb"
    with closing(
        sqlite3.connect(
            (root / "storage/ontology/builds.sqlite").as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        raw = db.execute("SELECT snapshot FROM builds ORDER BY id LIMIT 1").fetchone()[
            0
        ]
    request = Request.model_validate_json(
        json.dumps(json.loads(raw)["state"]["request"])
    )
    assert DATA.name.startswith("p2-write-")
    with ThreadPoolExecutor(max_workers=1) as pool:
        # clone() supplied a private canonical ledger. An unrelated SQLite
        # file cannot serve as the authority for this mirror.
        copy = root / "demo.sqlite"
        with closing(sqlite3.connect(copy)) as inactive, closing(
            sqlite3.connect(":memory:")
        ) as foreign:
            foreign.execute("BEGIN")
            for db in (inactive, foreign):
                try:
                    verify(ROOT, ledger=db)
                except ValueError as exc:
                    assert "foreign or inactive ledger" in str(exc)
                else:
                    raise AssertionError("accepted a detached read snapshot")
        print("inactive and foreign transactions rejected")
        started = Event()

        def reader():
            started.set()
            return read_release(copy, request)

        with LOCK:
            pending = pool.submit(reader)
            assert started.wait(5)
            time.sleep(1)
            assert not pending.done()
            with closing(sqlite3.connect(copy, timeout=1)) as db:
                db.execute("BEGIN EXCLUSIVE")
                db.rollback()
            print("exclusive SQLite transaction available while release waits")
        assert len(pending.result(timeout=60)) == 82
        print("82 approved materials after unlock")

    # Force dirty pages beyond the configured page cache. In DELETE mode
    # spilling would take EXCLUSIVE before commit, reversing the lock order.
    from scripts.check_mirror import configure

    configure(root)
    from ledger import Ledger
    from storage_bridge import bind_ledger

    ledger = Ledger(copy)
    bind_ledger(ledger)
    with ledger.transaction() as writer:
        writer.execute("PRAGMA cache_size=16")
        writer.execute("CREATE TABLE spill_probe (payload BLOB)")
        writer.execute("INSERT INTO spill_probe VALUES(zeroblob(4194304))")
        with closing(sqlite3.connect(copy, timeout=0)) as other:
            assert other.execute("SELECT count(*) FROM events").fetchone()[0] == 26
        writer.rollback()
    with closing(sqlite3.connect(copy)) as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='spill_probe'"
        ).fetchone()
    print("4 MiB uncommitted write retained concurrent read access and rolled back")


if __name__ == "__main__":
    main() if sys.argv[1:] == ["--child"] else clone("scripts.check_phase2_lock")
