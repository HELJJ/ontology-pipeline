"""No network, no source archives. Verify stored outputs against frozen links."""

import pytest

from scripts import stage2_models as models
from scripts.stage2_eval import DEST, bm, lexical, load, rank, rrf, summary


def test_matches_probe():
    cs = [
        {"chunk_id": str(i), "text": t}
        for i, t in enumerate(
            ["定义", "定义", "看", "设备定义", "设备", "外部设备", "外部"]
        )
    ]
    q = "设备定义"
    assert lexical(cs, "text")(q)[:5] == [i for _, i, _ in bm.probe(cs)(q)]


def test_rrf():
    a = [str(i) for i in range(21)]
    assert rrf(a, ["1", "x"])[0] == "1"
    assert len(rrf(a, ["1", "x"])) == 20
    assert "20" not in rrf(a, ["1", "x"])


def test_batch_global_order(monkeypatch):
    ids = [str(i) for i in range(20)]

    def fake(query, texts):
        assert len(texts) <= 16
        return [
            {"index": k, "score": int(t) / 20}
            for k, t in reversed(list(enumerate(texts)))
        ]

    monkeypatch.setattr(models, "rerank", fake)
    index = {i: {"rich": i} for i in ids}
    assert models.Models().rerank("q", ids, index) == ids[::-1][:5]
    monkeypatch.setattr(models, "rerank", lambda q, t: [])
    with pytest.raises(ValueError):
        models.Models().rerank("q", ids, index)


def test_dense(monkeypatch):
    monkeypatch.setattr(
        models, "embed", lambda texts: [[float(t), 1] + [0] * 1022 for t in texts]
    )
    search = models.Models().build(
        [{"rich": i, "chunk_id": i} for i in ["0", "1", "2"]]
    )
    assert search("1") == ["1", "2", "0"]
    monkeypatch.setattr(models, "embed", lambda t: [[0] * 1024])
    with pytest.raises(ValueError):
        search("1")


def test_release():
    import hashlib

    assert (
        hashlib.sha256((DEST / "manifest.csv").read_bytes()).hexdigest()
        == "69572cf80f3b38ca2d5f3af786d251edc6172d289f9b981d66acfbd847b41f49"
    )
    manifest = load(DEST / "manifest.csv")
    ids = {r["块ID"] for r in manifest}
    assert len(ids) == len(manifest) == 1037
    assert sum(r["来源"] == "严格" for r in manifest) == 151
    assert ids == {r["块ID"] for r in load(DEST / "sources.csv")}
    links = load(DEST / "audit.csv")
    rows = load(DEST / "detail.csv")
    assert len(rows) == len({(x["题号"], x["版本"]) for x in rows}) == 205
    assert {x["版本"] for x in rows} == {"E0", "E1", "E2", "E3", "E4"}
    pools = {}
    for metric in load(DEST / "metrics.csv"):
        if metric["口径"] != "主":
            continue
        scores = []
        for x in rows:
            if x["版本"] != metric["版本"]:
                continue
            q = x["题号"]
            hits = [i.split("/")[1] for i in x["Top5"].split()]
            pool = hits + x["后15"].split()
            assert len(set(pool)) == len(pool) and set(pool) <= ids
            pools[x["版本"], q] = pool
            if x["版本"] == "E3":
                assert pool == rrf(pools["E1", q], pools["E2", q])
            if x["版本"] == "E4":
                assert len(hits) == 5 and set(hits) <= set(pools["E3", q])
            groups = {}
            for r in links:
                if r["题号"] == q:
                    groups.setdefault(r["组"], set()).add(r["块ID"])
            f, a, k = rank(
                list(groups.values()), [{"units": [{"id": i}]} for i in hits]
            )
            assert (f, a, k / len(groups)) == (
                int(x["相关首证"]),
                int(x["相关全证"]),
                float(x["相关完整率"]),
            )
            scores.append(
                (f, a, k / len(groups))
                if x["状态"] in ("初稿", "原件核验")
                else (0, 0, 0)
            )
            assert scores[-1] == (int(x["首证"]), int(x["全证"]), float(x["完整率"]))
        assert len(scores) == 41
        assert summary(scores) == list(map(float, list(metric.values())[2:8]))
