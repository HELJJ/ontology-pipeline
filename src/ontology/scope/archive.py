"""Read only the four pinned parser results. Never resolve other archives."""

import json
import re
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from ..support.ir.models import DoclingLocator, Evidence, PdfLocator, TableContext

PILOT = json.loads(Path(__file__).with_name("pilot.json").read_bytes())
FACT = {"工序说明": "process_source", "案例汇编": "case_pending_verification"}


def flatten(x):
    if isinstance(x, str):
        return x
    if isinstance(x, list):
        return "".join(map(flatten, x))
    return flatten(x.get("content", ""))


def table_context(text, following):
    rows = re.findall(r"<tr\b.*?</tr>", text, re.DOTALL)
    depth = max([1] + [int(x) for x in re.findall(r'rowspan="(\d+)"', rows[0])])
    caption = text.split("<table")[0]
    return TableContext(
        headers=tuple(rows[:depth]),
        caption=caption,
        notes=(following,) if re.match("注[:：]", following) else (),
        is_continued="（续）" in caption,
        no_th_only_td=not re.search(r"<th\b", text),
    )


def repair_outline(units):
    """Recover adjacent numbered list headings within a stale sibling path."""
    stale = None
    for i, (text, loc, kind, path) in enumerate(units):
        if stale != path:
            stale = path
            current = path
        sibling = re.match(r"^(\d+(?:\.\d+)*\.)(\d+)\s+", current[-1])
        title = re.fullmatch(r"(\d+(?:\.\d+)*\.)(\d+)\s+[^。；，:：]{2,64}[:：]", text)
        if (
            kind == "paragraph"
            and title
            and sibling
            and title[1] == sibling[1]
            and int(title[2]) == int(sibling[2]) + 1
            and i + 1 < len(units)
            and units[i + 1][2] == "list"
            and units[i + 1][3] == path
        ):
            current = [*path[:-1], text]
            kind = "heading"
        yield text, loc, kind, current


def read_archive(cache, audit, storage=Path("C:/OntologyWorkbench/wb-upload")):
    layout = Path(__file__).with_name("locations.json").read_bytes()
    if (
        sha256(layout.replace(b"\r\n", b"\n")).hexdigest()
        != "1417f923bd133f42a058e375c38b5e0fb676539020ee12142462786dbaea9f8a"
    ):
        raise ValueError("locator digest mismatch")
    locations = json.loads(layout)
    if set(locations) != {d["document_id"] for d in PILOT}:
        raise ValueError("unexpected document")
    records, stats = [], {}
    for d in PILOT:
        sha = d["document_id"]
        pdf = d["parser"] == "MinerU"
        root = storage if pdf else cache.parent / "raw"
        relative = (
            (
                Path("trials/m7-expansion/m3")
                if d["version"] == 5
                else Path("storage/results") / d["result_sha256"]
            )
            / sha
            / "result.zip"
            if pdf
            else Path(sha + ".json")
        )
        path = root.resolve() / relative
        if path.resolve() != path or len(locations[sha]) != d["count"]:
            raise ValueError("unexpected input path or count")
        raw = path.read_bytes()
        audit.append(
            {
                "document_sha256": sha,
                "path": str(path),
                "sha256": sha256(raw).hexdigest(),
            }
        )
        if sha256(raw).hexdigest() != d["result_sha256"]:
            raise ValueError("parser digest mismatch")
        if pdf:
            with ZipFile(BytesIO(raw)) as archive:
                pages = json.loads(archive.read("middle_json.json"))["pages"]
            blocks = [b for p in pages for b in p.get("blocks", [])]
            stats[sha] = {
                k: sum(b.get("type") == k for b in blocks)
                for k in ("image", "equation")
            }
        else:
            content = json.loads(raw)["document"]["json_content"]
            nodes = {x["self_ref"]: x for x in content["texts"]}
            stats[sha] = {
                "image": len(content.get("pictures", [])),
                "equation": sum(n["label"] == "formula" for n in nodes.values()),
            }
        units = []
        for ref, kind, section in locations[sha]:
            if pdf:
                p, b = map(int, re.findall(r"\d+", ref))
                node = pages[p]["blocks"][b]
                text = flatten(node).strip()
                loc = PdfLocator(
                    physical_page=p + 1,
                    page_idx=p,
                    block_idx=b,
                    block_path=ref,
                    bbox=tuple(node["bbox"]),
                )
            else:
                node = nodes[ref]
                text = node["text"].strip()
                loc = DoclingLocator(self_ref=ref, prov=tuple(node["prov"]))
            units.append((text, loc, kind, section))
        if pdf:
            units = list(repair_outline(units))
        for i, (text, loc, kind, section) in enumerate(units):
            following = units[i + 1][0] if i + 1 < len(units) else ""
            records.append(
                Evidence(
                    document_sha256=sha,
                    result_sha256=d["result_sha256"],
                    parser=d["parser"].lower(),
                    m7_status=d["M7"] or "UNCHECKED",
                    release_version=d.get("version"),
                    waiver_ref="O2 §7.1 trial_only (no release)"
                    if d["M7"] == "FAILED"
                    else None,
                    unit_id=f"{sha[:8]}-{i + 1:03}",
                    unit_kind=kind,
                    section_path=tuple(section),
                    locator=loc,
                    source_text=text,
                    quote=text,
                    span=(0, len(text)),
                    fact_status=FACT.get(d["genre"], "normative_source"),
                    table_context=table_context(text, following)
                    if kind == "table"
                    else None,
                )
            )
    return records, stats
