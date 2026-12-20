import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from main import app, docs
from samples import load

client = TestClient(app)
root = "/api/v1/documents"


def test_frozen():
    assert client.get("/openapi.json").json() == json.loads(
        Path("openapi.json").read_bytes()
    )
    assert client.get(root + "/unknown").status_code == 404
    assert client.get(root + "?limit=101").status_code == 422


real = pytest.mark.skipif(not docs, reason="WB_TRIALS and WB_BENCH required")


@real
def test_pair():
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
def test_readonly():
    s, _, pages, _ = next(iter(docs.values()))
    path = root + "/" + s.id
    b = pages[0].blocks[0]
    edit = {"block_id": b.id, "field": "content", "value": b.content}
    for endpoint, extra in [
        ("patches", {"edits": [edit]}),
        ("review", {"review": s.review}),
        ("recompute", {}),
    ]:
        body = dict(base_version=0, actor="pytest", reason="只读校验", **extra)
        assert client.post(path + "/" + endpoint, json=body).status_code == 501
        r = client.post(path + "/" + endpoint, json={**body, "base_version": 1})
        assert r.status_code == 409 and r.json()["current_version"] == 0
    assert client.get(path + "/audit").json() == []
