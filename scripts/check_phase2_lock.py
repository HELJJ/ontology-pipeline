"""A worker waiting for publication must not retain a SQLite read transaction."""

import json
import os
import shutil
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from src.ontology.release import Request, read_release
from src.storage.fs_utils import DATA, LOCK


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
    with (
        TemporaryDirectory(dir=DATA) as temp,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        copy = Path(temp) / "ledger.sqlite"
        shutil.copyfile(root / "demo.sqlite", copy)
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


if __name__ == "__main__":
    main()
