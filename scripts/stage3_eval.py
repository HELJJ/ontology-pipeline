"""Frozen retrieval methods on the offline supplement. No vector persistence."""

import argparse
import json
from pathlib import Path

from scripts import stage2_eval as ev
from scripts.stage2_models import Models
from scripts.stage3_m7 import anchors, audit, digest, load, sha


def corpus(root):
    frozen = ev.corpus()
    manifest = Path("stage2/manifest.csv")
    assert (
        digest(manifest)
        == "69572cf80f3b38ca2d5f3af786d251edc6172d289f9b981d66acfbd847b41f49"
    )
    assert (
        digest(Path("stage2/sources.csv"))
        == "562f9d88599ba066dd3fd332b1ea161ba92c54ad4059ca7acc0fe27d8bba7860"
    )

    def row(c):
        return [
            c["kind"],
            c["n"],
            c["source"],
            c["chunk_id"],
            sha(c["text"]),
            sha(c["rich"]),
            " ".join(u["id"] for u in c["units"]),
        ]

    assert sorted(row(c) for c in frozen) == sorted(
        list(x.values()) for x in load(manifest)
    )
    new = audit(root)
    all_chunks = frozen + new
    assert len({c["chunk_id"] for c in all_chunks}) == len(all_chunks)
    ids = [u["id"] for c in all_chunks for u in c["units"]]
    assert len(set(ids)) == len(ids)
    return all_chunks, new, row


def run(root, dest, models):
    dest.mkdir(parents=True, exist_ok=False)
    ev.DEST = dest
    cs, new, row = corpus(root)
    ev.save(
        "manifest",
        "来源 编号 SHA256 块ID 正文SHA256 E1SHA256 单元序列",
        sorted(map(row, cs), key=lambda r: r[3]),
    )
    ev.save(
        "sources",
        "块ID 编号 文件名 SHA256 原件位置",
        (
            [
                c["chunk_id"],
                c["n"],
                c["name"],
                c["source"],
                " / ".join(
                    ev.positions(u)
                    if c["n"].isdigit()
                    else "OOXML段(0起)" + str(u["sources"][0]["evidence"]["block_idx"])
                    for u in c["units"]
                ),
            ]
            for c in cs
        ),
    )
    ev.save(
        "added",
        "编号 体裁 规则 块ID 单元ID 顺序 归档ID 阶段一ID 原件SHA256 输入正文SHA256 输出正文SHA256 页块矩形",
        (
            [
                c["n"],
                "标准",
                c["kind"],
                c["chunk_id"],
                u["id"],
                u["order"],
                c["parent"],
                c["input_id"],
                c["source"],
                c["input_sha"],
                sha(c["text"]),
                json.dumps(anchors(u)),
            ]
            for c in new
            for u in c["units"]
        ),
    )
    for file, expected in ev.DEV.items():
        assert sha((ev.OUT / file).read_text(encoding="utf-8-sig")) == expected
    index = {c["chunk_id"]: c for c in cs}
    searches = [ev.lexical(cs, f) for f in ("text", "rich")]
    if models:
        dense = models.build(cs)
    before = {(x["版本"], x["题号"]): x for x in load(Path("stage2/detail.csv"))}
    details = []
    metrics = []
    for q, groups in ev.questions(cs):
        query = q["问题"]
        hits = {"E0": searches[0](query)}
        if models:
            hits["E4"] = models.rerank(
                query, ev.rrf(searches[1](query), dense(query)), index
            )
        for name, ids in hits.items():
            key = q["题号"]
            b = before[name, key]
            top = [index[i] for i in ids[:5]]
            f, a, k = ev.rank(groups, top)
            score = (
                (f, a, k / len(groups))
                if q["状态"] in ("初稿", "原件核验")
                else (0, 0, 0)
            )
            labels = " ".join(c["n"] + "/" + c["chunk_id"] for c in top)
            details.append(
                [
                    name,
                    key,
                    q["状态"],
                    *score,
                    b["首证"],
                    b["全证"],
                    int(labels != b["Top5"]),
                    labels,
                    f,
                    a,
                    k / len(groups),
                ]
            )
    for name in sorted({d[0] for d in details}):
        metrics.append([name, *ev.summary([x[3:6] for x in details if x[0] == name])])
    print(metrics)
    ev.save(
        "detail",
        "版本 题号 状态 首证 全证 完整率 冻结首证 冻结全证 Top5变化 Top5 相关首证 相关全证 相关完整率",
        details,
    )
    ev.save("metrics", "版本 题数 首证命中 全证命中 MRR5 全证MRR5 完整率", metrics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--models", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Enable checks")
    run(args.root, args.dest, Models() if args.models else None)
