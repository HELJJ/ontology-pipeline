"""Mutating API checks require a newly created private clone of the entire mirror."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def run():
    from scripts.check_mirror import DATA, configure
    from src.storage.fs_utils import ROOT
    from src.storage.store import JsonlBackend

    assert DATA.name.startswith("p2-write-") and os.environ["WB_DB"] == str(
        DATA / "wb/demo.sqlite"
    )
    configure(DATA / "wb")
    from fastapi.testclient import TestClient
    from main import app

    store = JsonlBackend()
    key = store.resolve_doc_id(legacy_index=14)
    run = store.get_run(key, store.get_current(key)["run_id"])
    source = run["source_sha256"]
    path = "/api/v1/documents/" + source
    with TestClient(app) as client:

        def command(version):
            return {
                "result_sha256": run["result_sha256"],
                "actor": "mirror",
                "reason": "isolated regression",
                "base_version": version,
            }

        pdf = store.get_original_path(key, source)
        for sample, expected in (
            (pdf, "rejected"),
            (next((DATA / "wb/trials/m7-expansion/pdf").glob("*.pdf")), "duplicate"),
        ):
            result = client.post(
                "/api/v1/batches", files={"files": ("sample.pdf", sample.read_bytes())}
            )
            assert result.json()["items"][0]["disposition"] == expected, result.text
        patch = dict(
            **command(6),
            edits=[
                {"field": "excluded", "block_id": "/pages/2/blocks/3", "value": True}
            ],
        )
        assert client.get("/api/v1/retrieval?q=drill").status_code == 200
        assert client.post(path + "/patches", json=patch).status_code == 200
        assert client.post(path + "/patches", json=patch).status_code == 409
        assert list(store.iter_reviews(key))[-1]["seq"] == 27
        assert client.get("/api/v1/retrieval?q=drill").status_code == 409
        build = client.get("/api/v1/ontology/builds").json()["builds"][0]["build_id"]
        assert (
            client.get("/api/v1/ontology/builds/" + build + "/report").status_code
            == 409
        )
        assert not (ROOT / "ledger.pending").exists()
        store.rebuild_indexes()
        assert not any(c["doc_id"] == key for c in store.iter_chunk_manifest())
        assert not any(c["doc_id"] == key for c in store.iter_ontology_manifest())
        print(
            "patch seq27; stale report and duplicate rejected; zero manifest references"
        )
        job = client.post(path + "/recompute", json=command(7)).json()
        assert client.get(path + "/jobs/" + job["id"]).json()["status"] == "succeeded"
        assert (
            client.post(
                path + "/review", json=dict(**command(7), review="approved")
            ).status_code
            == 200
        )
        assert not (ROOT / "ledger.pending").exists()
        store.rebuild_indexes()
        rows = [c for c in store.iter_ontology_manifest() if c["doc_id"] == key]
        chunks = [c for c in store.iter_chunk_manifest() if c["doc_id"] == key]
        assert (len(chunks), len(rows)) == (49, 81)
        assert not any(
            s["block"] == "/pages/2/blocks/3" for r in rows for s in r["sources"]
        )
        assert (
            client.get("/api/v1/ontology/builds/" + build + "/report").status_code
            == 409
        )
        print("v8 approved in copy", len(chunks), len(rows), "old report still blocked")
        import pymupdf

        doc = pymupdf.open()
        doc.new_page().insert_text((60, 60), "Phase 2 isolated upload")
        payload = doc.tobytes()
        for status in ("created", "duplicate"):
            result = client.post(
                "/api/v1/batches", files={"files": ("sample.pdf", payload)}
            )
            assert result.json()["items"][0]["disposition"] == status, result.text
        print("upload created once")


def clone(module="scripts.check_phase2_write"):
    from src.storage.fs_utils import DATA

    with TemporaryDirectory(dir=DATA.parent, prefix="p2-write-") as tmp:
        dst = Path(tmp)
        for name in ("ontology-data", "backups", "wb"):

            def subset(directory, children):
                if (
                    module
                    in ("scripts.check_phase2_parse", "scripts.check_phase2_isolation")
                    and Path(directory) == DATA / "ontology-data/docs"
                ):
                    from src.storage.fs_utils import read

                    assets = {
                        x["document_id"]
                        for x in read(DATA / "ontology-data/ledger.json")["assets"]
                    }
                    return [
                        k
                        for k in children
                        if not any(
                            o["source_sha256"] in assets
                            for o in read(Path(directory) / k / "manifest.json")[
                                "originals"
                            ]
                        )
                    ]
                if (
                    module
                    in ("scripts.check_phase2_parse", "scripts.check_phase2_isolation")
                    and Path(directory) == DATA / "ontology-data"
                ):
                    return [
                        k
                        for k in children
                        if k.startswith(".withdrawn")
                        or k in ("indexes", "publication.json")
                    ]
                return []

            shutil.copytree(DATA / name, dst / name, ignore=subset)
        import sqlite3

        with sqlite3.connect(dst / "wb/demo.sqlite") as db:
            db.execute(
                "update assets set pdf_path=replace(pdf_path,?,?)",
                (str(DATA), str(dst)),
            )
            sql = db.execute(
                "SELECT sql FROM sqlite_master WHERE name='immutable_candidate'"
            ).fetchone()[0]
            db.execute("drop trigger immutable_candidate")
            db.execute(
                "update candidates set archive_path=replace(archive_path,?,?)",
                (str(DATA), str(dst)),
            )
            db.execute(sql)
        subprocess.run(
            [sys.executable, "-Bu", "-m", module, "--child"],
            check=True,
            env=dict(
                os.environ,
                STORAGE_READ_MODE="v2",
                P2_FIXTURES=str(DATA / "ontology-data"),
                WB_DB=str(dst / "wb/demo.sqlite"),
                ONTOLOGY_DATA_ROOT=str(dst / "ontology-data"),
            ),
        )


if __name__ == "__main__":
    run() if sys.argv[1:] == ["--child"] else clone()
