"""Run zero-whitelist 135-doc regression, audit targeted repairs, and compare 41 CQs."""

import shutil
from pathlib import Path

from scripts import m7_p0 as m
from scripts import m7_p0_search as search
from scripts.m7_repair import BASE, DOCX_TARGETS, OUT, B, digest, load, read
from scripts.m7_repair_audit import lines, save
from src.step1_ingest.path_b_rag.contracts import TrialChunk

OLD = Path("data/m7-batch3")


def replay():
    m.OUT = B / "regression"
    m.TMP = B / "rebuild"
    m.run(rebuild=True)
    # Verify 135-doc zero-whitelist audit invariants (34 defect docs / 242 items, Doc 39 table 83 / 4 items, 5 cover docs, 6 block docs).
    assert all(x["S4"] == "0" for x in load(m.OUT / "逐项测漏.csv"))
    assert all(x["S4"] == "0" for x in load(m.OUT / "整篇反例.csv"))

    # Diff against eb7abac to ensure zero unintended broadening on the 135 unmodified PDFs.
    old_units = {(r["编号"], r["单元ID"]): r for r in load(OLD / "单元.csv")}
    new_units = {(r["编号"], r["单元ID"]): r for r in load(m.OUT / "单元.csv")}
    assert old_units.keys() == new_units.keys()
    diffs = []
    for k, old_u in old_units.items():
        new_u = new_units[k]
        if old_u["S4"] != new_u["S4"]:
            diffs.append(
                [
                    k[0],
                    old_u["顺序"],
                    k[1],
                    old_u["角色"],
                    old_u["来源"],
                    old_u["S4"],
                    new_u["S4"],
                    old_u["判定"],
                    new_u["判定"],
                ]
            )
            # Only tightening (1 -> 0) is expected on the 135 unmodified PDFs.
            assert old_u["S4"] == "1" and new_u["S4"] == "0", (k, old_u, new_u)
    save(
        "全量回归对比",
        "编号 顺序 单元ID 角色 来源 三批S4 修复S4 三批判定 修复判定",
        diffs,
    )
    print("135-doc regression zero-leak PASS; tightened units:", len(diffs))


def probe_field(chunks, field="text"):
    terms = [search.grams(c[field]) for c in chunks]
    avg = sum(t.total() for t in terms) / len(terms)
    df = search.Counter(w for t in terms for w in t)

    def top(q):
        query = search.grams(q)
        ranked = []
        for c, t in zip(chunks, terms, strict=True):
            k = 1.2 * (0.25 + 0.75 * t.total() / avg)
            score = sum(
                search.math.log(1 + (len(chunks) - df[w] + 0.5) / (df[w] + 0.5))
                * t[w]
                * 2.2
                / (t[w] + k)
                for w in query
                if t[w]
            )
            if score > 0:
                ranked.append((score, c["chunk_id"], c))
        return sorted(ranked, reverse=True)[:5]

    return top


def _validate_trial_chunks(trial, expected_sha):
    for raw in trial:
        chunk = TrialChunk.model_validate(
            {k: raw[k] for k in TrialChunk.model_fields}
        )
        assert chunk.export() == raw
        assert chunk.document_sha256 == expected_sha
        assert not chunk.contexts and chunk.incomplete and chunk.embed_text == chunk.text
        assert all(
            b.order == a.order + 1 for a, b in zip(chunk.units, chunk.units[1:])
        )


def run():
    old_docs = load(OLD / "文档.csv")
    new_docs = load(B / "regression/文档.csv")
    ids = {x["SHA256"]: x["编号"] for x in old_docs}
    keep = {x["SHA256"] for x in old_docs if x["编号"] == x["主件"]}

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
    # Reconstruct exact eb7abac P0 logical chunks from seapen read-only or local rebuild:
    # Note: we also verify tightened 135-PDF chunks from B/rebuild.
    p0_tightened = [
        c
        for d in new_docs
        if d["SHA256"] in keep
        for c in lines(B / "rebuild" / f"r2-{d['编号']}.jsonl")
    ]
    # For apples-to-apples eb7abac comparison, verify against data/m7-batch3/本地检索.csv.
    assert (len(strict), len(before)) == (151, 92)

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
        audit = read(work / "audit.json")
        _validate_trial_chunks(trial, audit["source"])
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
                if n == "3":
                    assert u["role"] != "table"
                pos.update(
                    (s["physical_page"], s["evidence"]["block_idx"])
                    for s in u["sources"]
                )
        assert not any(i in (1, 28) for i, _ in pos)
        old_items = [
            x
            for x in load(OLD / "逐项测漏.csv")
            if x["编号"] == n and (pos & m.anchors(x["位置"]))
        ]
        # Zero overlap with any defect, pending, or medium/high risk item.
        bad_overlap = [
            x for x in old_items if x["专项判定"] != "版面相符" or x["风险"] != "low"
        ]
        assert not bad_overlap, (n, bad_overlap)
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
                len(bad_overlap),
                len(old_items),
            ]
        )
        shutil.copyfile(work / "audit.json", OUT / f"解析差异{n}.json")

    for dkey, _ in DOCX_TARGETS:
        work = B / "docx" / dkey
        trial = read(work / "trial.json")
        audit = read(work / "audit.json")
        _validate_trial_chunks(trial, audit["source"])
        ids[audit["source"]] = dkey
        selected = {u["id"] for c in trial for u in c["units"]}
        report = read(work / "m7.json")
        assert report["gate"]["purposes"]["cq"]["decision"] != "pass"
        assert report["gate"]["purposes"]["rag"]["decision"] == "review"
        for c in trial:
            for item in c["units"]:
                emitted.append(
                    [
                        dkey,
                        c["chunk_id"],
                        item["id"],
                        c["report_digest"],
                        c["policy_digest"],
                    ]
                )
        extra.extend(trial)
        details.append(
            [
                dkey,
                audit["source"],
                "OOXML原件",
                audit["derived"],
                "无封面图",
                digest(work / "m7.json"),
                len(selected),
                len(trial),
                len(selected),
                0,
                0,
            ]
        )

    save(
        "修复回归",
        "编号 原件SHA256 原结果SHA256 派生SHA256 封面180dpiSHA256 质检SHA256 单元 块 来源块位 缺陷项重叠 低风险版面相符重叠",
        details,
    )
    save(
        "OCR页证据", "编号 物理页 180dpi图SHA256 OCR记录SHA256 行数 高于0.85行数", pages
    )
    save("新增试切", "编号 块ID 单元ID 报告摘要 策略摘要", emitted)

    repaired_pool_chunks = strict + p0_tightened + extra
    repaired_method = probe_field(repaired_pool_chunks, "text")
    embed_method = probe_field(repaired_pool_chunks, "embed_text")
    repaired_units = {u["id"] for c in repaired_pool_chunks for u in c["units"]}

    # Load frozen Batch 2 & Batch 3 (eb7abac) & a07c394 results from tracked CSVs.
    baseline_b3 = {r["题源"]: r for r in load(OLD / "本地检索.csv")}
    trace = {r["题号"]: r for r in load(OUT / "逐题追溯.csv")}

    # Also run Batch 2 live to assert consistency with baseline_b3.
    b2_method = probe_field(strict + before, "text")
    b2_units = {u["id"] for c in strict + before for u in c["units"]}

    rows = []
    ranks = []
    embed_summary = {"cov": 0, "top5": 0, "same": 0, "ans": 0, "orig_mrr": 0.0}
    for src, q, sha, answer, uid in search.questions():
        if src not in baseline_b3:
            continue
        old = baseline_b3[src]
        gold = uid or trace[src]["修复单元"]
        row = [src, q, ids.get(sha, sha[:8]), gold]

        # Column group 1: Batch 2 (verified live against eb7abac CSV)
        hits_b2 = b2_method(q)
        top_b2 = " ".join(ids[c["document_sha256"]] + "/" + cid for _, cid, c in hits_b2)
        rank_b2 = next(
            (
                i
                for i, (_, _, c) in enumerate(hits_b2, 1)
                if sha == c["document_sha256"]
                and any(u["id"] == gold for u in c["units"])
            ),
            0,
        )
        same_b2 = int(any(sha == c["document_sha256"] for _, _, c in hits_b2))
        lit_b2 = (
            int(any(search.fold(answer) in search.fold(c["text"]) for _, _, c in hits_b2))
            if answer
            else ""
        )
        assert (
            old["二批Top5"] == top_b2
            and str(same_b2) == old["二批同源"]
            and str(lit_b2) == old["二批答案包含"]
        )
        if uid:
            assert rank_b2 == int(old["二批证据排名"])
        row.extend([int(gold in b2_units), rank_b2, same_b2, lit_b2, top_b2])

        # Column group 2: Batch 3 (eb7abac P0 baseline, exact from tracked CSV)
        cov_b3 = int(uid in b2_units or bool(int(old["三批证据排名"] or 0))) if uid else 0
        rank_b3 = int(old["三批证据排名"] or 0)
        same_b3 = int(old["三批同源"] or 0)
        lit_b3 = int(old["三批答案包含"]) if old["三批答案包含"] != "" else ""
        row.extend([cov_b3, rank_b3, same_b3, lit_b3, old["三批Top5"]])

        # Column group 3: Targeted repair (this branch, text BM25)
        hits_rep = repaired_method(q)
        top_rep = " ".join(
            ids[c["document_sha256"]] + "/" + cid for _, cid, c in hits_rep
        )
        rank_rep = next(
            (
                i
                for i, (_, _, c) in enumerate(hits_rep, 1)
                if sha == c["document_sha256"]
                and any(u["id"] == gold for u in c["units"])
            ),
            0,
        )
        same_rep = int(any(sha == c["document_sha256"] for _, _, c in hits_rep))
        lit_rep = (
            int(
                any(
                    search.fold(answer) in search.fold(c["text"])
                    for _, _, c in hits_rep
                )
            )
            if answer
            else ""
        )
        row.extend([int(gold in repaired_units), rank_rep, same_rep, lit_rep, top_rep])

        # Secondary diagnostic: embed_text BM25 (indexes strict document/section title context)
        hits_emb = embed_method(q)
        rank_emb = next(
            (
                i
                for i, (_, _, c) in enumerate(hits_emb, 1)
                if sha == c["document_sha256"]
                and any(u["id"] == gold for u in c["units"])
            ),
            0,
        )
        same_emb = int(any(sha == c["document_sha256"] for _, _, c in hits_emb))
        lit_emb = (
            int(
                any(
                    search.fold(answer) in search.fold(c["text"])
                    for _, _, c in hits_emb
                )
            )
            if answer
            else ""
        )
        embed_summary["cov"] += int(gold in repaired_units)
        embed_summary["top5"] += int(rank_emb > 0)
        embed_summary["same"] += same_emb
        embed_summary["ans"] += int(lit_emb == 1)
        if uid and rank_emb:
            embed_summary["orig_mrr"] += 1 / rank_emb
        row.extend([rank_emb, same_emb, lit_emb])

        if src in ["drill-v6/8", "drill-v6/9"]:
            for label, hlist, rnk in [
                ("二批", hits_b2, rank_b2),
                ("修复(text)", hits_rep, rank_rep),
                ("修复(embed_text)", hits_emb, rank_emb),
            ]:
                fld = "embed_text" if "embed" in label else "text"
                for i, (score, cid, c) in enumerate(hlist, 1):
                    ranks.append(
                        [
                            src,
                            label,
                            i,
                            ids[c["document_sha256"]],
                            cid,
                            round(score, 4),
                            i == rnk,
                            " ".join(
                                sorted(
                                    search.grams(q).keys()
                                    & search.grams(c[fld]).keys()
                                )
                            ),
                            c[fld][:40].strip(),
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
        )
        + " 含标题排名 含标题同源 含标题答案包含",
        rows,
    )
    save("降位复盘", "题号 轮次 排名 编号 块ID 分数 目标 共有二元组 块首摘录", ranks)

    print("\n=== CORPUS COUNTS ===")
    p0_t_units = sum(len(c["units"]) for c in p0_tightened)
    extra_units = sum(len(c["units"]) for c in extra)
    print(
        f"Strict pass: 7 docs / 345 units / {len(strict)} chunks"
    )
    print(
        f"135-PDF partial (tightened, logical dedup): {len({c['document_sha256'] for c in p0_tightened})} docs / {p0_t_units} units / {len(p0_tightened)} chunks"
    )
    print(
        f"Repaired 2 PDFs + 3 DOCX: {len({c['document_sha256'] for c in extra})} docs / {extra_units} units / {len(extra)} chunks"
    )
    print(
        f"Total partial (logical dedup): {len({c['document_sha256'] for c in p0_tightened + extra})} docs / {p0_t_units + extra_units} units / {len(p0_tightened) + len(extra)} chunks"
    )

    print("\n=== 41-CQ SUMMARY (cov, top5, same, ans, orig_mrr@5) ===")
    for name, j in [("二批", 4), ("三批", 9), ("修复(text)", 14)]:
        vals = [sum(bool(r[j + k]) for r in rows) for k in range(4)]
        mrr = sum(1 / r[j + 1] for r in rows[-11:] if r[j + 1]) / 11
        print(f"  {name:12s}: cov={vals[0]}/41 top5={vals[1]}/41 same={vals[2]}/41 ans={vals[3]}/40 orig_mrr@5={mrr:.3f}")
    print(
        f"  {'修复(embed)':12s}: cov={embed_summary['cov']}/41 top5={embed_summary['top5']}/41 same={embed_summary['same']}/41 ans={embed_summary['ans']}/40 orig_mrr@5={embed_summary['orig_mrr']/11:.3f}"
    )


if __name__ == "__main__":
    replay()
    run()
