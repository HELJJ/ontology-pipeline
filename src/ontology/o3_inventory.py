"""Reverse audit and media locators. Unreleased blocks contribute no answer text."""

import itertools
import re
from collections import defaultdict

from .o3 import clean, require
from .o3_evidence import LOCAL, heading_text, references

LABEL = re.compile(r"^(图|表)\s*(?:[a-zA-Z]\.)?\d+(?:\.\d+)*")
FURNITURE = {"page_number", "header", "footer"}


def check_fragments(parts, pages, html):
    """Compare actual row bodies and repeated headers, not just adjacent page numbers."""

    def rows(text):
        return [
            clean(x)
            for x in re.findall(r"<tr\b[^>]*>.*?</tr>", text, re.DOTALL | re.IGNORECASE)
        ]

    merged = rows(html)
    if not merged:
        return False
    reconstructed = [merged[0]]
    for n, part in enumerate(parts):
        blocks = pages[part["page_idx"]]["blocks"]
        j = int(part["block"].split("/")[-1])
        if n and any(b["type"] not in FURNITURE for b in blocks[:j]):
            return False
        if n < len(parts) - 1 and any(
            b["type"] not in FURNITURE for b in blocks[j + 1 :]
        ):
            return False
        body = rows(blocks[j]["content"])
        if len(body) < 2 or body[0] != merged[0]:
            return False
        reconstructed.extend(body[1:])
    return reconstructed == merged


def annotate(pages, units, ready, doc, result):
    """Build a document/version-local caption register and check physical boundaries."""
    owners = {}
    for unit in units:
        for s in unit["sources"]:
            if s["type"] not in ("image", "figure", "table"):
                continue
            e = s["evidence"]
            require(
                (e["document_sha256"], e["result_sha256"]) == (doc, result),
                "foreign media",
            )
            path = s["block"]
            require(
                path == f"/pages/{e['page_idx']}/blocks/{e['block_idx']}"
                and e["bbox"] == pages[e["page_idx"]]["blocks"][e["block_idx"]]["bbox"],
                "media coordinate mismatch",
            )
            require(path not in owners, "duplicate media owner")
            owners[path] = (unit, s)
    media = []
    detached = []
    by_label = defaultdict(list)
    for i, page in enumerate(pages):
        require(page["page_idx"] == i, "page identity mismatch")
        for j, b in enumerate(page["blocks"]):
            if (
                b["type"] == "text"
                and isinstance(b.get("content"), str)
                and re.match(r"^图\s*(?:[A-Z]\.)?\d+", b["content"].strip())
            ):
                detached.append(
                    {
                        "block": f"/pages/{i}/blocks/{j}",
                        "bbox": b.get("bbox"),
                        "caption": b["content"],
                        "page_idx": i,
                        "reason": "detached_caption_no_binding",
                    }
                )
            if b["type"] not in ("image", "figure", "table"):
                continue
            path = f"/pages/{i}/blocks/{j}"
            u, s = owners.get(path, ({}, {}))
            labels = [
                c for c in b.get("captions", []) if LABEL.match(c["content"].strip())
            ]
            cap = labels[0] if len(labels) == 1 else {}
            text = cap.get("content", "").strip()
            label = clean(LABEL.match(text).group()) if text else ""
            loc = {
                "document_sha256": doc,
                "result_sha256": result,
                "unit_id": u.get("id"),
                "status": u.get("status", "unavailable"),
                "kind": b["type"],
                "block": path,
                "page_idx": i,
                "physical_page": i + 1,
                "bbox": b.get("bbox"),
                "caption": text,
                "caption_bbox": cap.get("bbox"),
                "label": label,
                "span": s.get("span"),
                "continues": bool(
                    b.get("continues_prev") or re.search(r"[（(]续[)）]", text)
                ),
            }
            loc["verified_caption"] = bool(
                label
                and loc["bbox"]
                and loc["caption_bbox"]
                and len(loc["bbox"]) == len(loc["caption_bbox"]) == 4
                and u
                and (loc["continues"] or clean(text) in clean(u["source_text"]))
            )
            media.append(loc)
            if label:
                by_label[label].append(loc)
    groups = []
    for label, parts in by_label.items():
        if not label.startswith("表"):
            continue
        if len(parts) == 1 and not parts[0]["continues"]:
            continue
        uid = parts[0]["unit_id"]
        row = ready.get(uid)
        reliable = bool(
            row
            and len(parts) > 1
            and not parts[0]["continues"]
            and all(
                p["unit_id"] == uid and p["status"] == "ready" and p["verified_caption"]
                for p in parts
            )
            and all(
                right["continues"]
                and right["page_idx"] == left["page_idx"] + 1
                and right["span"][0] == left["span"][1]
                for left, right in itertools.pairwise(parts)
            )
        )
        if reliable:
            html = row["source_text"]
            serials = [
                int(x)
                for x in re.findall(
                    r"<tr[^>]*>\s*<td[^>]*>\s*(\d+)\s*</td>", html, re.IGNORECASE
                )
            ]
            reliable = bool(
                serials
                and serials == list(range(1, len(serials) + 1))
                and check_fragments(parts, pages, html)
                and html.count("<table") == html.count("</table>") == 1
                and all("<tr" in html[slice(*p["span"])] for p in parts)
            )
        group = {"label": label, "parts": parts, "verified": reliable}
        groups.append(group)
        for part in parts:
            if part["unit_id"] in ready:
                ready[part["unit_id"]].setdefault("continuations", []).append(group)
    for part in media:
        if part["kind"] != "table" or part["label"]:
            continue
        # Without a stable caption, even physical proximity cannot establish a join.
        possible = (
            [
                p
                for p in media
                if p["kind"] == "table" and p["page_idx"] == part["page_idx"] - 1
            ]
            if part["continues"]
            else []
        )
        group = {"label": "", "parts": [*possible, part], "verified": False}
        groups.append(group)
        for p in group["parts"]:
            if p["unit_id"] in ready:
                ready[p["unit_id"]].setdefault("continuations", []).append(group)
    for uid, row in ready.items():
        sources = row["unit"]["sources"]
        boundaries = []
        for prev, nxt in itertools.pairwise(sources):
            a, b = prev["evidence"], nxt["evidence"]
            if b["page_idx"] != a["page_idx"]:
                omitted = (
                    pages[a["page_idx"]]["blocks"][a["block_idx"] + 1 :]
                    + pages[b["page_idx"]]["blocks"][: b["block_idx"]]
                )
                if any(x["type"] not in FURNITURE for x in omitted):
                    boundaries.append(nxt["block"])
        row["cross_page_gaps"] = boundaries
        row["figure_links"] = []
        for m in LOCAL.finditer(row["source_text"]):
            code = clean(m[1])
            if not code.startswith("图"):
                continue
            hits = [
                x for x in by_label.get(code, []) if x["kind"] in ("image", "figure")
            ]
            matched = len(hits) == 1 and hits[0]["verified_caption"]
            row["figure_links"].append(
                {
                    "value": m[1],
                    "span": list(m.span(1)),
                    "targets": hits,
                    "resolution": (
                        "missing_or_ambiguous"
                        if not matched
                        else "located_not_admitted"
                        if hits[0]["unit_id"] not in ready
                        else "located_caption_only"
                    ),
                }
            )
    for item in media:
        if item["kind"] in ("image", "figure"):
            item["cited_by"] = [
                uid
                for uid, row in ready.items()
                if any(item in link["targets"] for link in row["figure_links"])
            ]
            item["reason"] = (
                "unverified_caption"
                if not item["verified_caption"]
                else "not_admitted"
                if item["unit_id"] not in ready
                else "no_verified_graph"
            )
        elif item["unit_id"] not in ready:
            item["reason"] = "not_admitted"
    return {
        "source": doc,
        "result": result,
        "media": media,
        "continuations": groups,
        "detached": detached,
    }


def scope_reason(row):
    section = heading_text(row)
    if not section:
        return "unverified_section_path"
    topic = section + "\n" + row["source_text"]
    name = row["filename"]
    if "事故案例" in name:
        return (
            None
            if re.search("问题|原因|整改|措施|缺陷|失效", section)
            else "outside_case_focus"
        )
    if "相关工序" in name:
        return (
            None
            if re.search("二次衬砌|防排水|初期支护变形", topic)
            else "outside_process_focus"
        )
    if not re.search("二衬|二次衬砌|仰拱|拱墙|衬砌浇筑|防水板|防水卷材", name + topic):
        return "outside_lining_focus"
    if row["unit"]["role"] not in ("table", "body", "clause"):
        return "unsupported_role:" + row["unit"]["role"]
    return None


def reverse_audit(units, candidates):
    """One result per ready unit and per source span, including partially covered clauses."""
    indexed = defaultdict(list)
    for q in candidates:
        indexed[q["evidence"]["unit_id"]].append(q)
    report = {}
    for uid, row in units.items():
        unit = row["unit"]
        why = scope_reason(row)
        parts = []
        for src in unit["sources"]:
            lo, hi = src["span"]
            hits = []
            for q in indexed[uid]:
                e = q["evidence"]
                for part in [e, *e["context"], *e.get("items", [])]:
                    a, b = part["span"]
                    if a < hi and b > lo:
                        hits.append(q["candidate_id"])
                        break
            raw = row["source_text"][lo:hi]
            reason = why or (
                "section_heading"
                if src["type"] in ("paragraph_title", "doc_title")
                else "detached_caption_no_binding"
                if re.match(r"^图\s*\d+", raw)
                else "unresolved_continuation"
                if any(not g["verified"] for g in row.get("continuations", []))
                else "no_cell_candidate"
                if unit["role"] == "table"
                else "reference_not_modeled"
                if any(references(raw))
                else "no_supported_predicate"
            )
            parts.append(
                {
                    "block": src["block"],
                    "span": src["span"],
                    "candidate_ids": hits,
                    "reason": None if hits else reason,
                }
            )
        report[uid] = {
            "document_sha256": row["document_sha256"],
            "result_sha256": row["result_sha256"],
            "role": unit["role"],
            "number": unit["number"],
            "parts": parts,
            "figure_links": row["figure_links"],
            "status": "uncovered"
            if not indexed[uid]
            else "partial"
            if any(x["reason"] for x in parts)
            else "all_blocks_touched",
            "candidate_statuses": {
                q["candidate_id"]: q["status"] for q in indexed[uid]
            },
        }
    return report
