"""Damage, withdrawal and prepared-version regressions in a private real corpus."""

import os
import sqlite3
import sys

from scripts.check_phase2_write import clone


def run():
    from scripts.check_mirror import DATA, configure

    assert DATA.name.startswith("p2-write-")
    configure(DATA / "wb")
    from fastapi.testclient import TestClient
    from main import app

    from src.storage.fs_utils import ROOT
    from src.storage.generation import generation
    from src.storage.store import JsonlBackend

    store = JsonlBackend()
    store.rebuild_indexes()
    key = store.resolve_doc_id(legacy_index=14)
    run = store.get_current(key)["run_id"]
    meta = store.get_run(key, run)
    source = meta["source_sha256"]
    doc = "/api/v1/documents/" + source
    query = "/api/v1/retrieval?q=钻机"
    file = store.doc(key) / "runs" / run / "quality/m7_report.json"
    original = file.read_bytes()
    file.write_bytes(original + b" ")
    for mode in ("legacy", "dual_verify", "v2"):
        os.environ["STORAGE_READ_MODE"] = mode
        with TestClient(app) as client:
            docs = client.get("/api/v1/documents").json()
            assert docs["total"] == (7 if mode == "v2" else 8)
            assert client.get(doc).status_code == (404 if mode == "v2" else 200)
            other = next(d for d in docs["items"] if d["id"] != source)
            assert client.get("/api/v1/documents/" + other["id"]).status_code == 200
            builds = client.get("/api/v1/ontology/builds").json()
            assert builds["experiment"]
            report = (
                "/api/v1/ontology/builds/" + builds["builds"][0]["build_id"] + "/report"
            )
            status = client.get(report).status_code
            assert status == (409 if mode == "v2" else 200), status
            if mode != "legacy":
                assert client.get(query).status_code == 200
                data = generation(ROOT)
                for name in ("chunk_manifest.jsonl", "ontology_manifest.jsonl"):
                    assert data[name] and source.encode() not in data[name]
            print("damaged", mode, docs["total"], "report", status, "SAMOD available")
    file.write_bytes(original)
    with TestClient(app) as client:
        assert client.get(doc).status_code == 200
        assert client.get(report).status_code == 200
        assert client.get(query).status_code == 200
        # Simulate an old executable changing the operational database without a hook.
        with sqlite3.connect(DATA / "wb/demo.sqlite") as db:
            row = db.execute(
                "SELECT p.rowid FROM preparations p JOIN active_results "
                "USING(document_id,result_sha256) LIMIT 1"
            ).fetchone()
            db.execute("UPDATE preparations SET status='failed' WHERE rowid=?", row)
        assert client.get(query).status_code == 409
        assert client.get(report).status_code == 409
        try:
            store.rebuild_indexes()
        except ValueError as exc:
            assert "unprojected ledger change" in str(exc)
        else:
            raise AssertionError("unbound preparation was published")
        from storage_bridge import bind_ledger
        from ledger import Ledger

        bind_ledger(Ledger(DATA / "wb/demo.sqlite"))
        try:
            store.rebuild_indexes()
        except ValueError as exc:
            assert "active candidate not ready" in str(exc), exc
        else:
            raise AssertionError("restart re-certified an unavailable active result")
        with sqlite3.connect(DATA / "wb/demo.sqlite") as db:
            db.execute("UPDATE preparations SET status='ready' WHERE rowid=?", row)
        bind_ledger(Ledger(DATA / "wb/demo.sqlite"))
        store.rebuild_indexes()
        print("preparation mismatch blocked cached search, O1 and rebuild")
        source3 = next(
            i["id"]
            for i in client.get("/api/v1/documents").json()["items"]
            if i["id"].startswith("4e083948")
        )
        base = "/api/v1/assets/" + source3
        first = client.get(base + "/versions").json()
        assert len(first) == 2
        active = next(i for i in first if i["active"])
        other = next(i for i in first if not i["active"])
        for target in (other, active):
            current = client.get("/api/v1/documents/" + source3).json()
            body = dict(
                actor="offline",
                reason="isolated switch",
                base_result_sha256=current["result_sha256"],
                base_version=current["version"],
                result_sha256=target["result"]["result_sha256"],
            )
            answer = client.post(base + "/active", json=body)
            assert answer.status_code == 200, answer.text
            assert client.post(base + "/active", json=body).status_code == 409
            assert client.get(query).status_code == 409
            store.rebuild_indexes()
            n = sum(c["source_sha256"] == source3 for c in store.iter_chunk_manifest())
            assert n == (29 if target is active else 0), n
            print("selected", body["result_sha256"][:8], "chunks", n)
    os.environ["STORAGE_READ_MODE"] = "legacy"
    with TestClient(app) as client:
        patch = dict(
            actor="offline",
            reason="legacy patch",
            base_version=6,
            result_sha256=meta["result_sha256"],
            edits=[dict(field="excluded", block_id="/pages/2/blocks/3", value=True)],
        )
        assert client.post(doc + "/patches", json=patch).status_code == 200
        assert client.post(doc + "/patches", json=patch).status_code == 409
        assert list(store.iter_reviews(key))[-1]["seq"] == 27
        for read in (store.iter_chunk_manifest, store.iter_ontology_manifest):
            try:
                list(read())
            except ValueError:
                continue
            raise AssertionError("old generation was visible")
        store.rebuild_indexes()
        assert not any(c["doc_id"] == key for c in store.iter_chunk_manifest())
        assert not any(c["doc_id"] == key for c in store.iter_ontology_manifest())
    for mode in ("dual_verify", "v2", "legacy"):
        os.environ["STORAGE_READ_MODE"] = mode
        with TestClient(app) as client:
            assert client.get(report).status_code == 409
            assert client.get(doc).json()["version"] == 7
            assert list(store.iter_reviews(key))[-1]["seq"] == 27
            print(mode, "seq27 mirror 0/0, prior build denied")


if __name__ == "__main__":
    run() if sys.argv[1:] == ["--child"] else clone("scripts.check_phase2_isolation")
