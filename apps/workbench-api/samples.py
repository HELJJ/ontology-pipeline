"""Offline MinerU registry. Benchmark comparisons are optional."""

import json
import logging
import os
import re
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from models import Block, Issue, Location, Page, Summary


def read(path):
    return json.loads(path.read_bytes())


def check(ok):
    if not ok:
        raise ValueError("Inconsistent trial evidence")


def roots():
    if base := os.getenv("WB_TRIALS"):
        path = Path(base)
        return sorted(f.parent for f in path.glob("*/m1.json")) + [path]
    return []


def source_dir(key, digest=None):
    for root in roots():
        if (root / "v2/m7" / key / "quality_report.json").is_file():
            archive = root / "m3" / key
            try:
                if (
                    digest is None
                    or sha256((archive / "result.zip").read_bytes()).hexdigest()
                    == digest
                ):
                    return archive
            except OSError:
                continue
    raise ValueError("Missing M3 archive")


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
    return assemble(
        root / "m3" / key, run, pdf, key, mode, cleaned, log, structured, units, report
    )


def assemble(archive, run, pdf, key, mode, cleaned, log, structured, units, report):
    for obj in (log, cleaned, structured, units, report):
        check(
            obj["document_sha256"] == key
            and obj["result_sha256"] == report["result_sha256"]
        )
    check(
        report["source_verified"]
        and units["cleaner_mode"] == report["gate"]["cleaner_mode"] == mode
    )

    check(
        sha256((archive / "result.zip").read_bytes()).hexdigest()
        == report["result_sha256"]
    )
    with ZipFile(archive / "result.zip") as z:

        def verified(name):
            data = read(archive / "raw" / name)
            check(data == json.loads(z.read(name)))
            return data["pages"]

        raw = verified("structured_content.json")
        middle = verified("middle_json.json")
    check(0 < len(raw) == len(middle) == report["pages"] == len(units["pages"]))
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
    if run:
        try:
            doc = read(run / "docling/output.json")
            check(
                doc["origin"]["filename"] == pdf.name
                and doc["origin"]["mimetype"] == "application/pdf"
                and len(doc["pages"]) == len(pages)
            )
            for name in ("structured_content.json", "middle_json.json"):
                check(read(run / "mineru" / name) == read(archive / "raw" / name))
            extra = list(docling_blocks(doc))
            check(all(1 <= n <= len(pages) for n, _ in extra))
            for n, block in extra:
                pages[n - 1].blocks.append(block)
        except Exception as exc:  # noqa: BLE001 - isolate each offline record
            quarantine("comparison", exc)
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


def quarantine(stage, exc):
    logging.getLogger(__name__).warning("Skipped %s (%s)", stage, type(exc).__name__)


def load(mode="v2"):
    check(mode in ("v2", "legacy"))
    comparisons = {}
    if not os.getenv("WB_TRIALS"):
        return {}
    if bench := os.getenv("WB_BENCH"):
        for run in sorted((Path(bench) / "runs").glob("*")):
            try:
                meta = read(run / "docling/meta.json")
                if (
                    meta["status"]
                    == read(run / "mineru/meta.json")["status"]
                    == "success"
                ):
                    comparisons[meta["file_name"]] = run
            except Exception as exc:  # noqa: BLE001 - isolate each offline record
                quarantine("benchmark", exc)
    docs = {}
    for root, key, pdf in sources():
        base = root / "v2" if mode == "v2" else root
        if key in docs or not (base / "m7" / key / "quality_report.json").is_file():
            continue
        try:
            docs[key] = load_one(root, comparisons.get(pdf.name), pdf, key, mode)
        except Exception as exc:  # noqa: BLE001 - isolate each offline record
            quarantine("document", exc)
    return dict(
        sorted(docs.items(), key=lambda item: str(comparisons.get(item[1][1].name, "")))
    )


def sources():
    for root in roots():
        if not (root / "m1.json").is_file():
            continue
        try:
            entries = read(root / "m1.json")["documents"]
            check(isinstance(entries, list))
        except Exception as exc:  # noqa: BLE001 - isolate each offline record
            quarantine("manifest", exc)
            continue
        for entry in entries:
            try:
                key = entry["sha256"]
                check(re.fullmatch("[0-9a-f]{64}", key))
                if not (root / "m3" / key / "result.zip").is_file():
                    continue
                pdf = next(
                    p
                    for item in entry["sources"]
                    if (p := Path(item["path"])).is_file()
                    and p.suffix.lower() == ".pdf"
                    and sha256(p.read_bytes()).hexdigest() == key
                )
                yield root, key, pdf
            except Exception as exc:  # noqa: BLE001 - isolate each offline record
                quarantine("source", exc)
