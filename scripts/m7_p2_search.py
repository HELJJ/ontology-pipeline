"""Local lexical probe comparing Batch 2, P0, P1, and P2 R2 chunks on the 41 real questions."""

import csv
import json
from pathlib import Path

from scripts.m7_inventory import read
from scripts.m7_p0_search import probe, questions
from src.step1_ingest.path_b_rag.chunker import SectionChunker
from src.step1_ingest.path_b_rag.contracts import load_chunks
from src.step1_ingest.processing.partial_gate import fold

BASE = Path("data/m7-batch2")
P0_DIR = Path("data/m7-batch3")
P1_DIR = Path("data/m7-batch3/p1")
OUT = Path("data/m7-batch3/p2")
TMP_P2 = Path("data/m7-batch3-sandbox/p2")
REPLAY = Path("data/m7-batch2-sandbox/replay")


def load(path: Path):
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def save(name: str, fields: str, items):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields.split())
        w.writerows(items)


def _reconstruct_chunks(
    manifest_csv: Path,
    rows_by_id: dict,
    keep_ids: set[str],
    id_col: str = "切块ID",
    units_col: str = "单元序列",
    by_order: bool = False,
):
    by_doc: dict[str, list[dict]] = {}
    for row in load(manifest_csv):
        n = row["编号"]
        if n not in keep_ids:
            continue
        by_doc.setdefault(n, []).append(row)
    result = []
    for n, c_rows in by_doc.items():
        r = rows_by_id[n]
        sha = r["SHA256"]
        a = read(Path(r["归档根"]) / "v2/m6" / sha / "semantic_units.json")
        umap = {str(u["order"]) if by_order else u["id"]: u for u in a["units"]}
        for cr in c_rows:
            keys = cr[units_col].split()
            us = [umap[k] for k in keys]
            result.append(
                {
                    "chunk_id": cr[id_col],
                    "document_sha256": sha,
                    "units": us,
                    "text": "\n".join(u["text"] for u in us),
                }
            )
    return result


def run():
    base_rows = load(BASE / "基线索引.csv")
    rows_by_id = {r["编号"]: r for r in base_rows}
    docs = load(OUT / "文档.csv")
    ids = {x["SHA256"]: x["编号"] for x in docs}
    keep_ids = {x["编号"] for x in docs if x["编号"] == x["主件"]}
    keep_shas = {x["SHA256"] for x in docs if x["编号"] == x["主件"]}

    strict = []
    packer = SectionChunker(overlap_chars=0)
    for r in base_rows:
        if r["最终"] != "pass":
            continue
        root = Path(r["归档根"])
        sha = r["SHA256"]
        doc = load_chunks(
            root / "v2/m6" / sha,
            REPLAY / (r["编号"] + ".json"),
            doc_dir=root / "m3" / sha,
        )
        cs = packer.chunk(doc)
        packer.audit(doc, cs)
        strict.extend(c.export() for c in cs)
    assert sum(len(c["units"]) for c in strict) == 345 and len(strict) == 151

    b2_chunks = _reconstruct_chunks(
        BASE / "切块清单.csv", rows_by_id, keep_ids, units_col="来源顺序", by_order=True
    )
    p0_chunks = _reconstruct_chunks(P0_DIR / "切块.csv", rows_by_id, keep_ids)
    p1_chunks = _reconstruct_chunks(P1_DIR / "切块.csv", rows_by_id, keep_ids)
    p2_chunks = [
        json.loads(line)
        for d in docs
        if d["SHA256"] in keep_shas
        for line in (TMP_P2 / f"r2-{d['编号']}.jsonl")
        .read_text(encoding="utf8")
        .splitlines()
    ]
    assert len(b2_chunks) == 92 and len(p0_chunks) == 343 and len(p1_chunks) == 709
    print(
        f"Logical corpus chunks (strict=151): B2={len(b2_chunks)}, P0={len(p0_chunks)}, P1={len(p1_chunks)}, P2={len(p2_chunks)}"
    )

    methods = [
        probe(strict + b2_chunks),
        probe(strict + p0_chunks),
        probe(strict + p1_chunks),
        probe(strict + p2_chunks),
    ]
    seen = set()
    result = []
    for src, q, sha, answer, unit_id in questions():
        if q in seen:
            continue
        seen.add(q)
        row = [src, q, ids.get(sha, "库外" if sha else "未绑定"), unit_id]
        for method in methods:
            hits = method(q)
            row.extend(
                [
                    " ".join(
                        ids[c["document_sha256"]] + "/" + cid for _, cid, c in hits
                    ),
                    next(
                        (
                            i
                            for i, (_, _, c) in enumerate(hits, 1)
                            if any(u["id"] == unit_id for u in c["units"])
                        ),
                        0,
                    )
                    if unit_id
                    else "",
                    round(hits[0][0], 3) if hits else 0,
                    int(any(sha == c["document_sha256"] for _, _, c in hits))
                    if sha
                    else "",
                    int(any(fold(answer) in fold(c["text"]) for _, _, c in hits))
                    if isinstance(answer, str) and answer
                    else "",
                ]
            )
        result.append(row)

    assert len(result) == 41
    save(
        "本地检索",
        "题源 问题 来源编号 证据ID "
        "二批Top5 二批证据排名 二批首分 二批同源 二批答案包含 "
        "P0Top5 P0证据排名 P0首分 P0同源 P0答案包含 "
        "P1Top5 P1证据排名 P1首分 P1同源 P1答案包含 "
        "P2Top5 P2证据排名 P2首分 P2同源 P2答案包含",
        result,
    )

    for name, offset in [("二批", 4), ("P0", 9), ("P1", 14), ("P2", 19)]:
        ev_ranks = [r[offset + 1] for r in result if r[3]]
        top5_hit = sum(rk > 0 for rk in ev_ranks)
        mrr = sum(1 / rk for rk in ev_ranks if rk > 0) / len(ev_ranks)
        same_doc = sum(r[offset + 3] for r in result if r[offset + 3] != "")
        ans_hit = sum(r[offset + 4] for r in result if r[offset + 4] != "")
        print(
            f"  {name}: ev_Top5={top5_hit}/{len(ev_ranks)}, MRR@5={mrr:.3f}, "
            f"same_doc={same_doc}/41, literal_ans={ans_hit}/40"
        )
    p1_top1_changes = sum(
        (r[14].split()[0] if r[14] else "") != (r[19].split()[0] if r[19] else "")
        for r in result
    )
    print(f"Top-1 chunk changed (P1 -> P2): {p1_top1_changes}/41")
    for r in result:
        if r[3] and r[15] != r[20]:
            print(
                f"  Gold rank change: {r[0]} ({r[2]}): B2={r[5]}, P0={r[10]}, P1={r[15]}, P2={r[20]}"
            )


if __name__ == "__main__":
    run()
