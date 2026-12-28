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
    with TestClient(app) as client:
        assert client.get("/api/v1/documents/" + key).status_code == 200
        print("restart PASS")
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
    os.environ["STORAGE_READ_MODE"] = "v2"
    with TestClient(app) as client:
        assert client.get("/api/v1/retrieval?q=drill").status_code == 409
        assert len(list(store.iter_reviews(doc))) == 1
        print("legacy increment projected once, prior generation blocked")


if __name__ == "__main__":
    run() if sys.argv[1:] == ["--child"] else clone("scripts.check_phase2_parse")
