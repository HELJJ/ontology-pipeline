"""Read three pinned pass archives. Run against either checkout via PYTHONPATH."""

import argparse
import json
from pathlib import Path
from statistics import median

from src.step1_ingest.path_b_rag.chunker import SectionChunker
from src.step1_ingest.path_b_rag.contracts import load_chunks
from src.step1_ingest.path_b_rag.retrieval.provenance import (
    MiddleJsonArchiveCache,
    assemble_citation,
)

TRIAL = {
    0: ("4b9558d8", "超长隧洞钻爆法快速开挖施工关键技术研究"),
    2: ("c4d032c8", "矿用炮孔钻机 安全要求"),
    6: ("7b181bb8", "广西崇左盛天舜兴矿业有限公司 “11·14”较大爆破事故案例"),
}


def metrics(chunks):
    lengths = [len(c.text) for c in chunks]
    units = {u.id: u for c in chunks for u in c.units}
    sources = [s for u in units.values() for s in u.sources]
    repeats = [u for c in chunks for u in c.units]
    return {
        "units": len(units),
        "chunks": len(lengths),
        "median": median(lengths),
        "lt50": sum(x < 50 for x in lengths),
        "lt100": sum(x < 100 for x in lengths),
        "overlap": len(repeats) - len(units),
        "overlap_chars": sum(len(u.text) for u in repeats)
        - sum(len(u.text) for u in units.values()),
        "gaps": sorted(
            {
                (a.order, b.order)
                for c in chunks
                for a, b in zip(c.units, c.units[1:])
                if b.order > a.order + 1
            }
        ),
        "titles": sum(bool(getattr(c, "document_title", "")) for c in chunks),
        "tables": sum(u.role == "table" for u in units.values()),
        "bbox": len(sources),
        "formulas": sum(len(s.formulas) for s in sources),
    }


def run(root, output):
    plan = json.loads((root / "plan.json").read_bytes())
    cache = MiddleJsonArchiveCache(root / "m3")
    all_chunks = []
    for index, (prefix, title) in TRIAL.items():
        key = plan[index]
        assert key.startswith(prefix)
        directory = root / "v2/m6" / key
        report = root / "v2/m7" / key / "quality_report.json"
        doc = load_chunks(directory, report)
        packer = SectionChunker()
        chunks = packer.chunk(doc)
        packer.audit(doc, chunks)
        artifact = json.loads((directory / "semantic_units.json").read_bytes())
        structured = json.loads((directory / "structured.json").read_bytes())
        released = json.loads(report.read_bytes())["gate"]["purposes"]["rag"][
            "released"
        ]
        by_id = {u["id"]: u for u in artifact["units"]}
        assert list(dict.fromkeys(u.id for c in chunks for u in c.units)) == released
        titles = {
            f"/pages/{s['evidence']['page_idx']}/blocks/{s['evidence']['block_idx']}": s[
                "title"
            ].strip()
            for s in structured["sections"]
        }
        raw = json.loads((root / "m3" / key / "raw/middle_json.json").read_bytes())
        pointers = {k for c in doc for k in c.units[0].section_path}
        for pointer in pointers:
            _, _, page, _, block = pointer.split("/")
            fragments = raw["pages"][int(page)]["blocks"][int(block)]["content"]
            text = "".join(f["content"] for f in fragments)
            # M6 adds inline math delimiters and normalizes surrounding spaces.
            assert "".join(text.split()) == "".join(
                titles[pointer].replace("$", "").split()
            )
        print("verified section pointers", len(pointers))
        for c in chunks:
            assert (
                c.document_sha256 == key
                and assemble_citation(c, archive_cache=cache).middle_json_verified
            )
            assert c.text == "\n".join(by_id[u.id]["text"] for u in c.units)
            for u in c.units:
                assert u.model_dump(mode="json") == by_id[u.id]
            if hasattr(c, "export"):
                row = c.export()
                assert c.document_title == title and c.embed_text.endswith(c.text)
                for ctx, u in zip(c.contexts, c.units, strict=True):
                    assert " ".join(titles[k] for k in ctx.document_blocks) == title
                    assert ctx.section_titles == tuple(
                        titles[k] for k in u.section_path
                    )
                    assert all(ctx.section_titles)
            else:
                row = dict(c.model_dump(mode="json"), chunk_id=c.chunk_id, text=c.text)
            if output:
                print(json.dumps(row, ensure_ascii=False), file=output)
        print(prefix, metrics(chunks))
        all_chunks.extend(chunks)
    totals = metrics(all_chunks)
    assert (totals["units"], totals["bbox"], totals["tables"], totals["formulas"]) == (
        156,
        304,
        4,
        37,
    )
    print("total", totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    if args.export:
        with args.export.open("x", encoding="utf-8") as output:
            run(args.root, output)
    else:
        run(args.root, None)
