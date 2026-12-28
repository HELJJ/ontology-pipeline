"""Replay a real MinerU result through the upload, task and preparation API."""

import os
import shutil
import sys
import time
from pathlib import Path

from scripts.check_phase2_write import clone


def run():
    from scripts.check_mirror import DATA, configure
    from src.storage.fs_utils import LEGACY, ROOT, read, sha
    from src.storage.store import JsonlBackend

    assert DATA.name.startswith("p2-write-")
    configure(DATA / "wb")
    from fastapi.testclient import TestClient
    from main import app
    from upload import NormalizedResult, RemoteState

    frozen = JsonlBackend(Path(os.environ["P2_FIXTURES"]))
    item = frozen.get_manifest(frozen.resolve_doc_id(legacy_index="119"))
    o = item["originals"][0]
    key = o["source_sha256"]
    archive = LEGACY / "night_20261221/m3" / key
    result = sha(archive / "result.zip")
    pdf = frozen.get_original_path(item["doc_id"], key)
    store = JsonlBackend()
    assert store.resolve_doc_id(source_sha256=key) is None
    with TestClient(app) as client:

        def collect(remote, doc, stage):
            assert key == doc
            shutil.copytree(archive, stage / key)
            pages = read(archive / "raw/structured_content.json")["pages"]
            return NormalizedResult(
                document_id=doc,
                result_sha256=result,
                engine="mineru",
                pages=len(pages),
                blocks=sum(len(p["blocks"]) for p in pages),
                readable=True,
                error=None,
            )

        engine = app.state.engine
        engine.submit = lambda path, token: "isolated-replay"
        engine.poll = lambda remote: RemoteState(
            status="succeeded", progress=100, error=None
        )
        engine.collect = collect
        for expected in ("created", "duplicate"):
            response = client.post(
                "/api/v1/batches", files={"files": (o["filename"], pdf.read_bytes())}
            )
            assert response.json()["items"][0]["disposition"] == expected, response.text
            task = client.post("/api/v1/tasks", json={"document_id": key})
            assert task.status_code == 202, task.text
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                data = client.get("/api/v1/tasks/" + task.json()["id"]).json()
                assert data["status"] != "failed", data
                if (
                    data["status"] == "succeeded"
                    and client.get("/api/v1/documents/" + key).status_code == 200
                ):
                    break
                time.sleep(0.2)
            else:
                raise TimeoutError(data)
            assert not (ROOT / "ledger.pending").exists()
            doc = store.resolve_doc_id(source_sha256=key)
            assert doc and len(store.list_runs(doc)) == 1
            print(expected, key[:8], result[:8], store.get_current(doc))
        store.rebuild_indexes()
        assert any(c["doc_id"] == doc for c in store.iter_chunk_manifest())
        print("verified preparation and manifest")
    # The asset endpoint and scheduler share the same path guard. Validate
    # both after restoring an older reader, including a real archive replay.
    for mode in ("v2", "dual_verify", "legacy"):
        os.environ["STORAGE_READ_MODE"] = mode
        with TestClient(app) as client:
            for route in ("assets", "documents"):
                response = client.get("/api/v1/" + route + "/" + key + "/pdf")
                assert (
                    response.status_code == 200 and response.content == pdf.read_bytes()
                )
            repeat = client.post(
                "/api/v1/batches", files={"files": ("alias.pdf", pdf.read_bytes())}
            )
            assert repeat.json()["items"][0]["disposition"] == "duplicate"
            assert len(client.get("/api/v1/assets/" + key + "/versions").json()) == 1
            print(mode, "restart, asset and document bytes, duplicate PASS")
            if mode == "legacy":
                app.state.engine.submit = engine.submit
                app.state.engine.poll = engine.poll
                app.state.engine.collect = collect
                task = client.post("/api/v1/tasks", json={"document_id": key})
                assert task.status_code == 202, task.text
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    row = client.get("/api/v1/tasks/" + task.json()["id"]).json()
                    if row["status"] == "succeeded":
                        break
                    assert row["status"] != "failed", row
                    time.sleep(0.2)
                else:
                    raise TimeoutError(row)
                assert len(store.list_runs(doc)) == 1
                assert (
                    len(client.get("/api/v1/assets/" + key + "/versions").json()) == 1
                )
                print("rollback scheduler replayed the original once")
    os.environ["STORAGE_READ_MODE"] = "legacy"
    with TestClient(app) as client:
        command = dict(
            result_sha256=result,
            base_version=0,
            actor="offline",
            reason="intervening legacy review",
            review="in_review",
        )
        assert (
            client.post(
                "/api/v1/documents/" + key + "/review", json=command
            ).status_code
            == 200
        )
        assert len(list(store.iter_reviews(doc))) == 1
        assert not (ROOT / "indexes").exists()
    os.environ["STORAGE_READ_MODE"] = "v2"
    with TestClient(app) as client:
        assert client.get("/api/v1/retrieval?q=drill").status_code == 409
        assert len(list(store.iter_reviews(doc))) == 1
        print("legacy increment projected once, prior generation blocked")


if __name__ == "__main__":
    run() if sys.argv[1:] == ["--child"] else clone("scripts.check_phase2_parse")
