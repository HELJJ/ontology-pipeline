"""Prove a cold report cannot pin a SQLite reader or publish across a patch."""

import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from unittest.mock import patch

from scripts.check_phase2_write import clone


def run():
    from scripts.check_mirror import DATA, configure

    assert DATA.name.startswith("p2-write-")
    configure(DATA / "wb")
    from fastapi.testclient import TestClient
    from main import app

    from src.ontology import release
    from src.storage import generation
    from src.storage.store import JsonlBackend

    path = DATA / "wb/demo.sqlite"
    store = JsonlBackend()
    key = store.resolve_doc_id(legacy_index=14)
    meta = store.get_run(key, store.get_current(key)["run_id"])
    doc = "/api/v1/documents/" + meta["source_sha256"]
    command = {
        "actor": "concurrent",
        "reason": "cold verification",
        "base_version": 6,
        "result_sha256": meta["result_sha256"],
        "edits": [
            {"field": "excluded", "block_id": "/pages/2/blocks/3", "value": True}
        ],
    }
    payload = next((DATA / "wb/trials/m7-expansion/pdf").glob("*.pdf")).read_bytes()
    captured, resume = Event(), Event()
    scan = generation._read_snapshot
    capture = release._capture
    timings = []

    def measured(db, *args):
        started = time.monotonic()
        result = capture(db, *args)
        assert not db.in_transaction
        timings.append(time.monotonic() - started)
        return result

    def pause(*args, **kwargs):
        data = scan(*args, **kwargs)
        captured.set()
        assert resume.wait(25)
        return data

    with TestClient(app) as client, ThreadPoolExecutor(10) as pool:
        build = client.get("/api/v1/ontology/builds").json()["builds"][0]["build_id"]
        report = "/api/v1/ontology/builds/" + build + "/report"
        # A deliberately held EXCLUSIVE means genuinely unavailable data.
        # The launcher must fail promptly, never see an invented healthy queue.
        with closing(sqlite3.connect(path)) as blocker:
            blocker.execute("BEGIN EXCLUSIVE")
            started = time.monotonic()
            requests = [
                pool.submit(client.get, "/api/v1/" + route + "?limit=1")
                for route in ("documents", "assets")
            ]
            for task in requests:
                response = task.result(timeout=4)
                assert response.status_code == 503 and response.headers["retry-after"] == "1"
            blocker.rollback()
            print("forced EXCLUSIVE refused in seconds", round(time.monotonic()-started, 4))
        assert client.get("/api/v1/documents?limit=1").status_code == 200
        generation._cache = None
        with (
            patch.object(generation, "_read_snapshot", pause),
            patch.object(release, "_capture", measured),
        ):
            reading = pool.submit(client.get, report)
            try:
                assert captured.wait(60)
                # EXCLUSIVE cannot be obtained if the report still owns SHARED.
                with closing(sqlite3.connect(path, timeout=0)) as db:
                    db.execute("BEGIN EXCLUSIVE")
                    start = db.execute("SELECT count(*) FROM batches").fetchone()[0]
                    db.rollback()
                print("EXCLUSIVE available while cold scan is paused")
                started = time.monotonic()
                uploads = [
                    pool.submit(
                        client.post,
                        "/api/v1/batches",
                        files={"files": ("same.pdf", payload)},
                    )
                    for _ in range(3)
                ]
                reads = [
                    pool.submit(client.get, "/api/v1/" + route + "?limit=1")
                    for route in ("documents", "assets") * 3
                ]
                receipts = set()
                for task in uploads:
                    result = task.result(timeout=5)
                    assert result.status_code == 201
                    assert result.json()["items"][0]["disposition"] == "duplicate"
                    receipts.add(result.json()["id"])
                for task in reads:
                    result = task.result(timeout=5)
                    assert result.status_code == 200
                    assert (
                        result.json()["total"] == 8 and len(result.json()["items"]) == 1
                    )
                elapsed = time.monotonic() - started
                assert elapsed < 5 and len(receipts) == 3
                print("3 uploads + 6 competing reads seconds", round(elapsed, 4))
                with closing(sqlite3.connect(path)) as db:
                    assert (
                        db.execute("SELECT count(*) FROM batches").fetchone()[0]
                        == start + 3
                    )
                    for receipt in receipts:
                        assert db.execute(
                            "SELECT disposition FROM batch_items WHERE batch_id=?",
                            (receipt,),
                        ).fetchall() == [("duplicate",)]
                assert client.post(doc + "/patches", json=command).status_code == 200
                assert client.post(doc + "/patches", json=command).status_code == 409
                assert not reading.done()
            finally:
                resume.set()
            assert reading.result(timeout=30).status_code == 409
            assert generation._cache is None
            print("cold report denied, stale cache not installed")
            assert timings and max(timings) < 1
            print("O1 capture milliseconds", [round(t * 1000, 3) for t in timings])
        assert client.get(report).status_code == 409
        assert client.get("/api/v1/retrieval?q=drill").status_code == 409
        assert [e["seq"] for e in store.iter_reviews(key)].count(27) == 1
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("SELECT count(*),max(seq) FROM events").fetchone() == (
                27,
                27,
            )
        print("one seq27, stale report and search blocked")


if __name__ == "__main__":
    run() if sys.argv[1:] == ["--child"] else clone("scripts.check_phase2_cold")
