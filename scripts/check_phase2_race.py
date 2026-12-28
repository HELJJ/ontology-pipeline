"""Force a DELETE-journal writer to wait between O1 material and manifest reads."""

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
    import storage_bridge
    from fastapi.testclient import TestClient
    from main import app

    from src.ontology import builds, release
    from src.storage import generation
    from src.storage.store import JsonlBackend

    path = DATA / "wb/demo.sqlite"
    pdf = next((DATA / "wb/trials/m7-expansion/pdf").glob("*.pdf")).read_bytes()
    store = JsonlBackend()
    key = store.resolve_doc_id(legacy_index=14)
    meta = store.get_run(key, store.get_current(key)["run_id"])
    doc = "/api/v1/documents/" + meta["source_sha256"]
    edits = {
        "actor": "concurrent",
        "reason": "isolated test",
        "base_version": 6,
        "result_sha256": meta["result_sha256"],
        "edits": [
            {"field": "excluded", "block_id": "/pages/2/blocks/3", "value": True}
        ],
    }

    def counts():
        with closing(sqlite3.connect(path)) as db:
            assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
            return tuple(
                db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                for table in ("batches", "batch_items", "assets", "events")
            )

    with (
        TestClient(app, raise_server_exceptions=False) as client,
        ThreadPoolExecutor(2) as pool,
    ):
        build = client.get("/api/v1/ontology/builds").json()["builds"][0]["build_id"]
        report = "/api/v1/ontology/builds/" + build + "/report"
        assert client.get(report).status_code == 200
        batches, items, assets, events = counts()
        assert events == 26
        load, commit = release._inputs, storage_bridge.commit
        committed = Event()
        first_release = Event()
        for step in ("cold", "warm", "patch"):
            loaded, resume, committing = Event(), Event(), Event()

            def pause(db, rev, loaded=loaded, resume=resume, step=step):
                rows = load(db, rev)
                if step != "patch" and not loaded.is_set():
                    assert db.in_transaction
                    loaded.set()
                    assert resume.wait(10)
                return rows

            def observe(db, before, committing=committing):
                if (
                    db.total_changes
                    and before is not None
                    and storage_bridge.cursor(db) != before
                ):
                    assert db.execute("PRAGMA cache_spill").fetchone()[0] == 0
                    committing.set()
                    commit(db, before)
                    committed.set()
                    return
                return commit(db, before)

            def pin_boundary(*args, step=step, loaded=loaded, **kwargs):
                rows = release.read_release(*args, **kwargs)
                # service.report obtains results then revalidates its materials.
                # Commit the real patch between these two O1 snapshots.
                if step == "patch" and not first_release.is_set():
                    assert len(rows) == 82
                    first_release.set()
                    loaded.set()
                    assert committed.wait(10)
                return rows

            if step == "cold":
                generation._cache = None
            with (
                patch.object(release, "_inputs", pause),
                patch.object(storage_bridge, "commit", observe),
                patch.object(builds, "read_release", pin_boundary),
            ):
                started = time.monotonic()
                read = pool.submit(client.get, report)
                try:
                    assert loaded.wait(10)
                    if step == "patch":
                        write = pool.submit(client.post, doc + "/patches", json=edits)
                        assert committing.wait(5)
                    else:
                        write = pool.submit(
                            client.post,
                            "/api/v1/batches",
                            files={"files": ("same.pdf", pdf)},
                        )
                        # PENDING denies a new reader, while O1 still owns SHARED.
                        deadline = time.monotonic() + 3
                        while True:
                            try:
                                with closing(sqlite3.connect(path, timeout=0)) as probe:
                                    probe.execute(
                                        "SELECT count(*) FROM events"
                                    ).fetchone()
                            except sqlite3.OperationalError as exc:
                                assert str(exc) == "database is locked", exc
                                break
                            assert time.monotonic() < deadline and not write.done()
                            time.sleep(0.005)
                    if step != "patch":
                        assert not write.done()
                finally:
                    resume.set()
                response = read.result(timeout=60)
                result = write.result(timeout=60)
                print(
                    step,
                    response.status_code,
                    result.status_code,
                    round(time.monotonic() - started, 3),
                )
                assert response.status_code == (409 if step == "patch" else 200), (
                    response.text[:200]
                )
                if step != "patch":
                    assert result.status_code == 201
                    assert result.json()["items"][0]["disposition"] == "duplicate"
                    batches += 1
                    items += 1
                    assert counts() == (batches, items, assets, events)
                else:
                    assert first_release.is_set() and committed.is_set()
                    assert result.status_code == 200
        assert client.post(doc + "/patches", json=edits).status_code == 409
        assert counts() == (batches, items, assets, 27)
        assert client.get(report).status_code == 409
        assert client.get("/api/v1/retrieval?q=drill").status_code == 409
        assert [e["seq"] for e in store.iter_reviews(key)].count(27) == 1
        store.rebuild_indexes()
        for rows in (store.iter_chunk_manifest(), store.iter_ontology_manifest()):
            assert not any(r["doc_id"] == key for r in rows)
        assert client.get(report).status_code == 409
        print("two duplicate receipts, one seq27, old report denied, rebuilt 0/0")


if __name__ == "__main__":
    run() if sys.argv[1:] == ["--child"] else clone("scripts.check_phase2_race")
