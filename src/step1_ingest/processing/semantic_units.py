"""Evidence-preserving M6 reading views. Physical blocks are never edited."""

import hashlib
import itertools
import re
from collections import defaultdict
from pathlib import Path

from src.common.schemas import Document

from .cleaner_roles import roles
from .rowspan_proof import VERSION, proven
from .structure_builder import FORWARD, LABEL, RESUME, analyze, ref

READABLE = {"body", "term", "clause", "table", "abstract", "normative_reference"}
PURPOSES = {
    "terms": {"term"},
    "rag": READABLE,
    "cq": READABLE - {"normative_reference"},
}
TERM_NAME = re.compile(r"[^。；：:，,、\n]{1,60}\s+[A-Za-z][A-Za-z /()-]*$")
ROW = re.compile(r"<tr\b[^>]*>.*?</tr>", re.IGNORECASE | re.DOTALL)


def _view(text):
    # Keep formula operators, indices, exponents and table markup. A bracketed
    # superscript after a unit is a citation, not a dimensional exponent.
    text = re.sub(
        r"\$(\d+(?:\.\d+)?)\\mathrm\{([a-zA-Z]+)\}\^\{(\[[\d ,\-–]+\])\}\$",
        r"\1 \2 \3",
        text,
    )
    text = re.sub(
        r"m<sup>([23])</sup>", lambda m: "m" + {"2": "²", "3": "³"}[m[1]], text
    )
    text = re.sub(r"(?<=\d)\s*\\?[~～]\s*(?=\d)", "～", text)
    text = re.sub(
        r"(?<=\d)\.\s+(?=\d+(?:\.\s*\d+)*\s*(?:m\b|km\b|</td>|～))", ".", text
    )
    text = re.sub(
        r"\b[A-Z]{2,}(?:\.\s*\d+){2,}", lambda m: re.sub(r"\s+", "", m[0]), text
    )
    return re.sub(r"(?<=\d)\s*m\s*/\s*s\b", " m/s", text)


def _pagination(doc):
    observations = roles(doc)
    result = []
    for page in doc.pages:
        candidates = []
        for c in page.printed_candidates:
            role, score, facts = observations[page.page_idx, c.evidence.block_idx]
            value = facts.get("suggested_printed", c.text)
            supported = score >= 0.85 or bool(re.fullmatch("[IVXLCDM]+", value))
            candidates.append(
                {
                    "block": ref(c.evidence),
                    "raw": c.text,
                    "value": value if supported else None,
                    "rule": role,
                }
            )
        values = [c["value"] for c in candidates if c["value"]]
        result.append(
            {
                "physical_page": page.physical_page,
                "printed": values[0] if len(values) == 1 else None,
                "candidates": candidates,
            }
        )
    return result


def _classify(blocks, review):
    sections = {s["block"]: s for s in review["sections"]}
    abstract = re.compile(r"摘\s*要(?:[:：]|\s)")
    front_matter = set()
    for k, b in blocks.items():
        if abstract.match(b.content.strip()):
            break
        if b.type == "paragraph_title":
            front_matter.clear()
            break
        front_matter.add(k)
    else:
        front_matter.clear()
    standard = any("规范性引用文件" in blocks[k].content for k in sections)
    # Only recognize complete catalogue codes before the first cover title.
    cover_codes = set()
    if standard:
        for k, b in blocks.items():
            if b.evidence.page_idx or b.type in {"doc_title", "paragraph_title"}:
                break
            if b.type == "text" and re.fullmatch(
                r"(?:ICS\s*\d{2,3}(?:\.\d+)+(?:\s+CCS\s*[A-Z]\s*\d{2})?|CCS\s*[A-Z]\s*\d{2}|DB\s*\d{2,4})",
                b.content.strip().removeprefix("**").removesuffix("**"),
            ):
                cover_codes.add(k)
    for k, b in blocks.items():
        text = b.content.strip()
        member = review["membership"].get(k, {})
        section = member.get("section")
        path = []
        while section:
            path.append(section)
            section = sections[section]["parent"]
        path.reverse()
        titles = [re.sub(r"\s+", "", blocks[p].content) for p in path]
        anchor = next((p for p in reversed(path) if sections[p]["number"]), None)
        number = sections[anchor]["number"] if anchor else ""
        if RESUME.match(text) or FORWARD.match(text):
            role = "navigation"
        elif (
            member.get("region", "main") != "main"
            or "possible_neighbor" in b.quality_flags
        ):
            role = "neighbor"
        elif not member or re.match(r"^[（(]?\s*编辑[:：]", text):
            role = "metadata"
        elif (
            any(re.search(r"术语(和|与|及)?定义$", t) for t in titles) and "." in number
        ):
            role = "term"
            path = path[: path.index(anchor) + 1]
        elif b.type in {"doc_title", "paragraph_title"} and number.count(".") < 2:
            role = "heading"
        elif any("规范性引用文件" in t for t in titles):
            role = "normative_reference"
        elif b.type == "ref_text" or any(t.startswith("参考文献") for t in titles):
            role = "bibliography"
        elif b.type in {"table", "image"}:
            role = b.type
        elif abstract.match(text):
            role = "abstract"
        elif (
            k in cover_codes
            or k in front_matter
            or re.match(
                r"文章编号|DOI\s*[:：]|中图[法]?分类号|文献标[志识]码|关\s*键\s*词",
                text,
            )
            or (
                not number
                and standard
                and any(blocks[p].type == "doc_title" for p in path)
            )
        ):
            role = "metadata"
        elif standard and "." in number:
            role = "clause"
        elif b.type in {"text", "equation"}:
            role = "body"
        else:
            role = "other"
        yield (
            k,
            {
                "role": role,
                "section": path[-1] if path else None,
                "section_path": path,
                "number": number,
            },
        )


def _boundary(edge, blocks, pages):
    """Require corroboration beyond an open sentence or a column reset."""
    a, b = (blocks[edge[k]] for k in ("previous", "current"))
    x, y = a.evidence.bbox, b.evidence.bbox
    left, right = a.content.rstrip(), b.content.lstrip()
    reasons = edge["reasons"]
    if edge["kind"] == "table":
        if (
            edge["confidence"] == "high"
            and not a.footnotes
            and len(b.captions) == 1
            and all(_simple_rows(_html(v)) for v in (a, b))
        ):
            return "verified_header_and_rows"
        return None
    if edge["kind"] == "list":
        if re.search(r"(?:^|\n)\s*—", left) and right.startswith("—"):
            return "distinct_items"
        return None
    if edge["kind"] == "citation":
        return "reference_year"
    if (
        a.type != "text"
        or b.type != "text"
        or not right
        or re.search(r"[。！？；;]$", left)
        or re.match(r"[（(]\s*\d+[)）]|—|[a-z]\)", right)
    ):
        return None
    if edge["kind"] == "resume":
        markers = [blocks[k].content for k in edge["markers"]]
        pair = [pages[t.evidence.page_idx]["printed"] for t in (b, a)]
        if (
            len(markers) == 2
            and [re.search(r"\d+", m)[0] for m in markers] == pair
            and re.search(r"[\u4e00-\u9fff]$", left)
            and re.match("[一-鿿]", right)
        ):
            return "reciprocal_pagination"
        return None
    if edge["confidence"] == "high" and "continues_prev" in reasons:
        return "layout_and_source"
    if (
        edge["kind"] == "column"
        and left.endswith(("和", "及", "与", "并", "或"))
        and any(
            RESUME.match(v.content.strip())
            and v.evidence.page_idx == b.evidence.page_idx
            and 0 <= y[1] - v.evidence.bbox[3] < 0.04
            for v in blocks.values()
        )
    ):
        return "conjunction_at_resumed_column"
    if x[3] < 0.75 or y[1] > 0.25:
        return None
    if (
        "split_numeric_token" in reasons
        and re.search(r"[A-Z]{2,}\.?\s*\d+\.$", left)
        and re.match(r"\d+\.\s*\d+", right)
    ):
        return "model_components"
    if "split_range" in reasons and re.match(r"\d+(?:\.\d+)?\s*[a-zA-Z%℃²³]", right):
        return "range_with_unit"
    if (
        "open_text_boundary" in reasons
        and re.match("[一-鿿]", right)
        and (
            left.endswith(("和", "与", "及", "的", "或", "并", "为"))
            or re.match(r"^.[。；，,应]", right)
            or (
                re.search(r"(?:允许|要求|禁止)[一-鿿]{1,6}$", left)
                and re.match(r"(?:通过|按照|采用)", right)
            )
        )
    ):
        return "open_syntax_at_margin"
    return None


def _html(b):
    return next((f.content or "" for f in b.fragments if f.type == "table_body"), "")


def _simple_rows(html):
    # Do not discard notes, multi-row headers or merged cells in a splice.
    rows = ROW.findall(html)
    residue = re.sub(
        r"</?(?:table|tbody|thead)>", "", ROW.sub("", html), flags=re.IGNORECASE
    )
    widths = {len(re.findall(r"<td\b", r, re.IGNORECASE)) for r in rows}
    return (
        len(rows) > 1
        and not residue.strip()
        and len(widths) == 1
        and not re.search(
            r"(?:row|col)span|<table\b.*<table\b", html, re.IGNORECASE | re.DOTALL
        )
    )


def _links(blocks, labels, review, pages, *, checked_rows=False):
    main = [k for k, v in labels.items() if v["role"] in READABLE]
    adjacent = set(
        itertools.pairwise(
            k
            for k, v in labels.items()
            if v["role"] not in {"neighbor", "metadata", "navigation"}
        )
    )
    edges = list(review["continuations"])
    seen = {e["current"] for e in edges}
    for a, b in itertools.pairwise(main):
        if (
            b in seen
            or (a, b) not in adjacent
            or blocks[b].evidence.page_idx != blocks[a].evidence.page_idx + 1
        ):
            continue
        if (
            labels[a]["role"] == "normative_reference"
            and re.search(r"\b(?:ISO|IEC)\s+\d+(?:-\d+)?:\s*$", blocks[a].content)
            and re.fullmatch(r"\s*(?:19|20)\d\d[)）]\s*", blocks[b].content)
        ):
            edges.append(
                {
                    "previous": a,
                    "current": b,
                    "kind": "citation",
                    "status": "candidate",
                    "confidence": "medium",
                    "reasons": ["page_break", "split_standard_year"],
                }
            )
    for e in edges:
        a, b = e["previous"], e["current"]
        rule = None
        if (
            e["status"] != "conflict"
            and (a, b) in adjacent
            and labels[a] == labels[b]
            and labels[b]["role"] in READABLE
        ):
            if e["confidence"] != "low":
                rule = _boundary(e, blocks, pages)
            elif (
                checked_rows
                and e["kind"] == "table"
                and e["status"] == "candidate"
                and set(e["reasons"])
                == {
                    "page_break",
                    "continues_prev",
                    "same_label",
                    "continued_caption",
                    "repeated_header",
                }
                and all(
                    len(v.captions) == 1 and not v.footnotes and v.content == _html(v)
                    for v in (blocks[a], blocks[b])
                )
                and re.fullmatch(
                    r"表\s*\d+\s*[（(]续[）)]", blocks[b].captions[0].content
                )
                and proven(_html(blocks[a]), _html(blocks[b]))
            ):
                rule = "verified_local_rowspan_and_sequence"
        yield {
            **e,
            "decision": "join" if rule else "review",
            "confidence": "high" if rule else "low",
            "reasons": e["reasons"] + [rule or "insufficient_or_conflicting_evidence"],
        }


def _table_context(previous, table):
    label = LABEL.match(table.captions[0].content.strip()) if table.captions else None
    return (
        label
        and label[1] == "表"
        and re.search(r"表\s*" + re.escape(label[2]) + r"(?![\d.-])", previous.content)
    )


def _groups(blocks, labels, incoming, pending):
    contexts = {}
    for a, b in itertools.pairwise(blocks):
        if labels[b]["role"] == "table" and b not in incoming:
            if any("续" in c.content for c in blocks[b].captions):
                pending[b].append("unverified_continued_table")
            elif (
                labels[a]["role"] in {"clause", "body"}
                and labels[a]["section"] == labels[b]["section"]
                and _table_context(blocks[a], blocks[b])
            ):
                contexts[a] = b
    groups = []
    by_block = {}
    prior = None
    for k, label in labels.items():
        if k in incoming:
            group = by_block[incoming[k]["previous"]]
        elif (
            prior
            and contexts.get(prior[-1]) == k
            or (
                prior
                and k not in contexts
                and label["role"] in {"term", "clause"}
                and labels[prior[0]] == label
                and blocks[prior[-1]].type != "table"
                and prior[-1] not in pending
                and k not in pending
                and blocks[k].evidence.page_idx - blocks[prior[-1]].evidence.page_idx
                <= 1
            )
        ):
            group = prior
        else:
            group = []
            groups.append(group)
        group.append(k)
        by_block[k] = group
        if label["role"] not in {"metadata", "navigation"}:
            prior = group
    return groups


def _render(keys, blocks, incoming):
    text = ""
    sources = []
    tables = [p for p in keys if blocks[p].type == "table"]
    for k in keys:
        b = blocks[k]
        edge = incoming.get(k)
        part = b.content.strip()
        if b.type == "table" and len(tables) > 1:
            rows = ROW.findall(_html(b))
            part = "<table>" + "".join(rows) if k == tables[0] else "".join(rows[1:])
            if k == tables[-1]:
                part += "</table>"
        captions = [] if edge and edge["kind"] == "table" else b.captions
        part = "\n".join(
            filter(
                None,
                [
                    *(x.content for x in captions),
                    part,
                    *(x.content for x in b.footnotes),
                ],
            )
        )
        if text and (not edge or edge["kind"] == "list"):
            text += "\n"
        start = len(text)
        text += part
        sources.append(
            {
                "block": k,
                "physical_page": b.evidence.page_idx + 1,
                "type": b.type,
                "evidence": b.evidence.model_dump(mode="json"),
                "span": [start, len(text)],
                "formulas": [f.model_dump(mode="json") for f in b.formulas],
                "image_source": b.image_source,
            }
        )
    return text, sources


def _terms(keys, blocks):
    names = []
    for k in keys[1:]:
        s = blocks[k].content.strip()
        if not TERM_NAME.fullmatch(s):
            break
        names.append(s)
    definition = "\n".join(blocks[k].content for k in keys[len(names) + 1 :])
    if (
        names
        and definition.endswith("。")
        and not any(
            TERM_NAME.fullmatch(blocks[k].content.strip())
            for k in keys[len(names) + 1 :]
        )
    ):
        return {"names": names, "definition": definition}
    return None


def build_semantic_units(doc: Document) -> dict:
    return project(*analyze(doc))


def _review_reasons(doc, review, labels, pages, links, incoming):
    pending = defaultdict(list)
    # Without a corroborated jump, either side of a resume may be foreign.
    for i, page in enumerate(doc.pages):
        markers = [v for v in page.blocks if RESUME.match(v.content.strip())]
        if not markers:
            continue
        before = (
            [v for v in doc.pages[i - 1].blocks if FORWARD.match(v.content.strip())]
            if i
            else []
        )
        if (
            len(markers) != 1
            or len(before) != 1
            or re.search(r"\d+", markers[0].content)[0] != pages[i - 1]["printed"]
            or re.search(r"\d+", before[0].content)[0] != pages[i]["printed"]
        ):
            for b in page.blocks:
                k = ref(b.evidence)
                if labels[k]["role"] in READABLE:
                    pending[k].append("unpaired_resume")
    resumed = {e["previous"] for e in incoming.values() if e["kind"] == "resume"}
    for e in links:
        if e["decision"] != "review":
            continue
        a, b = e["previous"], e["current"]
        # Only a corroborated resume can resolve a rejected jump into a neighbor.
        if a in resumed and labels[b]["role"] == "neighbor" and not pending.get(a):
            continue
        for k in (a, b):
            if k in labels and labels[k]["role"] in READABLE:
                pending[k].append("unresolved_boundary")
    low = {s["block"] for s in review["sections"] if s["confidence"] == "low"}
    for k, v in labels.items():
        if low.intersection(v["section_path"]):
            pending[k].append("missing_section_parent")
    # A broken condition must not leave its exception available in isolation.
    incomplete = {
        labels[k]["section"] for k in pending if labels[k]["role"] in {"term", "clause"}
    }
    for k, v in labels.items():
        if v["section"] in incomplete and v["role"] in READABLE:
            pending[k].append("incomplete_section")
    return pending


def project(doc: Document, review: dict, *, checked_rows=False) -> dict:
    blocks = {ref(b.evidence): b for page in doc.pages for b in page.blocks}
    labels = dict(_classify(blocks, review))
    pages = _pagination(doc)
    links = list(
        _links(
            blocks,
            labels,
            review,
            pages,
            checked_rows=checked_rows and doc.producer_version.endswith(VERSION),
        )
    )
    incoming = {e["current"]: e for e in links if e["decision"] == "join"}
    pending = _review_reasons(doc, review, labels, pages, links, incoming)
    units = []
    for order, keys in enumerate(_groups(blocks, labels, incoming, pending)):
        label = labels[keys[0]]
        role = (
            "table"
            if any(labels[k]["role"] == "table" for k in keys)
            else label["role"]
        )
        term = _terms(keys, blocks) if role == "term" else None
        reasons = [reason for k in keys for reason in pending.get(k, [])]
        if role == "term" and not term:
            reasons.append("ambiguous_term")
        if role == "neighbor":
            reasons.append("possible_neighbor")
        for a, b in itertools.pairwise(keys):
            if b not in incoming:
                kind = "table_context" if blocks[b].type == "table" else role
                links.append(
                    {
                        "previous": a,
                        "current": b,
                        "kind": kind,
                        "confidence": "low" if reasons else "high",
                        "decision": "review" if reasons else "group",
                        "reasons": reasons
                        or [
                            "matching_caption"
                            if kind == "table_context"
                            else "same_numbered_section"
                        ],
                    }
                )
        text, sources = _render(keys, blocks, incoming)
        for source in sources:
            source["printed"] = pages[source["physical_page"] - 1]["printed"]
        uid = hashlib.sha256(
            "|".join([doc.document_sha256, doc.result_sha256, *keys]).encode()
        ).hexdigest()
        units.append(
            {
                **label,
                "role": role,
                "id": uid,
                "order": order,
                "text": _view(text),
                "source_text": text,
                "sources": sources,
                "term": term,
                "review_reasons": sorted(set(reasons)),
                "status": "review"
                if reasons
                else "ready"
                if role in READABLE and text
                else "excluded",
            }
        )
    return {
        "version": "1.0",
        "document_sha256": doc.document_sha256,
        "result_sha256": doc.result_sha256,
        "pages": pages,
        "units": units,
        "relations": links,
    }


def read_units(
    directory: Path, quality_report: Path, purpose: str, *, doc_dir: Path | None = None
) -> list[dict]:
    """Replay M7 and return only released units. Supply doc_dir for standalone files."""
    from .quality_gate import read_verified

    if purpose not in PURPOSES:
        raise ValueError("Expected terms, rag or cq")
    return read_verified(directory, quality_report, purpose, doc_dir)
