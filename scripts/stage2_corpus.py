"""Read-only reconstruction from stage-one manifests. No evaluation inputs here."""

import hashlib
import re
from collections import defaultdict
from pathlib import Path

from scripts import m7_repair as repair
from scripts import m7_replay
from scripts.stage1_eval import BASE, DOCX_TARGETS, LIB, OUT, B, bm, digest, load, read


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def table_replay(src):
    # Only the HTML substitution affects included body text. Verify every
    # derived chunk against the prior digest, never reuse these transient IDs.
    doc = repair.normalize(src)
    audit = read(repair.OUT / "解析差异41.json")
    assert audit["parent"] == doc.result_sha256
    for p, i, edit, *_ in audit["edits"]:
        if edit == "render original HTML":
            block = doc.pages[p - 1].blocks[i]
            (body,) = [f.content for f in block.fragments if f.type == "table_body"]
            block.content = body
    return repair.project(*repair.analyze(repair.clean_with_log(doc, "v2")[0]))["units"]


def context(name, units, headings):
    parts = [Path(name).stem]
    for u in units:
        parts.extend(headings[k] for k in u["section_path"] if k in headings)
        if u["role"] == "table":
            parts.extend(re.findall(r"(?m)^表\s*\d+[^|\n]{0,70}$", u["text"]))
    return "\n".join(dict.fromkeys(parts))


def corpus():
    trial = defaultdict(list)
    anchors = defaultdict(list)
    for x in load(OUT / "试切清单.csv"):
        if x["编号"] == x["主件"]:
            trial[x["编号"]].append(x)
    for x in load(OUT / "fix锚点.csv"):
        anchors[x["编号"]].append(x)
    repair.run_docx()
    m7_replay.CACHE.mkdir(exist_ok=True, parents=True)
    rows = load(BASE / "基线索引.csv") + [
        {"编号": n, "文件名": name, "SHA256": digest(LIB / name), "最终": "docx"}
        for n, name in DOCX_TARGETS
    ]
    chunks = []
    pack = bm.SectionChunker(overlap_chars=0)
    for r in rows:
        n, h, name = r["编号"], r["SHA256"], r["文件名"]
        strict = r["最终"] == "pass"
        if not strict and n not in trial:
            continue
        if n.isdigit():
            root = Path(r["归档根"])
            src = root / "m3" / h
            path = root / "v2/m6" / h
            assert digest(repair.PDF[name]) == h
        else:
            path = B / "docx" / n
        data = read(path / "semantic_units.json")
        assert data["document_sha256"] == h
        units = table_replay(src) if n == "41" else data["units"]
        byid = {u["id"]: u for u in units}
        byorder = {u["order"]: u for u in units}
        headings = {}

        def compact(t):
            return re.sub(r"\s+", "", t)

        if n.isdigit():
            with repair.pymupdf.open(repair.PDF[name]) as pdf:
                pages = {
                    i: compact(pdf[i].get_text())
                    for i in {
                        u["sources"][0]["evidence"]["page_idx"]
                        for u in units
                        if u["role"] == "heading"
                    }
                }
        else:
            paragraphs = repair.ooxml_paragraphs(LIB / name)
        for u in units:
            if u["role"] != "heading" or u["review_reasons"] or len(u["text"]) > 100:
                continue
            e = u["sources"][0]["evidence"]
            if (
                compact(u["text"]) in pages[e["page_idx"]]
                if n.isdigit()
                else u["text"] == paragraphs[e["block_idx"]].strip()
            ):
                headings[u["section"]] = u["text"]
        if strict:
            m7_replay.replay(r)
            doc = bm.load_chunks(path, m7_replay.CACHE / (n + ".json"), doc_dir=src)
            cs = pack.chunk(doc)
            pack.audit(doc, cs)
            records = [
                {
                    "块ID": c.chunk_id,
                    "单元序列": " ".join(u.id for u in c.units),
                    "来源": "严格",
                }
                for c in cs
            ]
        else:
            records = trial[n]
        for j, x in enumerate(records):
            ids = x["单元序列"].split()
            if x["来源"] == "派生":
                a = anchors[n][j]
                us = [byorder[int(k)] for k in a["顺序"].split()]
                assert len(us) == len(ids)
            else:
                us = [byid[k] for k in ids]
            text = "\n".join(u["text"] for u in us)
            if x["来源"] == "派生":
                assert sha(text) == a["文本SHA256"], (n, j)
            prefix = context(name, us, headings)
            chunks.append(
                {
                    "n": n,
                    "name": name,
                    "source": h,
                    "kind": x["来源"],
                    "chunk_id": x["块ID"],
                    "units": [dict(u, id=i) for u, i in zip(us, ids, strict=True)],
                    "text": text,
                    "rich": text + "\n" + prefix,
                    "prefix": prefix,
                }
            )
    assert len(chunks) == len({c["chunk_id"] for c in chunks}) == 1037
    assert sum(c["kind"] == "严格" for c in chunks) == 151
    return chunks
