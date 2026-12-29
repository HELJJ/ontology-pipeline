"""Purpose-specific quality decisions over reproducible M4–M6 evidence."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from src.common.schemas import Document
from src.step1_ingest.parsers.pdf.normalizer import normalize

from .quality_checker import _blank_pages, _report, check_quality
from .semantic_units import PURPOSES, READABLE, _render, project
from .structure_builder import FORWARD, RESUME, analyze, ref
from .text_cleaner import clean_with_log

LEVEL = {"low": 0, "medium": 1, "high": 2}
DECISION = ("pass", "review", "block")
BOUNDARY = {
    "continuation_conflict",
    "continuation_unverified",
    "continued_list",
    "open_boundary",
    "split_model",
    "split_range",
    "split_constraint",
}
HINTS = {
    "verified_blank_page",
    "verified_non_body_page",
    "preflight",
    "printed_jump",
    "interleaved_page_number",
    "multiple_printed",
    "index_order",
}
CONTROL = re.compile(
    r"不得|禁止|不应|不可|不|无|严禁|应|必须|除非|仅|当|如果|若|且|或|时|以上|以下|至少|最少|井下|露天|适用|除外|但|允许"
)
QUANTITY = re.compile(
    r"\d+(?:\.\d+)?|[a-zA-Z]+|[²³℃°%‰≤≥<>±×−=～/+-]|\\(?:leq?|geq?|times)"
)
DANGLING = re.compile(
    r"(?:不得|不应|不可|严禁|禁止|必须|不小于|不大于|除非|如果|且|应在|条件下[,，]|时[,，]|[≤≥～]|\d[~～])$"
)


def fingerprint(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def compact(text):
    # Normalize only the documented typography changes of the M6 reading view.
    text = re.sub(r"m<sup>([23])</sup>", lambda m: "m²" if m[1] == "2" else "m³", text)
    text = re.sub(r"\\mathrm\{([A-Za-z]+)\}", r"\1", text)
    text = re.sub(r"\$(\d+(?:\.\d+)?[A-Za-z]+)\^\{(\[[\d ,\-–]+\])\}\$", r"\1\2", text)
    return re.sub(r"\s+", "", text).replace("\\~", "～").replace("~", "～")


def aggregate(raw):
    groups = {}
    for i, item in enumerate(raw):
        key = (item["family"], tuple(item["anchor"]))
        group = groups.setdefault(
            key,
            {
                "id": len(groups),
                "family": key[0],
                "anchor": item["anchor"],
                "risk": "low",
                "members": [],
                "locations": [],
                "unit_ids": [],
                "purposes": [],
            },
        )
        group["members"].append(i)
        group["risk"] = max(group["risk"], item["risk"], key=LEVEL.get)
        for field in ("locations", "unit_ids", "purposes"):
            for value in item[field]:
                if value not in group[field]:
                    group[field].append(value)
    return list(groups.values())


def eligible_waiver_units(units, scope_ids):
    """Return non-excluded, ready semantic units within scope that satisfy downstream O1 contracts."""
    scope = set(scope_ids)
    return [
        u["id"]
        for u in units
        if u["id"] in scope
        and u["status"] == "ready"
        and not u.get("review_reasons")
        and isinstance(u.get("section"), str)
        and bool(u["section"])
        and isinstance(u.get("text"), str)
        and bool(u["text"].strip())
    ]


def decide(units, groups):
    decisions = {}
    for name, roles in PURPOSES.items():
        scope = [u for u in units if u["role"] in roles]
        relevant = [g for g in groups if name in g["purposes"]]
        level = max((LEVEL[g["risk"]] for g in relevant), default=0)
        ready = [u["id"] for u in scope if u["status"] == "ready"]
        if not ready:
            level = 2
        decisions[name] = {
            "decision": DECISION[level],
            "reasons": sorted({g["family"] for g in relevant if g["risk"] != "low"})
            + (
                ["no_ready_units"]
                if not ready
                else ["verified_ready_units"]
                if not level
                else []
            ),
            "groups": [g["id"] for g in relevant if g["risk"] != "low"],
            "scope": [u["id"] for u in scope],
            "released": ready if level == 0 else [],
        }
    return decisions


def inspect_units(doc, data, qc, original=None, log=None, errors=(), review=None):
    """Inspect a canonical projection. Never use unvalidated sidecar fields as evidence."""
    units = data["units"]
    blocks = {ref(b.evidence): b for p in doc.pages for b in p.blocks}
    source = {ref(b.evidence): b for p in (original or doc).pages for b in p.blocks}
    owners = {s["block"]: u for u in units for s in u["sources"]}
    raw = []

    def add(
        module,
        code,
        risk,
        reason,
        keys=(),
        *,
        family=None,
        anchor=None,
        global_scope=False,
        detail=None,
    ):
        keys = list(dict.fromkeys(keys))
        local = [owners[k] for k in keys if k in owners]
        raw.append(
            {
                "module": module,
                "code": code,
                "risk": risk,
                "reason": reason,
                "family": family or code,
                "anchor": list(anchor or keys or [code, reason]),
                "locations": [
                    blocks[k].evidence.model_dump(mode="json")
                    for k in keys
                    if k in blocks
                ],
                "unit_ids": list(dict.fromkeys(u["id"] for u in local)),
                "purposes": [
                    p
                    for p, roles in PURPOSES.items()
                    if global_scope or any(u["role"] in roles for u in local)
                ],
                "detail": detail,
            }
        )

    for code, reason, keys in errors:
        add("M7", code, "high", reason, keys, global_scope=True)
    if original is None and qc["source_verified"]:
        add("M7", "missing_original", "high", "无法复核原始文字", global_scope=True)
    if not qc["source_verified"] and not any(
        i["code"] == "source_unchecked" for i in qc["issues"]
    ):
        add("M7", "unverified", "high", "原始证据核验失败", global_scope=True)
    if Counter(s["block"] for u in units for s in u["sources"]) != Counter(
        blocks.keys()
    ):
        add("M6", "coverage", "high", "物理块未逐一覆盖", global_scope=True)

    edges = []
    incoming = {}
    for edge in data["relations"]:
        if edge["decision"] == "group":
            continue
        a, b = edge["previous"], edge["current"]
        edges.append(edge)
        if edge["decision"] == "join":
            incoming[b] = edge
    resumes = {e["previous"] for e in incoming.values() if e["kind"] == "resume"}

    paired = {
        k for e in incoming.values() if e["kind"] == "resume" for k in e["markers"]
    }
    unpaired = {}
    for k, b in blocks.items():
        if k not in paired and (
            FORWARD.match(b.content.strip()) or RESUME.match(b.content.strip())
        ):
            unpaired.setdefault(b.evidence.page_idx, []).append(k)
    for markers in unpaired.values():
        add(
            "M7",
            "unpaired_resume",
            "medium",
            "转页标记未形成双向页码及正文接续",
            markers,
            global_scope=True,
        )

    def resolved(a, b):
        return (
            b in incoming
            and incoming[b]["previous"] == a
            and owners[a] is owners[b]
            or a in resumes
            and owners[b]["role"] == "neighbor"
        )

    tables = {}
    for edge in edges:
        a, b = edge["previous"], edge["current"]
        if edge["kind"] == "table":
            tables[b] = [a, b]
        keys = [a, b, *edge.get("markers", [])]
        ok = resolved(a, b)
        add(
            "M6",
            edge["kind"],
            "low" if ok else "medium",
            "已核对接续或隔离邻文" if ok else "接续证据不足",
            keys,
            family="boundary",
            anchor=[a, b],
            detail=edge,
        )

    neighbors = {}
    for issue in qc["issues"]:
        code = issue["code"]
        keys = [ref_from_dict(e) for e in issue["evidence"]]
        critical = issue["severity"] == "FAILED" or code == "source_unchecked"
        risk = "high" if critical else "medium"
        family, anchor = (
            code,
            [ref_from_dict(e) + e["subpath"] for e in issue["evidence"]],
        )
        if code == "possible_neighbor":
            for k in keys:
                neighbors[k] = keys
        reason = issue["message"]
        if not critical:
            if code in BOUNDARY and len(keys) >= 2:
                a, b = keys[:2]
                if code.startswith("continuation_"):
                    a, b = b, a
                family, anchor = "boundary", [a, b]
                if resolved(a, b) or (owners[a] is owners[b] and owners[b]["term"]):
                    risk, reason = "low", "同一单元已接续或冲突目标已隔离"
            elif code == "continued_table" and keys[0] in tables:
                family, anchor = "boundary", tables[keys[0]]
                if resolved(*anchor):
                    risk, reason = "low", "续表表号、表头与行号已核对"
            elif code == "decimal_spacing" and not re.search(
                r"\d\.\s+\d", owners[keys[0]]["text"]
            ):
                risk, reason = "low", "读取串已消除小数间距，另核数值序列"
            elif code in HINTS or (
                keys and all(owners[k]["role"] not in READABLE for k in keys)
            ):
                risk, reason = "low", "版面提示或已隔离内容，保留原始告警"
        add(
            "M7",
            code,
            risk,
            reason,
            keys,
            family=family,
            anchor=anchor,
            global_scope=critical or not keys,
            detail=issue,
        )

    for entry in (log or {}).get("entries", []):
        changes = [c for c in entry["changes"] if c["rule"] == "decimal_spacing"]
        if changes:
            k = ref_from_dict(entry["evidence"])
            add(
                "M5",
                "decimal_spacing",
                "low",
                "清洗日志记录的小数间距处理",
                [k],
                detail=entry,
            )

    missing = {
        s["block"]
        for s in (review or {}).get("sections", [])
        if "missing_prefix" in s["reasons"]
    }
    checked = Counter()
    for u in units:
        keys = [s["block"] for s in u["sources"]]
        for reason in u["review_reasons"]:
            family, anchor = reason, keys
            if reason == "possible_neighbor" and len(keys) == 1:
                anchor = neighbors.get(keys[0], keys)
            elif reason == "unpaired_resume":
                anchor = unpaired.get(blocks[keys[0]].evidence.page_idx, keys)
            elif reason == "missing_section_parent":
                anchor = [k for k in u["section_path"] if k in missing] or keys
            elif reason == "incomplete_section" and u["section"]:
                anchor = [u["section"]]
            elif reason in {"unresolved_boundary", "unverified_continued_table"}:
                matches = [
                    pair for pair in tables.values() if set(keys).intersection(pair)
                ]
                if len(matches) == 1:
                    family, anchor = "boundary", matches[0]
            add(
                "M6",
                reason,
                "medium" if u["role"] in READABLE else "low",
                "单元待核，禁止单独读取",
                keys,
                family=family,
                anchor=anchor,
                detail={"section_path": u["section_path"]},
            )
        if u["role"] not in READABLE:
            continue
        if (
            not u["section_path"]
            or u["section"] != u["section_path"][-1]
            or any(k not in blocks for k in u["section_path"])
        ):
            add("M7", "section_parent", "medium", "父章节不可定位", keys)
        if u["role"] == "term" and not u["term"]:
            add("M7", "ambiguous_term", "high", "术语名称或定义不完整", keys)
        if not u["text"].strip():
            add("M7", "empty_unit", "high", "缺少读取文本", keys)
        if DANGLING.search(u["text"].rstrip()):
            add("M7", "open_condition", "medium", "限制或数值未完结", keys)
        before = compact(_render(keys, source, incoming)[0])
        after = compact(u["text"])
        checked["readable"] += 1
        checked["term"] += int(u["role"] == "term")
        if before != after:
            add("M7", "source_text", "high", "读取串超出允许的格式变化", keys)
        for code, pattern in (
            ("quantity_unit", QUANTITY),
            ("condition_negation", CONTROL),
        ):
            tokens = pattern.findall(before)
            checked[code] += int(bool(tokens))
            if tokens != pattern.findall(after):
                add(
                    "M7",
                    code,
                    "high",
                    "原始数值、单位、否定或条件序列与读取串不符",
                    keys,
                )
    groups = aggregate(raw)
    return {
        "checked_units": dict(checked),
        "raw": raw,
        "groups": groups,
        "raw_count": len(raw),
        "group_count": len(groups),
        "risk_counts": dict(Counter(g["risk"] for g in groups)),
        "purposes": decide(units, groups),
    }


def ref_from_dict(e):
    return f"/pages/{e['page_idx']}/blocks/{e['block_idx']}"


def _isolated_margins(doc, original, data, review, root):
    """Only called after exact M5/M6 replay. Keep ambiguous layout failures."""
    roles = {"header", "footer", "page_number"}
    used = set(review["membership"])
    for link in doc.continuations:
        used.add(ref(link.current))
        if link.previous:
            used.add(ref(link.previous))
        used.update(ref(marker) for marker in link.markers)
    for u in data["units"]:
        used.update(u["section_path"])
    for edge in data["relations"]:
        used.update([edge["previous"], edge["current"], *edge.get("markers", [])])
    for page in data["pages"]:
        used.update(c["block"] for c in page["candidates"] if c["value"])
    eligible = {
        u["sources"][0]["block"]
        for u in data["units"]
        if u["role"] == "metadata"
        and u["status"] == "excluded"
        and len(u["sources"]) == 1
        and not u["text"]
        and not u["source_text"]
        and not u["section"]
        and not u["review_reasons"]
    } - used
    candidates = [
        p.page_idx
        for p in doc.pages
        if p.blocks
        and all(b.type in roles for b in p.blocks)
        and any(not b.fragments for b in p.blocks)
    ]
    try:
        blank = _blank_pages(doc, root, candidates)
    except (ValueError, RuntimeError, OSError):
        blank = {}
    isolated = set()
    for page, raw in zip(doc.pages, original.pages):
        body = [b.evidence.bbox for b in page.blocks if b.type not in roles]
        if not body and page.page_idx not in blank:
            continue
        for b, source in zip(page.blocks, raw.blocks):
            key = ref(b.evidence)
            if (
                key not in eligible
                or b.type not in roles
                or b != source
                or b.content
                or b.fragments
                or b.formulas
                or b.captions
                or b.footnotes
                or b.image_source
                or b.continues_prev
                or b.quality_flags
                or not b.evidence.bbox
            ):
                continue
            x, y, right, bottom = b.evidence.bbox
            # A masthead can have a taller logo between several text headers.
            logo = (
                b.type == "header"
                and right - x <= 0.15
                and bottom - y <= 0.08
                and page.page_idx == 0
                and sum(
                    1
                    for other in page.blocks
                    if other.type == "header"
                    and other.content
                    and other.evidence.bbox
                    and other.evidence.bbox[3] <= 0.17
                )
                >= 3
            )
            if not (x < right and bottom > y and (bottom - y <= 0.05 or logo)):
                continue
            if not (bottom <= 0.17 if b.type == "header" else y >= 0.88):
                continue
            if any(
                not box
                or (x < box[2] and right > box[0] and y < box[3] and bottom > box[1])
                for box in body
            ):
                continue
            isolated.add(key)
    return isolated


def check_gate(
    doc: Document,
    root: Path | None,
    artifact: dict | None,
    mode: str | None = None,
    *,
    checked_rows=False,
):
    """Retain the original report and bind gate decisions to the archived replay."""
    if (
        mode is None
        and isinstance(artifact, dict)
        and artifact.get("cleaner_mode") in ("legacy", "v2")
    ):
        mode = artifact["cleaner_mode"]
    qc = check_quality(doc, root)
    original = normalize(root) if qc["source_verified"] else None
    errors = []
    log = None
    structured, review = analyze(doc)
    if original is not None:
        for candidate in [mode] if mode else ["legacy", "v2"]:
            cleaned, changes = clean_with_log(original, candidate)
            expected, review = analyze(cleaned)
            if expected == doc:
                log = changes
                structured = expected
                break
        else:
            errors.append(
                (
                    "pipeline_mismatch",
                    "原始档案按指定模式重建的块、文字或章节不符",
                    [
                        ref(b.evidence)
                        for page, other in zip(doc.pages, expected.pages)
                        for b, old in zip(page.blocks, other.blocks)
                        if b != old
                    ],
                )
            )
            structured, review = analyze(doc)
    data = project(structured, review, checked_rows=checked_rows)
    if checked_rows:
        from .rowspan_proof import verify_pdf

        verify_pdf(root, structured, data)
    if mode:
        data["cleaner_mode"] = mode
    if fingerprint(artifact) != fingerprint(data):
        errors.append(
            (
                "semantic_mismatch",
                "语义文件缺失或来源、章节、关系、文本、模式与重建结果不符",
                [],
            )
        )
        supplied = artifact.get("units") if isinstance(artifact, dict) else None
        if isinstance(supplied, list):
            for i, u in enumerate(data["units"]):
                other = (
                    supplied[i]
                    if i < len(supplied) and isinstance(supplied[i], dict)
                    else {}
                )
                fields = [k for k, v in u.items() if k not in other or v != other[k]]
                if fields:
                    keys = [s["block"] for s in u["sources"]]
                    errors.append(
                        (
                            "unit_mismatch",
                            "与归档重建不符的字段 " + ", ".join(fields),
                            keys,
                        )
                    )
    if (
        original is not None
        and not errors
        and any(issue["code"] == "empty_fragments" for issue in qc["issues"])
    ):
        isolated = _isolated_margins(doc, original, data, review, root)
        for issue in qc["issues"]:
            if (
                issue["code"] == "empty_fragments"
                and ref_from_dict(issue["evidence"][0]) in isolated
            ):
                issue.update(
                    severity="WARNING",
                    code="verified_empty_margin",
                    message="原始边栏空块，位置已核，独立排除且无正文依赖",
                )
        qc = _report(doc, qc["issues"], verified=True)
    gate = inspect_units(structured, data, qc, original, log, errors, review)
    qc["gate"] = {
        "version": "1.0",
        "cleaner_mode": mode,
        "document_digest": fingerprint(doc.model_dump(mode="json")),
        "semantic_digest": fingerprint(artifact),
        **gate,
    }
    return qc


def _verified_snapshot(directory, quality_report, doc_dir):
    """Keep decisions and input in one verified snapshot, including legacy replay."""
    doc = Document.model_validate_json((directory / "structured.json").read_bytes())
    artifact = json.loads((directory / "semantic_units.json").read_bytes())
    saved = json.loads(quality_report.read_bytes())
    if not isinstance(artifact, dict) or not isinstance(saved, dict):
        raise TypeError("Invalid M6 or M7 report")
    mode = artifact.get("cleaner_mode")
    if mode not in (None, "legacy", "v2"):
        raise ValueError("Invalid M6 mode")
    if doc_dir is None:
        base = directory.parent.parent
        if base.name == "v2":
            base = base.parent
        doc_dir = base / "m3" / doc.document_sha256
    expected = check_gate(doc, doc_dir, artifact, mode)
    gate = expected["gate"]
    if "gate" not in saved and mode is None:
        # Old reports carry no decisions. Require a complete archive replay.
        expected.pop("gate")
    if (
        not expected["source_verified"]
        or expected["status"] == "FAILED"
        or fingerprint(saved) != fingerprint(expected)
        or any(
            g["risk"] == "high"
            and g["family"] in {"pipeline_mismatch", "semantic_mismatch"}
            for g in gate["groups"]
        )
    ):
        raise ValueError("M7 evidence or findings do not match structured document")
    return artifact, saved, gate


def read_verified(directory, quality_report, purpose, doc_dir):
    artifact, _, gate = _verified_snapshot(directory, quality_report, doc_dir)
    released = set(gate["purposes"][purpose]["released"])
    return [u for u in artifact["units"] if u["id"] in released]
