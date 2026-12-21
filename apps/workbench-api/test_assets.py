"""Offline tests using WB_TEST_PDF and optional real WB_TRIALS archives."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import pymupdf
import pytest
from fastapi import UploadFile
from fastapi.testclient import TestClient

import asset_store
import main
from asset_store import AssetStore
from ledger import Ledger
from samples import source_dir

API = "/api/v1"


@pytest.fixture
def pdf():
    if not os.getenv("WB_TEST_PDF"):
        pytest.skip("set WB_TEST_PDF to a real business PDF")
    return Path(os.environ["WB_TEST_PDF"])


@contextmanager
def connected(home, monkeypatch, trials=False):
    with monkeypatch.context() as env:
        env.setenv("WB_HOME", str(home))
        env.delenv("WB_DB", raising=False)
        if not trials:
            env.delenv("WB_TRIALS", raising=False)
            env.delenv("WB_BENCH", raising=False)
            env.setattr(main, "docs", {})
        with TestClient(main.app) as client:
            state = main.app.state
            env.setattr(
                state, "assets", AssetStore(state.ledger, state.storage), raising=False
            )
            yield client


def submit(client, *paths):
    files = [
        ("files", (path.name, path.read_bytes(), "application/pdf")) for path in paths
    ]
    return client.post(API + "/batches", files=files)


def test_empty(tmp_path, monkeypatch):
    with connected(tmp_path, monkeypatch) as client:
        assert client.get(API + "/assets").json() == {"total": 0, "items": []}
        assert client.get(API + "/batches/missing").status_code == 404


def test_batch_and_restart(tmp_path, monkeypatch, pdf):
    content = pdf.read_bytes()
    key = sha256(content).hexdigest()
    route = API + "/assets/" + key
    with connected(tmp_path, monkeypatch) as client:
        assert (
            client.get(route).status_code
            == client.get(route + "/pdf").status_code
            == 404
        )
        result = client.post(
            API + "/batches",
            files=[
                ("files", ("../../" + pdf.name, content)),
                ("files", (pdf.stem, content)),
                ("files", (key + ".PDF", content)),
            ],
        )
        assert result.status_code == 201
        batch = result.json()
        items = batch["items"]
        assert [i["position"] for i in items] == [0, 1, 2]
        assert [i["disposition"] for i in items] == ["created", "rejected", "duplicate"]
        assert items[0]["name"] == pdf.name
        assert items[0]["document_id"] == items[2]["document_id"] == key
        assert items[1]["error"] and items[1]["document_id"] is None
        assert list((tmp_path / "pdf").iterdir()) == [tmp_path / "pdf" / (key + ".pdf")]

    with connected(tmp_path, monkeypatch) as client:
        assert client.get(API + "/batches/" + batch["id"]).json() == batch
        assert submit(client, pdf).json()["items"][0]["disposition"] == "duplicate"
        asset = client.get(route).json()
        assert asset["name"] == pdf.name and asset["origin"] == "upload"
        assert asset["byte_size"] == len(content)
        with pymupdf.open(pdf) as doc:
            assert asset["pages"] == doc.page_count
        assert asset["active_result_sha256"] is None and "pdf_path" not in asset
        for search in [key[:16].upper(), pdf.name]:
            assert client.get(API + "/assets", params={"q": search}).json() == {
                "total": 1,
                "items": [asset],
            }
        assert client.get(API + "/assets?offset=1").json() == {"total": 1, "items": []}
        assert client.get(route + "/pdf").content == content
        part = client.get(route + "/pdf", headers={"Range": "bytes=0-9"})
        assert part.status_code == 206 and part.content == content[:10]


def test_admission(tmp_path, monkeypatch, pdf):
    size = pdf.stat().st_size
    with connected(tmp_path, monkeypatch) as client:
        for attr, limit in [("MAX_FILES", 1), ("MAX_BATCH_BYTES", size)]:
            with monkeypatch.context() as env:
                env.setattr(asset_store, attr, limit)
                assert submit(client, pdf, pdf).status_code == 413
        for attr, limit, reason in [
            ("MAX_FILE_BYTES", size - 1, "大小"),
            ("MAX_PAGES", 0, "页数"),
            ("RESERVE_BYTES", 1 << 62, "空间"),
        ]:
            with monkeypatch.context() as env:
                env.setattr(asset_store, attr, limit)
                item = submit(client, pdf).json()["items"][0]
                assert item["disposition"] == "rejected" and reason in item["error"]
        assert client.get(API + "/assets").json()["total"] == 0
        assert not list((tmp_path / "pdf").iterdir())


def test_concurrent(tmp_path, pdf):
    store = AssetStore(Ledger(tmp_path / "ledger.sqlite3"), tmp_path)

    def send(_):
        with pdf.open("rb") as stream:
            return store.upload([UploadFile(stream, filename=pdf.name)]).items[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(send, range(2))
    assert first.document_id == second.document_id
    assert {first.disposition, second.disposition} == {"created", "duplicate"}
    assert store.search("", 0, 20).total == 1


@pytest.mark.skipif(not main.docs, reason="requires local M3 and review archives")
def test_extend_trials(tmp_path, monkeypatch, pdf):
    summary, original, *_ = next(iter(main.docs.values()))
    record = source_dir(summary.id, summary.result_sha256) / "record.json"
    with connected(tmp_path, monkeypatch, trials=True) as client:
        count = client.get(API + "/assets").json()["total"]
        key = sha256(pdf.read_bytes()).hexdigest()
        if client.get(API + "/assets/" + key).status_code == 200:
            pytest.skip("choose WB_TEST_PDF outside the registered trial set")
        route = API + "/assets/" + summary.id
        before = client.get(route).json()
        assert before["origin"] == "trial"
        assert before["active_result_sha256"] == summary.result_sha256
        result = client.post(
            API + "/batches",
            files=[
                ("files", (original.name, original.read_bytes())),
                ("files", (pdf.name, record.read_bytes(), "application/pdf")),
                ("files", (pdf.name, pdf.read_bytes())),
            ],
        )
        items = result.json()["items"]
        assert [i["disposition"] for i in items] == ["duplicate", "rejected", "created"]
        assert items[0]["document_id"] == summary.id and items[2]["document_id"] == key
        assert "文件头" in items[1]["error"]
        assert client.get(route).json() == before
        assert client.get(route + "/pdf").content == original.read_bytes()
        assert client.get(API + "/assets?limit=1").json()["total"] == count + 1
        assert client.get(API + "/documents").json()["total"] == len(main.docs)
        assert len(list((tmp_path / "pdf").iterdir())) == 1

    with connected(tmp_path, monkeypatch, trials=True) as client:
        assert client.get(API + "/assets").json()["total"] == count + 1
        assert client.get(route).json() == before
        assert client.get(API + f"/assets/{key}/pdf").content == pdf.read_bytes()
        assert (
            client.get(API + "/batches/" + result.json()["id"]).json() == result.json()
        )


@pytest.mark.skipif(not main.docs, reason="requires a second business PDF")
def test_multi_pdf(tmp_path, monkeypatch, pdf):
    key = sha256(pdf.read_bytes()).hexdigest()
    other = next((s[1] for k, s in main.docs.items() if k != key), None)
    if not other:
        pytest.skip("two distinct business PDFs required")
    with connected(tmp_path, monkeypatch) as client:
        batch = submit(client, pdf, other).json()
        assert [item["disposition"] for item in batch["items"]] == [
            "created",
            "created",
        ]
        assert client.get(API + "/assets").json()["total"] == 2
        for item, path in zip(batch["items"], (pdf, other), strict=True):
            route = API + "/assets/" + item["document_id"] + "/pdf"
            assert client.get(route).content == path.read_bytes()
