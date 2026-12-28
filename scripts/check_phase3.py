"""Fault injection on a disposable Phase 3 restore after the seq27 exclusion."""

import sqlite3
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

from scripts.check_mirror import DATA, configure
from src.storage import cutover, review_projector
from src.storage.fs_utils import ROOT, check, read
from src.storage.store import JsonlBackend


def main():
    check(
        DATA.name.startswith("p2-") and read(DATA / "phase3.json") == "v2",
        "disposable restore only",
    )
    configure(DATA / "wb")
    from ledger import Ledger
    from main import app
    from storage_bridge import bind_ledger

    path = cutover.ledger_path(DATA)
    rows, _ = cutover.history(DATA)
    check(len(rows) == 27 and rows[-1][1].startswith("c4d032"), "expected seq27")
    key, result = rows[-1][1].split(":")
    url = "/api/v1/documents/" + key
    cmd = {
        "actor": "offline",
        "reason": "private fault rehearsal",
        "base_version": 7,
        "result_sha256": result,
    }
    append = cutover.append

    def fault(db, before):
        append(db, before)
        raise sqlite3.OperationalError("database is locked")

    with TestClient(app) as c:
        with patch.object(cutover, "append", fault):
            response = c.post(url + "/recompute", json=cmd)
            assert response.status_code == 503, response.text
        assert c.get(url + "/audit").status_code == 503
        assert c.get("/api/v1/retrieval?q=test").status_code == 409
        with closing(sqlite3.connect(path)) as db:
            assert len(cutover.events(db)) == 27 and len(cutover.history(DATA)[0]) == 28
        print("journal committed before SQLite, release withheld")
    with TestClient(app) as c:
        assert len(cutover.history(DATA)[0]) == 28
        assert c.get(url + "/audit").status_code == 200
        j = c.post(url + "/recompute", json=cmd).json()
        assert c.get(url + "/jobs/" + j["id"]).json()["status"] == "succeeded"
        original = review_projector.append_history

        def interrupt(p, rows):
            if p.is_relative_to(ROOT):
                from src.storage.fs_utils import encode

                with p.open("ab") as f:
                    f.write(encode(rows[-1])[:11])
                raise OSError("injected partial projection")
            original(p, rows)

        with patch.object(review_projector, "append_history", interrupt):
            response = c.post(url + "/review", json=dict(**cmd, review="approved"))
            assert response.status_code == 200, response.text
        assert (ROOT / "review.pending").is_file()
        assert c.get("/api/v1/retrieval?q=test").status_code == 409
        print("torn projection blocked")
    with TestClient(app) as c:
        assert (
            not (ROOT / "ledger.pending").exists()
            and not (ROOT / "review.pending").exists()
        )
        assert c.get(url).json()["version"] == 8
        assert (
            c.post(url + "/review", json=dict(**cmd, review="approved")).status_code
            == 409
        )
        store = JsonlBackend()
        store.rebuild_indexes()
        with closing(sqlite3.connect(path)) as db:
            cutover.verify_log(db)
            assert len(cutover.events(db)) == 30
        assert (
            len(
                [r for r in store.iter_ontology_manifest() if r["source_sha256"] == key]
            )
            == 81
        )
        print("seq30 recovered, v8, exactly 81 ontology rows, duplicate rejected")
    bind_ledger(Ledger(path))


if __name__ == "__main__":
    main()
