import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from main import app, docs
from samples import load


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("WB_DB", str(tmp_path / "ledger.sqlite3"))
    with TestClient(app) as session:
        yield session


root = "/api/v1/documents"


def test_frozen(client):
    assert client.get("/openapi.json").json() == json.loads(
        Path("openapi.json").read_bytes()
    )
    assert client.get(root + "/unknown").status_code == 404
    assert client.get(root + "?limit=101").status_code == 422


def paired_fixture():
    return len(docs) == 6 and all(
        any(b.source == "docling" for p in sample[2] for b in p.blocks)
        for sample in docs.values()
    )


real = pytest.mark.skipif(
    not paired_fixture(), reason="six paired regression fixtures required"
)


@real
def test_pair(client):
    assert len(load("legacy")) == len(docs) == 6
    assert client.get(root + "?review=pending&limit=1").json()["total"] == 6
    assert client.get(root + "?review=approved").json()["total"] == 0
    for (s, f, pages, issues), (count, m, d, q) in zip(
        docs.values(),
        [
            (4, 93, 118, 14),
            (6, 137, 178, 16),
            (13, 324, 357, 12),
            (16, 163, 278, 7),
            (16, 185, 222, 7),
            (12, 107, 192, 2),
        ],
        strict=True,
    ):
        path = root + "/" + s.id
        assert client.get(path).json() == s.model_dump()
        assert client.get(path + "/issues").json() == [i.model_dump() for i in issues]
        assert len(issues) == q
        assert client.get(path + "/pages/0").status_code == 404
        assert client.get(path + "/pages/" + str(count + 1)).status_code == 404
        r = client.get(path + "/pdf", headers={"Range": "bytes=0-4"})
        assert r.status_code == 206 and r.content == b"%PDF-"
        assert r.headers["content-range"] == f"bytes 0-4/{f.stat().st_size}"
        assert (
            client.get(
                path + "/pdf", headers={"Range": f"bytes={f.stat().st_size}-"}
            ).status_code
            == 416
        )
        with pymupdf.open(f) as pdf:
            assert len(pdf) == len(pages) == count
            ids = set()
            for i, p in enumerate(pdf):
                data = client.get(path + f"/pages/{i + 1}").json()
                assert data["page_idx"] == i and p.rotation == 0
                assert (
                    abs(p.rect.width - data["width_pt"]) < 0.5
                    and abs(p.rect.height - data["height_pt"]) < 0.5
                )
                for block in data["blocks"]:
                    x, y, r, b = block["bbox"]
                    assert 0 <= x < r <= 1 and 0 <= y < b <= 1
                    ids.add(block["id"])
            assert len(ids) == m + d and sum(x.startswith("docling:") for x in ids) == d
            assert all(
                l.block_id in ids
                for issue in issues
                for l in issue.locations
                if l.block_id
            )


@real
def test_verified_reading_and_pdf_fallback(client):
    total = {"table": 0, "image": 0, "chart": 0, "equation": 0}
    for s, _, pages, _ in docs.values():
        path = root + "/" + s.id
        data = client.get(path + "/preview").json()
        assert data["version"] == 0
        for page, blocks in zip(pages, data["pages"], strict=True):
            mineru = [b for b in page.blocks if b.source == "mineru"]
            for i, (b, entry) in enumerate(zip(mineru, blocks, strict=True)):
                assert entry["original"] == b.model_dump(mode="json")
                assert entry["revised"] is None
                if b.type not in total:
                    continue
                total[b.type] += 1
                assert entry["image"]
                if b.type in ("image", "chart"):
                    r = client.get(f"{path}/pages/{page.physical_page}/images/{i}")
                    assert r.headers["content-type"] == "image/webp"
                    assert r.content[:4] == b"RIFF" and r.content[8:12] == b"WEBP"
        assert client.get(path + "/pages/1/images/-1").status_code == 404
        assert client.get(path + "/pages/0/raster").status_code == 404
        image = client.get(path + "/pages/1/raster")
        assert image.headers["content-type"] == "image/png"
        assert image.content.startswith(b"\x89PNG")
    assert total == {"table": 36, "image": 14, "chart": 2, "equation": 7}
