"""Explicitly bounded, offline adapter for the six paired PDF trials."""

import json
import os
from hashlib import sha256
from pathlib import Path

from models import Block, Issue, Location, Page, Summary


def read(path):
    return json.loads(path.read_bytes())


def check(ok):
    if not ok:
        raise ValueError("Inconsistent trial evidence")


def source_dir(key):
    roots = [
        Path(os.environ["WB_TRIALS"]) / name for name in ("acceptance", "m7-expansion")
    ]
    (root,) = [
        r for r in roots if (r / "v2/m7" / key / "quality_report.json").is_file()
    ]
    return root / "m3" / key


def box(coords):
    if not coords:
        return None
    x, y, r, b = [max(0.0, min(1.0, v)) for v in coords]
    return (x, y, r, b) if x < r and y < b else None


def docling_blocks(doc):
    for group in ("texts", "tables", "pictures"):
        for item in doc[group]:
            for index, prov in enumerate(item["prov"]):
                n = prov["page_no"]
                size = doc["pages"][str(n)]["size"]
                w, h = size["width"], size["height"]
                b = prov["bbox"]
                check(b["coord_origin"] in ("BOTTOMLEFT", "TOPLEFT"))

                def top(v, h=h, b=b):
                    return 1 - v / h if b["coord_origin"] == "BOTTOMLEFT" else v / h

                path = item["self_ref"]
                yield (
                    n,
                    Block(
                        id=f"docling:{path}/prov/{index}",
                        source="docling",
                        path=path,
                        middle_path=None,
                        type=item["label"],
                        content=item.get("text", ""),
                        bbox=box([b["l"] / w, top(b["t"]), b["r"] / w, top(b["b"])]),
                    ),
                )


def load_one(root, run, pdf, key, mode):
    check(pdf.suffix.lower() == ".pdf" and sha256(pdf.read_bytes()).hexdigest() == key)
    base = root / "v2" if mode == "v2" else root
    cleaned = read(base / "m5" / key / "cleaned.json")
    log = read(base / "m5" / key / "cleaning_log.json")
    check(log.get("cleaner_version", "legacy") == mode)
    structured = read(base / "m6" / key / "structured.json")
    units = read(base / "m6" / key / "semantic_units.json")
    report = read(base / "m7" / key / "quality_report.json")
    for obj in (log, cleaned, structured, units, report):
        check(
            obj["document_sha256"] == key
            and obj["result_sha256"] == report["result_sha256"]
        )
    check(
        report["source_verified"]
        and units["cleaner_mode"] == report["gate"]["cleaner_mode"] == mode
    )

    def paired(name):
        data = read(root / "m3" / key / "raw" / name)
        check(data == read(run / "mineru" / name))
        return data["pages"]

    raw = paired("structured_content.json")
    middle = paired("middle_json.json")
    doc = read(run / "docling/output.json")
    check(
        doc["origin"]["filename"] == pdf.name
        and doc["origin"]["mimetype"] == "application/pdf"
    )
    check(
        len(doc["pages"])
        == len(raw)
        == len(middle)
        == report["pages"]
        == len(units["pages"])
    )
    pages = []
    for i, (p, m, c, s, u) in enumerate(
        zip(
            raw,
            middle,
            cleaned["pages"],
            structured["pages"],
            units["pages"],
            strict=True,
        )
    ):
        check(
            i == p["page_idx"] == m["page_idx"] == s["page_idx"] == c["page_idx"]
            and i + 1 == u["physical_page"]
        )
        blocks = []
        for j, (x, y, z, t) in enumerate(
            zip(
                p.get("blocks", []),
                m.get("blocks", []),
                c["blocks"],
                s["blocks"],
                strict=True,
            )
        ):
            path = f"/pages/{i}/blocks/{j}"
            for e in (z["evidence"], t["evidence"]):
                check(
                    e["page_idx"] == i
                    and e["block_idx"] == j
                    and e["index"] == y["index"]
                )
            check(x["bbox"] == y["bbox"])
            blocks.append(
                Block(
                    id=path,
                    path=path,
                    middle_path=path,
                    source="mineru",
                    type=x["type"],
                    content=x["content"],
                    level=x.get("level"),
                    bbox=box(x["bbox"]),
                )
            )
        pages.append(
            Page(
                physical_page=i + 1,
                page_idx=i,
                printed=u["printed"],
                width_pt=s["width_pt"],
                height_pt=s["height_pt"],
                version=0,
                blocks=blocks,
            )
        )
    check(sum(len(p.blocks) for p in pages) == report["blocks"])
    for n, block in docling_blocks(doc):
        check(1 <= n <= len(pages))
        pages[n - 1].blocks.append(block)
    issues = report_issues(report, pages)
    summary = Summary(
        id=key,
        name=pdf.name,
        pages=len(pages),
        version=0,
        review="pending",
        quality=report["status"],
        issue_count=len(issues),
        gate=report["gate"]["purposes"],
        gate_version=0,
        result_sha256=report["result_sha256"],
    )
    return summary, pdf, pages, issues


def report_issues(report, pages):
    issues = []
    for k, item in enumerate(report["issues"]):
        locations = []
        for e in item["evidence"]:
            i, j = e.get("page_idx"), e.get("block_idx")
            path = f"/pages/{i}/blocks/{j}" if None not in (i, j) else None
            if path:
                check(pages[i].blocks[j].id == path)
            locations.append(
                Location(page_idx=i, block_id=path, subpath=e.get("subpath"))
            )
        issues.append(
            Issue(
                id=f"0:{k}",
                locations=locations,
                **{f: item[f] for f in ("severity", "message", "code")},
            )
        )
    return issues


def load(mode="v2"):
    check(mode in ("v2", "legacy"))
    if not os.getenv("WB_TRIALS") and not os.getenv("WB_BENCH"):
        return {}
    trials = Path(os.environ["WB_TRIALS"])
    runs = Path(os.environ["WB_BENCH"]) / "runs"
    pairs = {}
    for name in ("acceptance", "m7-expansion"):
        root = trials / name
        for d in read(root / "m1.json")["documents"]:
            key = d["sha256"]
            if (root / "v2/m7" / key / "quality_report.json").exists():
                pairs[Path(d["sources"][0]["path"]).name] = (
                    root,
                    Path(d["sources"][0]["path"]),
                    key,
                )
    docs = {}
    for n in range(1, 7):
        (run,) = runs.glob(f"S0{n}_*")
        meta = read(run / "docling/meta.json")
        check(
            meta["status"] == "success"
            and read(run / "mineru/meta.json")["status"] == "success"
        )
        root, pdf, key = pairs[meta["file_name"]]
        docs[key] = load_one(root, run, pdf, key, mode)
    return docs
