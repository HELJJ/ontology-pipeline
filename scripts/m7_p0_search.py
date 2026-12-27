"""Local lexical probe of incremental R2 chunks, without indexing or network access."""

import json
import math
import re
from collections import Counter
from pathlib import Path

from scripts.m7_p0 import BASE, OUT, TMP, load, read, save
from src.step1_ingest.path_b_rag.chunker import SectionChunker
from src.step1_ingest.path_b_rag.contracts import load_chunks
from src.step1_ingest.processing.partial_gate import fold


def grams(text):
    return Counter(
        term[i : i + 2]
        for term in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]+", fold(text).lower())
        for i in range(len(term) - 1)
    )


def probe(chunks):
    terms = [grams(c["text"]) for c in chunks]
    avg = sum(t.total() for t in terms) / len(terms)
    df = Counter(w for t in terms for w in t)

    def top(q):
        query = grams(q)
        ranked = []
        for c, t in zip(chunks, terms, strict=True):
            k = 1.2 * (0.25 + 0.75 * t.total() / avg)
            score = sum(
                math.log(1 + (len(chunks) - df[w] + 0.5) / (df[w] + 0.5))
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


def questions():
    for name in ["evidence", "evidence_five"]:
        root = Path("../pearlside/runs/evidence_pipeline") / name
        sources = {x["doc"]: x["document_id"] for x in read(root / "documents.json")}
        for item in read(root / "cqs.json")["cqs"]:
            yield (
                name + "/" + item["cq_id"],
                item["question"],
                sources[item["doc"]],
                item["expected_answer"],
                "",
            )
    root = Path("../feat-ontology-integration/data/o9")
    draft = read(next((root / "drill-v6/drafts").glob("*/cq.json")))
    for i, item in enumerate(read(root / "drill-v6/formal-queries.json")):
        (index,) = draft["details"][item["query"]["cq_id"]]
        ref = draft["sources"][index]
        yield (
            "drill-v6/" + str(i + 1),
            item["question"],
            ref["release"]["document_sha256"],
            item["answer"],
            ref["unit_id"],
        )
    for item in read(next((root / "v1").glob("*/questions.json")))["items"]:
        yield (
            item["id"],
            item["question"],
            item["evidence"][0]["release"]["document_sha256"],
            "",
            item["evidence"][0]["unit_id"],
        )


def run():
    docs = load(OUT / "文档.csv")
    ids = {x["SHA256"]: x["编号"] for x in docs}
    keep = {x["SHA256"] for x in docs if x["编号"] == x["主件"]}
    before = [
        c
        for c in read(Path("data/m7-batch2-sandbox/local-partial.json"))
        if c["document_sha256"] in keep
    ]
    after = [
        json.loads(line)
        for d in docs
        if d["SHA256"] in keep
        for line in (TMP / f"r2-{d['编号']}.jsonl")
        .read_text(encoding="utf8")
        .splitlines()
    ]
    strict = []
    packer = SectionChunker(overlap_chars=0)
    for r in load(BASE / "基线索引.csv"):
        if r["最终"] != "pass":
            continue
        root = Path(r["归档根"])
        sha = r["SHA256"]
        doc = load_chunks(
            root / "v2/m6" / sha,
            TMP / "replay" / (r["编号"] + ".json"),
            doc_dir=root / "m3" / sha,
        )
        cs = packer.chunk(doc)
        packer.audit(doc, cs)
        strict.extend(c.export() for c in cs)
    assert sum(len(c["units"]) for c in strict) == 345
    save(
        "固定严格对照",
        "编号 切块ID 单元序列",
        [
            [
                ids[c["document_sha256"]],
                c["chunk_id"],
                " ".join(u["id"] for u in c["units"]),
            ]
            for c in strict
        ],
    )
    methods = [probe(strict + before), probe(strict + after)]
    print("Logical chunks", len(before), len(after))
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
                        ids[c["document_sha256"]] + "/" + uid for _, uid, c in hits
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
    print(len(result), Counter(x[2] for x in result))
    save(
        "本地检索",
        "题源 问题 来源编号 证据ID 二批Top5 二批证据排名 二批首分 二批同源 二批答案包含 三批Top5 三批证据排名 三批首分 三批同源 三批答案包含",
        result,
    )


if __name__ == "__main__":
    run()
