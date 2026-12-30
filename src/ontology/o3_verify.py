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


def paragraph_locator(paras, text):
    hits = [(i, p.index(text)) for i, p in enumerate(paras) if text in p]
    if len(hits) != 1:
        return None
    i, start = hits[0]
    if paras[i].find(text, start + 1) >= 0:
        return None
    return {"paragraph": i, "offset": start, "parser": "ooxml-docx"}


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
                    loc = paragraph_locator(paras, t)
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
    require(not (copied and INTRO.search(raw)), "recopy_list_intro")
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
    if r.get("role") == "case":
        names.update(
            re.findall(
                r"《[^《》\n]+(?:标准|规范|条例|规程|办法)[^《》\n]*》(?:\s*第[\d一二三四五六七八九十百.]+条)?",
                t,
            )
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


def plain(s):
    return re.sub(r"[\W_]+", "", clean(s))


def case_norm(t):
    return bool(
        re.search(
            r"应(?:判定|采用|安装|达到|当|符合|进行|设置|满足|按|采取|执行|保证|完成|控制|通知|遵守|为)|必须|严禁|不得|强制|禁止|不应|须按|依据.*条|第[\d一二三四五六七八九十.]+条|(?:标准|规范|条例|规程|法规).*(?:规定|要求|应|限值|合格率)|(?:按|依据|根据|符合).*(?:标准|规范|条例|规程)",
            clean(t),
        )
        or references(t)[0]
    )


def condition_status(q, quotes):
    if q.conditions is None:
        return "unknown"
    if q.conditions:
        return "declared"
    if any(
        re.search("无附加条件|不受工况限制|所有工况均适用|无条件适用", a["quote"])
        for a in quotes
        if "span" in a
    ):
        return "explicit_none"
    return "unverified_empty"


BOUND = r"不应大于|不应小于|不得大于|不得小于|不得低于|不得高于|不小于|不低于|不少于|不大于|不高于|不得超过|不超过|大于|小于|超过|低于|>=|<=|[<>≤≥±+-]"


def numbers_with_bounds(s):
    pattern = rf"({BOUND})?(\d+(?:\.\d+)?)([a-z%℃°²³]+|毫米|厘米|米|公里|兆帕)?(以上|以下|以内)?"
    return re.findall(pattern, clean(s))


def paired_support(q, quotes, source=None):
    """Require the subject, condition and value in the cited spans, not elsewhere in the unit."""
    spans = [a for a in quotes if "span" in a]
    fields = [q.object, *q.qualifiers, *(q.conditions or {}).values()]
    if q.metric:
        fields.append(q.metric)
    for field in fields:
        require(
            any(clean(field) in clean(a["quote"]) for a in spans), "unsupported_factor"
        )
    tokens = numbers_with_bounds(q.expected_answer)
    # Only inherit the operator on the single unknown, never a numeric premise.
    asked = re.findall(rf"({BOUND})(?:多少|几)", clean(q.question))
    if len(tokens) == len(asked) == 1:
        op, value, unit, suffix = tokens[0]
        require(not suffix and op in ("", asked[0]), "unsupported_comparator")
        tokens = [(asked[0], value, unit, suffix)]
    for token in tokens:
        supports = [a for a in spans if token in numbers_with_bounds(a["quote"])]
        require(supports, "unsupported_comparator")
        if not any(a.get("cells") for a in spans):
            require(
                any(
                    all(clean(f) in clean(a["quote"]) for f in fields) for a in supports
                ),
                "unpaired_factor_value",
            )
        if any(a.get("cells") for a in spans):

            def data_rows(a):
                return {cell["row"] for cell in a.get("cells", [])}

            matched = False
            for a in supports:
                rs = data_rows(a)
                if (
                    len(rs) != 1
                    or len(a["cells"]) != 1
                    or len(a["cells"][0].get("columns", [])) != 1
                ):
                    continue
                if source is not None:
                    grid = dict(rows(source["source_text"]))
                    ri = next(iter(rs))
                    columns = a["cells"][0]["columns"]
                    numeric = [
                        cell
                        for cell in grid.get(ri, [])
                        if re.search(r"\d", cell["text"]) and cell["columns"] != [0]
                    ]
                    # Where parallel numeric columns exist, require a cited
                    # header on the same logical column in question context.
                    if len(numeric) > 1 and not any(
                        clean(header["quote"]) in clean(q.question + "".join(fields))
                        and any(
                            cell["row"] < ri and cell["columns"] == columns
                            for cell in header.get("cells", [])
                        )
                        for header in spans
                    ):
                        continue
                # One quote spanning multiple rows cannot prove a pairing.
                if all(
                    any(
                        clean(f) in clean(b["quote"]) and data_rows(b) == rs
                        for b in spans
                    )
                    for f in fields
                ):
                    matched = True
            require(matched, "table_row_mismatch")


def check(q, r, quotes):
    if r["role"] == "case":
        require(
            q.cq_type == "risk"
            and q.modality == "case"
            and not case_norm(q.question)
            and not case_norm(q.expected_answer),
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
    require(not INTRO.search(r["source_text"].strip()), "missing list items")
    require(
        not any(INTRO.search(a["quote"]) for a in quotes if a.get("recopied")),
        "recopy_list_intro",
    )
    grounded = [a for a in quotes if "span" in a]
    if INTRO.search(text.strip()) or any(INTRO.search(a["quote"]) for a in grounded):
        require(
            len(grounded) > 1 and not INTRO.search(text.strip()), "missing list items"
        )
        for part in re.split(r"[；;\n]", answer):
            if plain(part):
                require(
                    any(
                        not INTRO.search(a["quote"])
                        and plain(part) in plain(a["quote"])
                        for a in grounded
                    ),
                    "unsupported_list_item",
                )
    if any(a.get("recopied") for a in grounded):
        require(
            len({tuple(a["span"]) for a in grounded}) == len(grounded),
            "collapsed_recopy",
        )
        for a in grounded:
            if a.get("recopied"):
                require(
                    plain(a["quote"]) in plain(answer)
                    or any(
                        plain(part) and plain(part) in plain(a["quote"])
                        for part in re.split("[；;]", answer)
                    ),
                    "unrelated_recopy",
                )
        for part in re.split(r"[；;\n]", answer):
            if plain(part):
                require(
                    any(plain(part) in plain(a["quote"]) for a in grounded),
                    "unsupported_recopy_item",
                )
    for a in grounded:
        prefix = re.split("[。；;！\\n]", r["source_text"][: a["span"][0]])[-1]
        before = re.search(
            r"(?:完成|待|当|在|经|若|如|须先)[^，。；：]{1,36}(?:后|前|时|方可|情况下)[，,]?",
            prefix,
        )
        if before:
            require(
                plain(before[0]) in plain(text)
                and plain(before[0])
                in plain(
                    q.question
                    + answer
                    + "".join(q.qualifiers + list((q.conditions or {}).values()))
                ),
                "missing_prerequisite",
            )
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
    paired_support(q, quotes, r)
