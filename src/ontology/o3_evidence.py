"""Source-local O3 enrichment. No implicit joins between adjacent M6 units."""

import re

from .o3 import block_at, checked_anchors, clean, require

INTRO = re.compile(
    r"(?:以下|下列|如下)(?:各项|几项|主要|基本|具体)?(?:内容|步骤|措施|要求|事项|规定|要点|项目|方面|条件)?[：:]\s*$"
)
BULLET = re.compile(r"——|\\- ")
STANDARD = re.compile(
    r"(?<![A-Za-z])(?:JTG|JGJ|GB|TB|DB\d{2})(?:\s*/\s*T)?\s*(?:[A-Z]\s*)?\d{2,6}(?:/\d+)?(?:[-—]\d{4})?",
    re.IGNORECASE,
)
LOCAL = re.compile(
    r"(?:见|符合|按照|根据|按|参照)\s*((?:图|表)\s*(?:[A-Z]\.)?\d+(?:\.\d+)*)"
)
MEASURE = re.compile(
    r"(?<![a-zA-Z\d.])\d+(?:\.\d+)?(?:\s*\\,)?\s*(?:km/h|m/min|MPa|mm|cm|min|m|d|s|%|°|V|kV|℃)(?![a-zA-Z])|"
    r"\d+\.\d+\s*(?:\\?~|～|\\sim)\s*\d+\.\d+"
)


def chapter(unit, pages, doc, result):
    """Only dereference section_path of this unit in the hash-verified parse."""
    headings = []
    try:
        for path in unit["section_path"]:
            m = re.fullmatch(r"/pages/(\d+)/blocks/(\d+)", path)
            require(m, "invalid heading path")
            i, j = map(int, m.groups())
            block = pages[i]["blocks"][j]
            loc = {
                "block_path": path,
                "page_idx": i,
                "block_idx": j,
                "physical_page": i + 1,
                "bbox": block["bbox"],
                "document_sha256": doc,
                "result_sha256": result,
            }
            block_at(pages, loc)
            require(
                block["type"] in ("doc_title", "paragraph_title", "text")
                and isinstance(block["content"], str)
                and block["content"].strip(),
                "invalid heading block",
            )
            headings.append({"path": path, "locator": loc, "block": block})
        require(headings, "missing section path")
    except (KeyError, IndexError, TypeError, ValueError):
        return {"headings": [], "heading": "", "heading_gap": "unverified_section_path"}
    return {
        "headings": headings,
        "heading": " / ".join(h["block"]["content"] for h in headings),
    }


def heading_text(row):
    refs = row.get("headings", [])
    if not refs or [h["path"] for h in refs] != row["unit"]["section_path"]:
        return ""
    for h in refs:
        loc = h.get("locator", {})
        if (
            loc.get("document_sha256") != row["document_sha256"]
            or loc.get("result_sha256") != row["result_sha256"]
        ):
            return ""
    return " / ".join(h["block"]["content"] for h in refs)


def excerpt(source, span, role):
    raw = source["source_text"][slice(*span)]
    anchors = checked_anchors(source, span, raw)
    return {"role": role, "span": span, "quote": raw, "anchors": anchors}


def split_bullets(source, index):
    src = source["unit"]["sources"][index]
    start, end = src["span"]
    raw = source["source_text"][start:end]
    marks = list(BULLET.finditer(raw))
    require(marks and not raw[: marks[0].start()].strip(), "unexpected_list_boundary")
    for i, mark in enumerate(marks):
        stop = marks[i + 1].start() if i + 1 < len(marks) else len(raw)
        part = raw[mark.start() : stop].rstrip()
        require(
            len(part) > len(mark[0])
            and clean(part) in clean(source["blocks"][index]["content"]),
            "unverified_list_item",
        )
        pos = start + mark.start()
        yield excerpt(source, [pos, pos + len(part)], "item")


def list_children(source, span):
    require(source["unit"]["status"] == "ready", "not_ready")
    sources = source["unit"]["sources"]
    idx = next(i for i, s in enumerate(sources) if s["span"] == span)
    items = []
    parent = None
    last = sources[idx]["evidence"]
    for j in range(idx + 1, len(sources)):
        require(
            sources[j]["block"] not in source["cross_page_gaps"],
            "intervening_page_content",
        )
        ev = sources[j]["evidence"]
        require(
            ev["document_sha256"] == source["document_sha256"]
            and ev["result_sha256"] == source["result_sha256"],
            "foreign_item",
        )
        require(
            (
                ev["page_idx"] == last["page_idx"]
                and ev["block_idx"] == last["block_idx"] + 1
            )
            or (ev["page_idx"] == last["page_idx"] + 1 and ev["block_idx"] in (0, 1)),
            "noncontiguous_list",
        )
        last = ev
        for item in split_bullets(source, j):
            nested = item["quote"].startswith("\\-")
            if nested:
                require(parent is not None, "orphan_subitem")
            else:
                require(parent is None or len(items) > parent + 1, "empty_sublist")
                parent = None
            item.update(index=len(items), parent=parent)
            if item["quote"].endswith((":", "：")):
                require(not nested, "unsupported_depth")
                parent = len(items)
                item["role"] = "subheading"
            items.append(item)
    require(items and items[-1]["quote"].endswith(("。", "！")), "incomplete_list")
    return items


def references(text):
    return sorted({m.group() for m in STANDARD.finditer(text)}), sorted(
        {m[1] for m in LOCAL.finditer(text)}
    )


def dependency_trace(source, units, raw):
    standards, locals_ = references(raw)
    found = []
    for ref in standards:
        # Mentions and bibliography entries are not the referenced standard.
        ids = sorted(
            {
                u["document_sha256"]
                for u in units.values()
                if u["document_sha256"] != source["document_sha256"]
                and clean(ref) in clean(u["filename"])
            }
        )
        found.append(
            {
                "kind": "standard",
                "value": ref,
                "hop": 2,
                "seed_status": "not_in_seeds",
                "field": "authorized_filename",
                "candidates": ids,
                "status": "candidate" if ids else "search_incomplete",
            }
        )
    for ref in locals_:
        if ref.startswith("图"):
            links = [
                x for x in source["figure_links"] if clean(x["value"]) == clean(ref)
            ]
            found.append(
                {
                    "kind": "figure",
                    "value": ref,
                    "links": links,
                    "status": links[0]["resolution"]
                    if len(links) == 1
                    else "missing_or_ambiguous",
                }
            )
            continue
        targets = []
        for uid, row in units.items():
            if (
                row["document_sha256"] != source["document_sha256"]
                or row["result_sha256"] != source["result_sha256"]
            ):
                continue
            if (
                row["unit"]["role"] != "table"
                or not ref.startswith("表")
                or any(not g["verified"] for g in row.get("continuations", []))
            ):
                continue
            for src in row["unit"]["sources"]:
                if src["type"] != "table":
                    continue
                text = row["source_text"][slice(*src["span"])]
                title = text.split("<table")[0].strip()
                if (
                    re.match(re.escape(clean(ref)) + r"(?![\d.])", clean(title))
                    and "</table>" in text
                ):
                    targets.append(
                        dict(unit_id=uid, **excerpt(row, src["span"], "target_table"))
                    )
        found.append(
            {
                "kind": "internal",
                "value": ref,
                "targets": targets,
                "status": "located" if len(targets) == 1 else "missing_or_ambiguous",
            }
        )
    return found


def physical_match(source, part):
    for anchor in part["anchors"]:
        block = source["blocks"][source["unit"]["sources"].index(anchor)]
        start = max(part["span"][0], anchor["span"][0])
        end = min(part["span"][1], anchor["span"][1])
        text = clean(source["source_text"][start:end])
        fields = [block["content"], *(c["content"] for c in block.get("captions", []))]
        if not text or not any(isinstance(f, str) and text in clean(f) for f in fields):
            return False
    return bool(part["anchors"])
