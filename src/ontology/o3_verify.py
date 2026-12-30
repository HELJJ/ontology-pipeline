"""O3.3. Physically ground each quotation before semantic binding."""

import json
import re
import unicodedata
import zipfile
from difflib import SequenceMatcher
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

from .o3 import checked_anchors, clean, require
from .o3_discovery import rows
from .o3_evidence import INTRO, MEASURE, physical_match, references
from .o3_inventory import annotate
from .o3_model import ready

DATA = Path("/code/ontology-pipeline/data")


def paragraphs(path, doc):
    require(sha256(path.read_bytes()).hexdigest() == doc, "wrong DOCX")
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    return [
        "".join(t.text or "" for t in p.findall(".//{*}t"))
        for p in root.findall(".//{*}p")
    ]


def physical(units):
    media = []
    for doc in sorted({r["document_sha256"] for r in units.values()}):
        subset = {k: r for k, r in units.items() if r["document_sha256"] == doc}
        first = next(iter(subset.values()))
        name = first["filename"]
        path = DATA / "ontology-data/docs" / name / "runs" / first["run_id"]
        require(path.resolve() == path, "unsafe parse")
        meta = json.loads((path / "run.json").read_bytes())
        require(
            meta["source_sha256"] == doc
            and meta["result_sha256"] == first["result_sha256"]
            and meta["status"] == "verified",
            "source drift",
        )

        def checked(key, path=path, meta=meta):
            raw = (path / key).read_bytes()
            require(sha256(raw).hexdigest() == meta["files"][key], "parse drift")
            return raw

        middle = json.loads(checked("parsed/middle_json.json"))["pages"]
        pages = json.loads(checked("parsed/structured_content.json"))["pages"]
        original = list(map(json.loads, checked("units.jsonl").splitlines()))
        by_id = {r["id"]: r for r in original}
        paras = (
            paragraphs(DATA / "legacy/kb_originals" / (name[5:] + ".docx"), doc)
            if name.startswith("DOCX_")
            else None
        )
        for uid, r in subset.items():
            require(by_id[uid] == r["unit"], "source unit drift")
            r["locations"] = {}
            for s, b in zip(r["unit"]["sources"], r["blocks"], strict=True):
                e = s["evidence"]
                i = e["page_idx"]
                require(
                    pages[i]["blocks"][e["block_idx"]] == b
                    and middle[i]["page_idx"] == i,
                    "changed block",
                )
                hits = [
                    j
                    for j, m in enumerate(middle[i]["blocks"])
                    if m.get("bbox") == e["bbox"]
                ]
                require(len(hits) == 1, "ambiguous middle block")
                if paras is None:
                    loc = {
                        "page": i + 1,
                        "bbox": e["bbox"],
                        "block": s["block"],
                        "middle": f"/pages/{i}/blocks/{hits[0]}",
                    }
                else:
                    t = r["source_text"][slice(*s["span"])]
                    matches = [
                        (j, p.index(t))
                        for j, p in enumerate(paras)
                        if t in p and p.count(t) == 1
                    ]
                    loc = (
                        {
                            "paragraph": matches[0][0],
                            "offset": matches[0][1],
                            "parser": "ooxml-docx",
                        }
                        if len(matches) == 1
                        else None
                    )
                r["locations"][s["block"]] = loc
        # Re-evaluate continuity from the complete, version-matched physical parse.
        checked_rows = {k: dict(r, continuations=[]) for k, r in subset.items()}
        inventory = annotate(pages, original, checked_rows, doc, first["result_sha256"])
        media.append(inventory)
        for k, r in subset.items():
            for key in ("figure_links", "continuations", "cross_page_gaps"):
                r[key] = checked_rows[k][key]
    return media


def normalized(text):
    chars = []
    positions = []
    for i, c in enumerate(text):
        for v in unicodedata.normalize("NFKC", c):
            if not v.isspace():
                chars.append(v)
                positions.append(i)
    return "".join(chars), positions


def locate(text, q):
    needle, _ = normalized(q)
    hay, pos = normalized(text)
    require(needle, "empty quote")
    start = hay.find(needle)
    if start < 0:
        return None
    require(hay.find(needle, start + 1) < 0, "ambiguous quote")
    span = [pos[start], pos[start + len(needle) - 1] + 1]
    return span, "exact" if text[slice(*span)] == q else "normalized"


def similarity(text, q):
    hay, _ = normalized(text)
    needle, _ = normalized(q)
    match = SequenceMatcher(None, needle, hay, autojunk=False)
    # Align candidate windows using matching blocks, allowing insertions/deletions.
    offsets = {max(0, b - a) for a, b, n in match.get_matching_blocks() if n}
    lengths = range(max(1, int(len(needle) * 0.85)), int(len(needle) * 1.18) + 2)
    return max(
        (
            SequenceMatcher(None, needle, hay[i : i + n], autojunk=False).ratio()
            for i in offsets
            for n in lengths
        ),
        default=0,
    )


def anchor(r, q, recopy):
    t = r["source_text"]
    result = locate(t, q)
    copied = result is None
    if copied:
        replacement = recopy({"text": t, "error": q})
        require(replacement, "copy_failed")
        q = replacement.quote
        result = locate(t, q)
        if result is None:
            score = similarity(t, q)
            return {
                "match": "fuzzy" if score >= 0.92 else "hallucination",
                "similarity": score,
                "quote": q,
                "recopied": True,
            }
    span, kind = result
    raw = t[slice(*span)]
    sources = checked_anchors(r, span, raw)
    require(physical_match(r, {"span": span, "anchors": sources}), "physical mismatch")
    loc = []
    for s in sources:
        p = r["locations"][s["block"]]
        require(p, "ambiguous DOCX paragraph")
        if "paragraph" in p:
            a, b = s["span"]
            p = dict(
                p,
                interval=[
                    p["offset"] + max(0, span[0] - a),
                    p["offset"] + min(b, span[1]) - a,
                ],
            )
        loc.append(p)
    cells = [
        {"row": i, "columns": c["columns"]}
        for i, row in rows(t)
        for c in row
        if c["span"][0] < span[1] and span[0] < c["span"][1]
    ]
    return {
        "span": span,
        "quote": raw,
        "match": kind,
        "locations": loc,
        "cells": cells,
        "recopied": copied,
    }


def dependencies(q, r, units):
    t = r["source_text"]
    standards, local = references(t)
    names = set(
        q.dependencies
        + standards
        + local
        + re.findall(r"(?:图|表|附录)\s*(?:[A-Z]\.?\d*|\d+(?:\.\d+)*)", t)
    )
    result = []
    for name in sorted(names):
        hits = []
        if name.startswith("表"):
            hits = [
                uid
                for uid, v in units.items()
                if ready(v)
                and v["document_sha256"] == r["document_sha256"]
                and any(
                    b["type"] == "table"
                    and any(
                        re.match(
                            re.escape(clean(name)) + r"(?![\d.])", clean(c["content"])
                        )
                        for c in b["captions"]
                    )
                    for b in v["blocks"]
                )
            ]
        links = [x for x in r["figure_links"] if clean(x["value"]) == clean(name)]
        result.append(
            {
                "ref": name,
                "targets": hits,
                "links": links,
                "status": "ready" if len(hits) == 1 else "upstream_blocked",
            }
        )
    return result


def check(q, r, quotes):
    if r["role"] == "case":
        require(
            q.cq_type == "risk"
            and q.modality == "case"
            and not re.search("必须|严禁|不得|强制", q.expected_answer),
            "case escalation",
        )
    else:
        require(q.modality != "case", "wrong role")
    answer = q.expected_answer
    text = "\n".join(a["quote"] for a in quotes if "span" in a)
    require(
        not INTRO.search(answer) and not answer.endswith(("：", ":")),
        "list introduction",
    )
    require(not INTRO.search(text.strip()), "missing list items")
    if q.cq_type == "limit":
        stripped = re.sub(
            r"(?m)^\s*(?:第?\d+(?:\.\d+)*[章节条、.)）]?|[（(]\d+[)）])\s+", "", text
        )
        require(
            MEASURE.search(stripped)
            or re.search(r"(?:±|[+≥≤]|不小于|不得超过)\s*\d", stripped)
            or any(
                a.get("cells")
                and re.search(r"\d", a["quote"])
                and a["cells"][0]["columns"] != [0]
                for a in quotes
            ),
            "numbering_only",
        )
    numbers = lambda t: set(re.findall(r"\d+(?:\.\d+)?", clean(t)))
    require(numbers(answer) <= numbers(text), "unsupported number")
    require(all(clean(v) in clean(text) for v in q.exceptions), "unsupported exception")
    if re.search("除.+外|但当|除非", text):
        require(q.exceptions, "missing exception")
    if q.modality == "prohibited":
        require(
            re.search("禁止|严禁|不得|不应|不允许", text), "unsupported prohibition"
        )
    if q.modality == "mandatory":
        require(re.search("必须|应|须", text), "unsupported modality")
