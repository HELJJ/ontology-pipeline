"""Deterministic discovery on current M6 units. No question bank or release authority."""

import re
from collections import defaultdict
from html import unescape
from pathlib import Path

from .o3 import checked_anchors, clean, digest, generic, guard_batch, table_audit


def plain(x):
    return unescape(re.sub("<[^>]+>", "", x)).strip()


def rows(text):
    """Map physical cells to logical columns, preserving rowspan and colspan."""
    occupied = {}
    for ri, row in enumerate(
        re.finditer(r"<tr\b[^>]*>(.*?)</tr>", text, re.IGNORECASE | re.DOTALL)
    ):
        items = []
        col = 0
        for cell in re.finditer(
            r"<t[dh]\b([^>]*)>(.*?)</t[dh]>", row[1], re.IGNORECASE | re.DOTALL
        ):
            while occupied.get(col, 0) > ri:
                col += 1
            attrs = {
                k.lower(): int(v)
                for k, v in re.findall(
                    r"""(rowspan|colspan)\s*=\s*['"]?(\d+)""", cell[1], re.IGNORECASE
                )
            }
            cols = list(range(col, col + min(1024, max(1, attrs.get("colspan", 1)))))
            for c in cols:
                occupied[c] = ri + attrs.get("rowspan", 1)
            items.append(
                {
                    "columns": cols,
                    "text": plain(cell[2]),
                    "span": [row.start(1) + cell.start(2), row.start(1) + cell.end(2)],
                }
            )
            col += len(cols)
        if items:
            yield ri, items


def coverage(text, blocks, spans, notes=()):
    cells = table_audit(text, spans)
    logical = list(rows(text))
    columns = defaultdict(list)
    for i, cell in enumerate(cells):
        r, c = cell["row"], cell["cell"]
        cols = [c]
        if r < len(logical) and c < len(logical[r][1]):
            cols = logical[r][1][c]["columns"]
        cell["columns"] = cols
        for col in cols:
            columns[col].append(i)
    annotations = []
    for i, block in enumerate(blocks):
        for field in ("footnotes", "notes"):
            for j, note in enumerate(block.get(field, [])):
                raw = note.get("content") if isinstance(note, dict) else note
                annotations.append(
                    {
                        "block": i,
                        "field": field,
                        "index": j,
                        "text": raw,
                        "cited": any((i, field, j) == k for k in notes),
                    }
                )
    return {
        "cells": cells,
        "columns": [
            {
                "column": k,
                "cells": len(v),
                "cited": sum(cells[i]["cited"] for i in v),
                "uncited": [i for i in v if not cells[i]["cited"]],
            }
            for k, v in sorted(columns.items())
        ],
        "annotations": annotations,
        "review_notes": any(not n["cited"] for n in annotations),
        "unparsed": not cells,
    }


def discover(units, cited=None, *, gaps=None):
    """Propose grounded questions even for unbound units. No assignment of O2 IDs."""
    cited = cited or {}
    guard_batch(units)
    from .o3_evidence import LOCAL, MEASURE, STANDARD, enrich, excerpt, heading_text
    from .o3_inventory import scope_reason

    if gaps is None:
        gaps = []
    candidates = []
    supplemental = []

    def discover_unit(uid, source):
        unit = source["unit"]
        text = source["source_text"]
        name = Path(source["filename"]).stem
        number = unit["number"]
        for group in source.get("continuations", []):
            if not group["verified"]:
                gaps.append(
                    {
                        "unit_id": uid,
                        "reason": "unverified_continuation",
                        "group": group,
                    }
                )
        section = heading_text(source)
        if not section:
            gaps.append({"unit_id": uid, "reason": "unverified_section_path"})
            return
        case = "事故案例" in name
        process = "相关工序" in name
        if scope_reason(source):
            return

        def emit(kind, prompt, span, context=(), extra=()):
            a, b = span
            if any(lo <= a and b <= hi for lo, hi in cited.get(uid, [])):
                return
            raw = text[a:b]
            if not plain(raw):
                return
            try:
                generic(prompt)
                anchors = checked_anchors(source, span, raw)
                dependencies = [
                    {
                        "span": loc,
                        "quote": text[slice(*loc)],
                        "anchors": checked_anchors(source, loc, text[slice(*loc)]),
                    }
                    for loc in context
                ]
                dependencies.extend(excerpt(source, loc, role) for loc, role in extra)
            except ValueError as exc:
                gaps.append({"unit_id": uid, "span": span, "reason": str(exc)})
                return
            location = section or number or anchors[0]["block"]
            if case:
                location = section.removeprefix(name + " / ").split("（")[0]
            elif process:
                location = section.split(" (")[0]
            else:
                location = number or anchors[0]["block"]
                if "附录" in section:
                    location = text.splitlines()[0]
                elif unit["role"] == "table":
                    location = text.split("<table")[0].strip().splitlines()[-1]
                else:
                    clause = re.match(r"^(\d+(?:\.\d+)+)\s", raw)
                    if clause:
                        location = clause[1]
            if re.fullmatch(r"[\d.]+", location):
                location = f"第{location}节"
            evidence = {
                "document_sha256": source["document_sha256"],
                "result_sha256": source["result_sha256"],
                "unit_id": uid,
                "span": span,
                "anchors": anchors,
                "context": dependencies,
            }
            candidates.append(
                {
                    "candidate_id": digest([evidence, kind]),
                    "status": "needs_o2_review",
                    "question_type": kind,
                    "question": f"《{name}》{location}中，{prompt}？",
                    "expected_answer": {
                        "verbatim": raw,
                        "currency": "unknown",
                        "source": source["filename"],
                    },
                    "fact_policy": "informative_reference"
                    if kind == "appendix_reference"
                    else "case_pending_verification"
                    if case
                    else "process_source"
                    if process
                    else "source_only",
                    "evidence": evidence,
                }
            )
            q = enrich(candidates[-1], source, units)
            for reason in q.get("gaps", []):
                gaps.append(
                    {
                        "unit_id": uid,
                        "candidate_id": q["candidate_id"],
                        "reason": reason,
                    }
                )

        if unit["role"] == "table":
            appendix = "附录" in section or bool(re.search(r"表\s*A\.", text))
            for table in re.finditer(
                r"<table\b[^>]*>.*?</table>", text, re.IGNORECASE | re.DOTALL
            ):
                caption = text[: table.start()].rstrip().splitlines()
                extra = []
                if caption and re.match(r"^表\s*(?:A\.)?\d+", caption[-1]):
                    stop = len(text[: table.start()].rstrip())
                    extra.append(([stop - len(caption[-1]), stop], "caption"))
                    # Only attach timing explicitly referring to this adjacent table.
                    label = re.match(r"^表\s*(?:A\.)?\d+", caption[-1])[0]
                    start = extra[0][0][0]
                    for src in unit["sources"]:
                        lo, hi = src["span"]
                        if (
                            src["type"] != "text"
                            or hi > start
                            or text[hi:start].strip()
                        ):
                            continue
                        lead = text[lo:hi]
                        if re.search(
                            r"(?:前|后|时)[^。；]*(?:检测|检查|验收|测量)", lead
                        ) and [clean(m[1]) for m in LOCAL.finditer(lead)] == [
                            clean(label)
                        ]:
                            extra.append(([lo, hi], "inspection_timing"))
                if appendix and not extra:
                    gaps.append(
                        {"unit_id": uid, "reason": "unverified_appendix_caption"}
                    )
                    continue
                header, carry = {}, {}
                for ri, items in rows(table[0]):
                    for item in items:
                        item["span"] = [x + table.start() for x in item["span"]]
                    if ri == 0 or (
                        ri == 1
                        and any(re.search("车道|作业线", x["text"]) for x in items)
                    ):
                        for item in items:
                            for col in item["columns"]:
                                header.setdefault(col, []).append(item)
                        continue
                    for item in items:
                        for col in item["columns"]:
                            carry[col] = item
                    subject = carry.get(2 if appendix else 1)
                    if not subject or not subject["text"] or len(subject["text"]) > 42:
                        continue
                    for item in items:
                        col = item["columns"][0]
                        if col < 2 or col not in header or not item["text"]:
                            continue
                        title = "、".join(h["text"] for h in header[col])
                        if not title or item["text"] in ("—", "-", "/"):
                            continue
                        context = [subject["span"], *(h["span"] for h in header[col])]
                        more = list(extra)
                        if 0 in carry and any(
                            h["text"] == "类型" for h in header.get(0, [])
                        ):
                            more.append((carry[0]["span"], "applicable_types"))
                        if STANDARD.search(item["text"]) or "附录" in item["text"]:
                            more.extend(
                                (other["span"], "reference_context")
                                for other in items
                                if other is not item
                                and (
                                    STANDARD.search(other["text"])
                                    or "附录" in other["text"]
                                )
                            )
                        if appendix:
                            if not re.search(
                                "二衬作业线|仰拱作业线|防排水作业线", title
                            ):
                                continue
                            emit(
                                "appendix_reference",
                                f"{title}对{subject['text']}给出了什么配置建议",
                                item["span"],
                                context,
                                more,
                            )
                        else:
                            emit(
                                "table_lookup",
                                f"{subject['text']}的{title}如何规定",
                                item["span"],
                                context,
                                more,
                            )
            return
        for i, src in enumerate(unit["sources"]):
            a, b = src["span"]
            raw = text[a:b].strip()
            if not raw or len(raw) < 7:
                continue
            label = re.sub(r"^[\d.、\s—-]+", "", raw).split("：")[0]
            if case:
                if len(label) < len(raw) and len(label) <= 35:
                    emit(
                        "case_repair"
                        if re.search("整改|措施", section)
                        else "case_risk",
                        f"该案例如何描述“{label}”",
                        [a, b],
                    )
            elif process:
                if len(label) < len(raw) and len(label) < 18:
                    emit("process", f"该工序的“{label}”具体指什么", [a, b])
            elif unit["role"] in ("clause", "body"):
                match = re.match(
                    r"^([\u4e00-\u9fff、（）]{2,30}?)(不得|严禁|不应|必须|应|宜|可采用)",
                    label,
                )
                if match:
                    kind = (
                        "prohibition"
                        if match[2] in ("不得", "严禁", "不应")
                        else "requirement"
                    )
                    aspect = next(
                        (
                            x
                            for x in (
                                "材料",
                                "温控",
                                "安全通行",
                                "拼装结构",
                                "浇筑功能",
                                "工作载荷",
                                "空洞预防",
                                "电机控制",
                                "距离感应",
                                "喷头",
                                "搭接宽度",
                            )
                            if x in raw
                        ),
                        "",
                    )
                    target = (
                        match[1]
                        if not aspect or aspect in match[1]
                        else f"{match[1]}的{aspect}"
                    )
                    if not aspect:
                        focus = re.match(
                            r"(?:采用|自带|具备)([\u4e00-\u9fff]{2,10}?(?:功能|系统))",
                            label[match.end() :],
                        )
                        if focus and "、" not in label[match.end() :]:
                            target += f"的{focus[1]}"
                    emit(kind, f"对{target}有哪些要求或限制", [a, b])
                elif unit["role"] == "clause" and src["type"] == "text":
                    # A subject, condition or introductory sentence can precede
                    # the modal/comparator. Keep the entire source and branch order.
                    if any(
                        q["evidence"]["unit_id"] == uid
                        and q["evidence"]["span"][0] <= a
                        and b <= q["evidence"]["span"][1]
                        for q in candidates
                    ):
                        continue
                    before = len(candidates)
                    imperative = re.match(
                        r"^([^，。；]{2,35}?(?:前|后|时))，?(?:清除|清理|防止|保护|封堵|预留|检查|拆除|设置|安装|排除|保持)",
                        label,
                    )
                    classification = re.match(r"^(.+?)(?:可)?分为.+[类型][：:]$", raw)
                    if classification:
                        topic = re.sub(r"^[\d.\s]+", "", classification[1])
                        emit(
                            "classification",
                            f"{topic}如何分类，各类一般包括哪些设备",
                            [a, b],
                        )
                    elif imperative:
                        emit("requirement", f"{imperative[1]}有哪些操作要求", [a, b])
                    elif LOCAL.search(raw):
                        subject = re.split(r"见图|见表|应符合表", label)[0].strip()
                        if subject:
                            emit("reference", f"{subject}应查阅哪一项图表依据", [a, b])
                    elif MEASURE.search(raw) or re.search(
                        r"应|宜|必须|不得|严禁", label
                    ):
                        label = label.removeprefix("\\-").strip()
                        subject = re.split(
                            r"[。，；：]|不小于|不大于|不应|应|宜|一般为|达到|根据|采用|规整",
                            label,
                        )[0]
                        context = []
                        if raw.startswith("\\-"):
                            for prev in reversed(unit["sources"][:i]):
                                head = text[slice(*prev["span"])]
                                if head.startswith("\\-"):
                                    continue
                                offset = head.rfind("——")
                                if head.endswith((":", "：")) and offset >= 0:
                                    context = [
                                        (
                                            [prev["span"][0] + offset, prev["span"][1]],
                                            "subheading",
                                        )
                                    ]
                                break
                            if not context:
                                gaps.append(
                                    {
                                        "unit_id": uid,
                                        "span": [a, b],
                                        "reason": "orphan_subitem",
                                    }
                                )
                                continue
                        if 1 < len(subject) <= 48 and not raw.endswith((":", "：")):
                            prompt = (
                                "各适用情形的控制要求和数值分别是什么"
                                if MEASURE.search(raw)
                                else "有哪些施工要求"
                            )
                            emit(
                                "requirement",
                                f"关于{subject}，{prompt}",
                                [a, b],
                                extra=context,
                            )
                    if len(candidates) > before:
                        supplemental.append(candidates.pop())

    for uid, source in units.items():
        discover_unit(uid, source)
    candidates.extend(supplemental)
    groups = defaultdict(list)
    tables = {
        q["evidence"]["unit_id"]
        for q in candidates
        if q["question_type"] == "appendix_reference"
    }
    for uid, row in units.items():
        if (
            uid not in tables
            and row["unit"]["role"] == "table"
            and re.match(r"表\s*A\.", row["source_text"])
        ):
            gaps.append(
                {
                    "unit_id": uid,
                    "reason": "appendix_coverage_unverified",
                    "observed_rows": len(list(rows(row["source_text"]))),
                }
            )
    for q in candidates:
        groups[clean(q["question"])].append(q)
    for group in groups.values():
        if len(group) > 1:
            for q in group:
                if q["status"] != "blocked_dependency":
                    q["status"] = "ambiguous_question"
                q["same_answer"] = (
                    len({clean(x["expected_answer"]["verbatim"]) for x in group}) == 1
                )
                q["adjudication_reason"] = (
                    "shared_type_no_row_mapping"
                    if any(
                        c.get("role") == "applicable_types"
                        for c in q["evidence"]["context"]
                    )
                    else "same_question"
                )
                q["other_candidates"] = [x["candidate_id"] for x in group if x is not q]
    return candidates
