"""Offline, non-merging structure inference for M4 Document 1.0."""

import argparse
import itertools
import json
import re
from pathlib import Path

from pydantic import ValidationError

from src.common.schemas import Block, Document, Evidence, Section

MARGINS = {"page_number", "header", "footer", "page_footnote"}
HEADING = re.compile(r"^(\d+(?:[ \t]*[.．][ \t]*\d+)*)(?=\s|$)")
RESUME = re.compile(r"^[（(]?\s*上接第\s*\d+\s*页")
FORWARD = re.compile(r"^[（(]?\s*下转第\s*\d+\s*页")
LABEL = re.compile(r"^([表图])\s*(\d+(?:[.-]\d+)*)")


def ref(e: Evidence) -> str:
    return f"/pages/{e.page_idx}/blocks/{e.block_idx}{e.subpath}"


def number(block: Block) -> str:
    match = HEADING.match(block.content.strip())
    return re.sub(r"\s+", "", match[1]).replace("．", ".") if match else ""


def regions(doc, review):
    """Partition before scanning columns. Never reorder the actual pages."""
    streams = {"main": []}
    for page in doc.pages:
        body = [b for b in page.blocks if b.type not in MARGINS]
        markers = [b for b in body if RESUME.match(b.content.strip())]
        if not markers:
            streams["main"].extend(body)
            continue
        boundary = max(m.evidence.bbox[3] for m in markers)
        other = f"possible_neighbor_p{page.physical_page}"
        streams[other] = []
        for b in body:
            if b in markers:
                continue
            if b.evidence.bbox[1] < boundary:
                streams[other].append(b)
                if "possible_neighbor" not in b.quality_flags:
                    b.quality_flags.append("possible_neighbor")
            else:
                streams["main"].append(b)
        review["partitions"].append(
            {
                "region": other,
                "markers": [ref(m.evidence) for m in markers],
                "boundary_y": boundary,
                "confidence": "medium",
                "reasons": ["above_resume_in_any_column"],
            }
        )
    return streams


def outline(blocks, region, review, *, use_source_level=False):
    # Active ancestors only. A repeated number in another region is unrelated.
    active = {}
    by_level = {}
    current = root = None
    titles = [b for b in blocks if b.type == "doc_title"]
    repeated = {b.content.strip() for b in blocks if b.type == "paragraph_title"}
    preferred = next(
        (ref(b.evidence) for b in titles if b.content.strip() in repeated), None
    )
    previous = None
    for b in blocks:
        key = ref(b.evidence)
        num = number(b)
        prefix = num.rpartition(".")[0]
        heading = b.type in {"doc_title", "paragraph_title"}
        clause = (
            b.type == "text"
            and num.count(".") >= 2
            and prefix in active
            and abs(active[prefix].evidence.bbox[0] - b.evidence.bbox[0]) < 0.04
        )
        if heading or clause:
            parent, level = root, 2
            reasons = [b.type]
            confidence = "medium"
            if b.type == "doc_title":
                if not preferred or key == preferred:
                    root = key
                if key == preferred:
                    reasons.append("title_repeated_in_body")
                parent, level = None, 1
                active.clear()
                by_level = {1: key}
            elif num:
                level = 2 + num.count(".")
                reasons.append("number_depth")
                if prefix in active:
                    parent = ref(active[prefix].evidence)
                    reasons.append("active_prefix")
                    confidence = "high"
                elif prefix:
                    parent = None
                    reasons.append("missing_prefix")
                    confidence = "low"
                if clause:
                    reasons.append("aligned_left_edge")
                active = {n: v for n, v in active.items() if num.startswith(n + ".")}
                active[num] = b
                by_level = {k: v for k, v in by_level.items() if k < level}
                by_level[level] = key
            elif use_source_level and isinstance(b.level, int) and b.level >= 2:
                level = b.level
                ancestors = [k for k in by_level if k < level]
                parent = by_level[max(ancestors)] if ancestors else root
                reasons.append("ooxml_level")
                confidence = "high" if parent else "medium"
                active.clear()
                by_level = {k: v for k, v in by_level.items() if k < level}
                by_level[level] = key
            elif (
                previous
                and previous.type == "paragraph_title"
                and number(previous)
                and HEADING.fullmatch(previous.content.strip())
                and b.evidence.page_idx == previous.evidence.page_idx
                and b.evidence.bbox[0] > previous.evidence.bbox[0]
                and abs(b.evidence.bbox[1] - previous.evidence.bbox[3]) < 0.02
            ):
                parent = ref(previous.evidence)
                level = 3 + number(previous).count(".")
                reasons.append("indented_after_number_only")
            else:
                active.clear()
            current = key
            review["sections"].append(
                {
                    "block": key,
                    "region": region,
                    "parent": parent,
                    "level": level,
                    "number": num or None,
                    "source_level": b.level,
                    "reasons": reasons,
                    "confidence": confidence,
                }
            )
        review["membership"][key] = {"region": region, "section": current}
        previous = b


def captions(b, review):
    fragments = [f for f in b.fragments if f.type.endswith("_caption")]
    for i, caption in enumerate(b.captions):
        label = LABEL.match(caption.content.strip())
        evidence = fragments[i].evidence if i < len(fragments) else b.evidence
        review["captions"].append(
            {
                "block": ref(b.evidence),
                "evidence": ref(evidence),
                "text": caption.content,
                "bbox": caption.bbox,
                "kind": b.type,
                "number": label[2] if label else None,
                "confidence": "high" if label and evidence.subpath else "medium",
                "reasons": ["attached_caption"] + (["numbered"] if label else []),
            }
        )


def table_check(a, b):
    def rows(block):
        html = next((f.content for f in block.fragments if f.type == "table_body"), "")
        return re.findall(
            r"<tr\b[^>]*>(.*?)</tr>", html or "", re.IGNORECASE | re.DOTALL
        )

    left, right = rows(a), rows(b)
    reasons = []
    if a.captions and b.captions:
        labels = [LABEL.match(x.captions[0].content.strip()) for x in (a, b)]
        if all(labels) and labels[0].groups() == labels[1].groups():
            reasons.append("same_label")
        elif all(labels):
            return "conflict", ["different_labels"]
        if "续" in b.captions[0].content:
            reasons.append("continued_caption")
    if left and right and left[0] == right[0]:
        reasons.append("repeated_header")
        data = left[1:] + right[1:]
        ids = [re.match(r"\s*<td>\s*(\d+)\s*</td>", row) for row in data]
        if len(left) > 1 and len(right) > 1 and all(ids):
            nums = [int(m[1]) for m in ids]
            if nums != list(range(nums[0], nums[0] + len(nums))):
                return "conflict", reasons + ["row_gap"]
            reasons.append("consecutive_rows")
    return ("high" if len(reasons) == 4 else "low"), reasons


def connections(doc, streams, review):
    edges = review["continuations"]
    explicit = {ref(c.current): c for c in doc.continuations}
    for key, c in explicit.items():
        edges[key] = {
            "previous": ref(c.previous) if c.previous else None,
            "current": key,
            "status": c.status,
            "confidence": "low",
            "markers": [ref(m) for m in c.markers],
            "reasons": ["continues_prev"]
            + (
                ["upstream_conflict", "resume_marker_after_block"]
                if c.status == "conflict" and c.markers
                else []
            ),
            "kind": "explicit",
        }

    for region, blocks in streams.items():
        for a, b in itertools.pairwise(blocks):
            prev, key = ref(a.evidence), ref(b.evidence)
            step = b.evidence.page_idx - a.evidence.page_idx
            if (
                step not in (0, 1)
                or a.type != b.type
                or b.type not in {"table", "text"}
            ):
                continue
            x, y = a.evidence.bbox, b.evidence.bbox
            cross = not step and x[2] <= y[0] and y[1] < x[1]
            if not (cross or step):
                continue
            if key in explicit and (
                explicit[key].status == "conflict" or edges[key]["previous"] != prev
            ):
                continue
            reasons = ["page_break" if step else "column_reset"]
            markers = []
            confidence = "medium"
            if key in explicit:
                reasons.append("continues_prev")
                confidence = "high"
                markers = edges[key]["markers"]
            kind = "page" if step else "column"
            if b.type == "table":
                kind = "table"
                confidence, checks = table_check(a, b)
                reasons.extend(checks)
            elif step and any(
                RESUME.match(m.content.strip())
                for m in doc.pages[b.evidence.page_idx].blocks
            ):
                markers = [
                    ref(m.evidence)
                    for p, pattern in ((a, FORWARD), (b, RESUME))
                    for m in doc.pages[p.evidence.page_idx].blocks
                    if pattern.match(m.content.strip())
                ]
                reasons.append("resume_boundary")
                confidence = "medium"
                kind = "resume"
            elif key not in explicit:
                end, start = a.content.rstrip(), b.content.lstrip()
                if re.search(r"\d\s*[～~–-]$", end) and re.match(r"\d", start):
                    reasons.append("split_range")
                elif re.search(r"\d\.$", end) and re.match(r"\d", start):
                    reasons.append("split_numeric_token")
                elif end.endswith(("；", ";")) and start.startswith("—"):
                    kind = "list"
                    reasons.append("next_list_item")
                elif (
                    re.search(r"[\u4e00-\u9fff]$", end)
                    and re.match(r"[\u4e00-\u9fff\d]", start)
                    and not number(b)
                ):
                    reasons.append("open_text_boundary")
                else:
                    continue
            conflict = confidence == "conflict"
            edges[key] = {
                "previous": prev,
                "current": key,
                "region": region,
                "kind": kind,
                "status": "conflict" if conflict else "candidate",
                "markers": markers,
                "confidence": "low" if conflict else confidence,
                "reasons": reasons,
            }
    review["continuations"] = list(edges.values())


def analyze(doc: Document) -> tuple[Document, dict]:
    result = doc.model_copy(deep=True)
    review = {
        "document_sha256": doc.document_sha256,
        "result_sha256": doc.result_sha256,
        "sections": [],
        "membership": {},
        "partitions": [],
        "captions": [],
        "continuations": {},
    }
    streams = regions(result, review)
    use_level = result.parse_mode == "ooxml_docx"
    for region, blocks in streams.items():
        outline(blocks, region, review, use_source_level=use_level)
    levels = {s["block"]: s["level"] for s in review["sections"]}
    existing = {ref(s.evidence): s for s in result.sections}
    sections = []
    for page in result.pages:
        for b in page.blocks:
            key = ref(b.evidence)
            if key in levels:
                section = existing.pop(key, None) or Section(
                    title=b.content, level=None, evidence=b.evidence
                )
                section.level = levels[key]
                sections.append(section)
            captions(b, review)
    result.sections = sections + list(existing.values())
    connections(result, streams, review)
    return result, review


def build_structure(doc: Document) -> Document:
    return analyze(doc)[0]


def main():
    from src.step1_ingest.processing.semantic_units import project

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--cleaner-mode", choices=("legacy", "v2"))
    args = parser.parse_args()
    try:
        out = args.output_dir
        structured = out / "structured.json"
        sidecar = out / "structure_review.json"
        semantic = out / "semantic_units.json"
        if args.document.resolve() in {
            structured.resolve(),
            sidecar.resolve(),
            semantic.resolve(),
        }:
            parser.error("output would overwrite input")
        doc = Document.model_validate_json(args.document.read_bytes())
        result, review = analyze(doc)
        units = project(result, review)
        if args.cleaner_mode:
            units["cleaner_mode"] = args.cleaner_mode
        payload = result.model_dump_json(indent=2)
        if Document.model_validate_json(payload) != result:
            raise ValueError("Document roundtrip failed")
        out.mkdir(parents=True, exist_ok=True)
        structured.write_text(payload, encoding="utf-8")
        semantic.write_text(
            json.dumps(units, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        sidecar.write_text(
            json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            doc.document_sha256,
            doc.page_count,
            sum(len(p.blocks) for p in doc.pages),
            out,
        )
    except (OSError, ValidationError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
