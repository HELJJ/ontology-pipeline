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


def read_archive(cache):
    docs = json.loads((cache / "documents.json").read_bytes())
    groups = {d["doc"]: [] for d in PILOT}
    with (cache / "units.jsonl").open("rb") as f:
        for line in f:
            # Reject unrelated records before decoding the body.
            key = re.match(rb'\{"unit_id": "([a-f0-9]{8})-', line)
            if key and key[1].decode() in groups:
                groups[key[1].decode()].append(json.loads(line))
    records = []
    stats = {}
    for spec in PILOT:
        sha = spec["document_id"]
        (d,) = [x for x in docs if x["document_id"] == sha]
        units = groups[spec["doc"]]
        if (
            dict(count=len(units), **{k: v for k, v in d.items() if k != "archive"})
            != spec
        ):
            raise ValueError("source manifest drift: " + sha)
        pdf = d["parser"] == "MinerU"
        raw = (
            Path(d["archive"]) / "result.zip"
            if pdf
            else cache.parent / "raw" / (sha + ".json")
        ).read_bytes()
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
        for i, u in enumerate(units):
            (ref,) = u["evidence"]
            if pdf:
                p, b = map(int, re.findall(r"\d+", ref["middle_json"]))
                node = pages[p]["blocks"][b]
                text = flatten(node).strip()
                loc = PdfLocator(
                    physical_page=p + 1,
                    page_idx=p,
                    block_idx=b,
                    block_path=ref["middle_json"],
                    bbox=tuple(node["bbox"]),
                )
                valid = node["bbox"] == ref["bbox"]
            else:
                node = nodes[ref["docling"]]
                text = node["text"].strip()
                loc = DoclingLocator(self_ref=ref["docling"], prov=tuple(node["prov"]))
                valid = node["prov"] == ref["prov"]
            if (
                not valid
                or text != u["text"]
                or u["doc"] != d["doc"]
                or u["unit_id"] != f"{d['doc']}-{i + 1:03}"
            ):
                raise ValueError("invalid unit " + u["unit_id"])
            following = units[i + 1]["text"] if i + 1 < len(units) else ""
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
                    unit_id=u["unit_id"],
                    unit_kind=u["unit_kind"],
                    section_path=tuple(u["section_path"]),
                    locator=loc,
                    source_text=text,
                    quote=text,
                    span=(0, len(text)),
                    fact_status=FACT.get(d["genre"], "normative_source"),
                    table_context=table_context(text, following)
                    if u["unit_kind"] == "table"
                    else None,
                )
            )
    return records, stats
