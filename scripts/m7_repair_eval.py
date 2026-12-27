"""Repeat P0 selection independently of labels, then audit and compare retrieval."""

import shutil
from pathlib import Path

from scripts import m7_p0 as m
from scripts import m7_p0_search as search
from scripts.m7_repair import BASE, OUT, B, digest, load, read
from scripts.m7_repair_audit import lines, save

OLD = Path("data/m7-batch3")


def replay():
    m.OUT = B / "regression"
    m.TMP = B / "rebuild"
    m.run()
    for f in m.OUT.glob("*.csv"):
        assert load(f) == load(OLD / f.name), f
    search.OUT = m.OUT
    search.TMP = m.TMP
    search.run()
    for name in ["本地检索.csv", "固定严格对照.csv"]:
        assert load(m.OUT / name) == load(OLD / name)


def run():
    docs = load(OLD / "文档.csv")
    ids = {x["SHA256"]: x["编号"] for x in docs}
    keep = {x["SHA256"] for x in docs if x["编号"] == x["主件"]}
    strict = []
    packer = search.SectionChunker(overlap_chars=0)
    for r in load(BASE / "基线索引.csv"):
        if r["最终"] != "pass":
            continue
        root = Path(r["归档根"])
        sha = r["SHA256"]
        doc = search.load_chunks(
            root / "v2/m6" / sha,
            B / "rebuild/replay" / (r["编号"] + ".json"),
            doc_dir=root / "m3" / sha,
        )
        cs = packer.chunk(doc)
        packer.audit(doc, cs)
        strict.extend(c.export() for c in cs)
    before = [
        c
        for c in read(Path("data/m7-batch2-sandbox/local-partial.json"))
        if c["document_sha256"] in keep
    ]
    p0 = [
        c
        for d in docs
        if d["SHA256"] in keep
        for c in lines(B / "rebuild" / f"r2-{d['编号']}.jsonl")
    ]
    assert (len(strict), len(before), len(p0)) == (151, 92, 343)
    extra = []
    details = []
    pages = []
    emitted = []
    for n in ["3", "41"]:
        work = B / n
        for path in sorted(work.glob("*.json")):
            if path.stem.isdigit():
                item = read(path)
                pages.append(
                    [
                        n,
                        path.stem,
                        item["image"],
                        digest(path),
                        len(item["lines"]),
                        sum(t[2] > 0.85 for t in item["lines"]),
                    ]
                )
        trial = read(work / "trial.json")
        for c in trial:
            for item in c["units"]:
                emitted.append(
                    [
                        n,
                        c["chunk_id"],
                        item["id"],
                        c["report_digest"],
                        c["policy_digest"],
                    ]
                )
        extra.extend(trial)
        pos = set()
        selected = {u["id"] for c in trial for u in c["units"]}
        report = read(work / "m7.json")
        a = read(work / "semantic_units.json")
        assert report["gate"]["purposes"]["cq"]["decision"] != "pass"
        for u in a["units"]:
            if u["id"] in selected:
                assert u["role"] != "table"
                pos.update(
                    (s["physical_page"], s["evidence"]["block_idx"])
                    for s in u["sources"]
                )
        assert not any(i in (1, 28) for i, _ in pos)
        assert not any(
            pos & m.anchors(x["位置"])
            for x in load(OLD / "逐项测漏.csv")
            if x["编号"] == n
        )
        audit = read(work / "audit.json")
        details.append(
            [
                n,
                audit["source"],
                audit["parent"],
                audit["derived"],
                audit["cover"],
                digest(work / "m7.json"),
                len(selected),
                len(trial),
                len(pos),
                0,
            ]
        )
        shutil.copyfile(work / "audit.json", OUT / f"解析差异{n}.json")
    save(
        "修复回归",
        "编号 原件SHA256 原结果SHA256 派生SHA256 封面180dpiSHA256 质检SHA256 单元 块 来源块位 旧核查项重叠",
        details,
    )
    save(
        "OCR页证据", "编号 物理页 180dpi图SHA256 OCR记录SHA256 行数 高于0.85行数", pages
    )
    save("新增试切", "编号 块ID 单元ID 报告摘要 策略摘要", emitted)
    data = [strict + before, strict + p0, strict + p0 + extra]
    methods = [search.probe(cs) for cs in data]
    pool = [{u["id"] for c in cs for u in c["units"]} for cs in data]
    baseline = {r["题源"]: r for r in load(OLD / "本地检索.csv")}
    trace = {r["题号"]: r for r in load(OUT / "逐题追溯.csv")}
    rows = []
    ranks = []
    for src, q, sha, answer, uid in search.questions():
        if src not in baseline:
            continue
        gold = uid or trace[src]["修复单元"]
        row = [src, q, ids.get(sha, sha[:8]), gold]
        for j, (method, name) in enumerate(zip(methods, ["二批", "三批", "修复"])):
            hits = method(q)
            top = " ".join(ids[c["document_sha256"]] + "/" + cid for _, cid, c in hits)
            rank = next(
                (
                    i
                    for i, (_, _, c) in enumerate(hits, 1)
                    if sha == c["document_sha256"]
                    and any(u["id"] == gold for u in c["units"])
                ),
                0,
            )
            same = int(any(sha == c["document_sha256"] for _, _, c in hits))
            literal = (
                int(
                    any(
                        search.fold(answer) in search.fold(c["text"])
                        for _, _, c in hits
                    )
                )
                if answer
                else ""
            )
            if j < 2:
                old = baseline[src]
                assert (
                    old[name + "Top5"] == top
                    and str(same) == old[name + "同源"]
                    and str(literal) == old[name + "答案包含"]
                )
                if uid:
                    assert rank == int(old[name + "证据排名"])
            row.extend([int(gold in pool[j]), rank, same, literal, top])
            if src in ["drill-v6/8", "drill-v6/9"]:
                for i, (score, cid, c) in enumerate(hits, 1):
                    ranks.append(
                        [
                            src,
                            name,
                            i,
                            ids[c["document_sha256"]],
                            cid,
                            round(score, 4),
                            i == rank,
                            " ".join(
                                sorted(
                                    search.grams(q).keys()
                                    & search.grams(c["text"]).keys()
                                )
                            ),
                            c["text"][:32].strip(),
                        ]
                    )
        rows.append(row)
    assert len(rows) == 41
    save(
        "复跑41题",
        "题号 问题 来源 目标ID "
        + " ".join(
            n + k
            for n in ["二批", "三批", "修复"]
            for k in ["覆盖", "排名", "同源", "答案包含", "Top5"]
        ),
        rows,
    )
    save("降位复盘", "题号 轮次 排名 编号 块ID 分数 目标 共有二元组 块首摘录", ranks)
    for j in [4, 9, 14]:
        print(
            [sum(bool(r[j + k]) for r in rows) for k in range(4)],
            sum(1 / r[j + 1] for r in rows[-11:] if r[j + 1]) / 11,
        )


if __name__ == "__main__":
    replay()
    run()
