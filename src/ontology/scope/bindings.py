"""Evidence-bounded examples for reviewing O2 rules. Never persist downstream statements."""

import re
from collections import defaultdict

from ..support.ir.base import identifier
from .clauses import actions, measurements
from .o1_lite_contract import REF


def grid(text):
    """Expand rowspan and colspan, retaining the original physical cell coordinates."""
    cells = {}
    for r, row in enumerate(re.findall(r"<tr\b[^>]*>(.*?)</tr>", text, re.DOTALL), 1):
        col = 1
        for c, (attrs, body) in enumerate(
            re.findall(r"<t[dh]\b([^>]*)>(.*?)</t[dh]>", row, re.DOTALL), 1
        ):
            while (r, col) in cells:
                col += 1
            sizes = dict(re.findall(r'(rowspan|colspan)="(\d+)"', attrs))
            for i in range(int(sizes.get("rowspan", 1))):
                for j in range(int(sizes.get("colspan", 1))):
                    cells[r + i, col + j] = (body.strip(), r, c)
            col += int(sizes.get("colspan", 1))
        yield [cells[r, j] for j in sorted(k for i, k in cells if i == r)]


def plans(freq, method, stage, row):
    if ref := re.search(REF, freq):
        appendix = bool(re.match("附录", method))
        return [
            {
                "stage": stage,
                "row": row,
                "frequency": None,
                "sampling": [],
                "method": None if appendix else method,
                "alternatives": [] if appendix else method.split("或"),
                "reference": {
                    "code": ref[0],
                    "raw_cells": [freq, method] if appendix else [freq],
                    "status": "pending_verification",
                },
            }
        ]
    m = re.match(r"([^，]+后)，", freq)
    stage = m[1] if m else stage
    lanes = list(
        re.finditer(
            r"((?:[一二三四双]车道、)*[一二三四双]车道)[^，。]+?不少于(\d+)条测线", freq
        )
    )
    base = {
        "stage": stage,
        "method": method,
        "alternatives": method.split("或"),
        "row": row,
    }
    if re.fullmatch(r"[^0-9每检测]+(?:墙|腰|拱|脚|部|处)(?:、[^0-9每检测]+)+", freq):
        return [
            dict(
                **base,
                frequency=None,
                sampling=[],
                locations=freq.split("、"),
                frequency_raw=freq,
            )
        ]
    if not lanes:
        return [dict(**base, frequency=freq, sampling=freq.split("，"))]
    return [
        dict(
            **base,
            condition=l[1],
            frequency=l[0],
            minimum_lines=int(l[2]),
            shared=freq[lanes[-1].end() :],
        )
        for l in lanes
    ]


def inspections(e, rows, previous, parent):
    headers = [c[0] for c in rows[0]]
    data = rows[1:]
    if (
        len(headers) != 5
        or headers[1] not in ("检查项目", "检测项目", "检验项目")
        or headers[3:] != ["检查频率", "检查方法"]
    ):
        return
    caption = (parent or e).table_context.caption
    subject = re.sub(r"表\s*\d+\s*|实测项目", "", caption)
    stage = None
    if (
        previous
        and previous.section_path == e.section_path
        and (m := re.match(r"([^，]+?前)对", previous.quote))
    ):
        stage = m[1]
    grouped = defaultdict(list)
    for cells in data:
        if len(cells) == 5:
            grouped[cells[2][1:]].append(cells)
    for (row, col), group in grouped.items():
        _, metric, value, _, _ = group[0]
        name, _, unit = metric[0].partition("（")
        inspection = [
            p
            for cells in group
            for p in plans(cells[3][0], cells[4][0], stage, cells[3][1])
        ]
        for branch, raw in enumerate(value[0].split("；"), 1):
            op = re.search(r"≥|≤|不小于|±|符合设计|无|\+[\d.]+，-", raw)
            comparator = op[0] if op else "定性"
            if comparator.startswith("+"):
                comparator = "非对称偏差"
            deviations = re.fullmatch(r"([+]\d+)，(-\d+)", raw)
            magnitude = (
                raw[op.end() :].strip()
                if op and comparator in ("≥", "≤", "不小于")
                else raw[op.start() :]
                if comparator == "±"
                else raw
            )
            measure_unit = unit.rstrip("）") or None
            if measure_unit:
                magnitude = magnitude.removesuffix(measure_unit).strip()
            yield {
                "subject_evidence_id": (parent or e).id,
                "object_detail": raw[: op.start()] if comparator == "±" else "",
                "deviation": {"upper": deviations[1], "lower": deviations[2]}
                if deviations
                else None,
                "subject": subject,
                "parameter_or_action": name,
                "unit": measure_unit,
                "raw": raw,
                "value": magnitude,
                "comparator": comparator,
                "polarity": "absence" if comparator == "无" else "positive",
                "condition": raw[: op.start()]
                if op and comparator in ("≥", "≤")
                else "",
                "row": row,
                "column": col,
                "item": group[0][0][0],
                "branch": branch,
                "joint": "AND" if "；" in value[0] else None,
                "inspection": inspection,
                "context_ids": ([previous.id] if stage else [])
                + ([parent.id] if parent else []),
            }


# Each pattern ends inside one branch. No pooling of numbers, verbs or modality.
PATTERNS = [
    (
        "台车",
        "长度",
        r"台车的?长度(?P<modality>一般为)\s*(?P<value>\d+\s*m～\d+)\s*(?P<unit>m)",
        "range",
    ),
    (
        "台车",
        "长度",
        r"(?P<condition>[^，。；]+?隧道)台车长度(?P<modality>不应)大于\s*(?P<value>\d+)\s*(?P<unit>m)",
        "≤",
    ),
    ("混凝土", "浇筑速度", r"(?P<modality>应)控制混凝土浇筑速度", None),
    (
        "混凝土",
        "高差",
        r"(?P<condition>两侧|同一侧)混凝土(?:灌注|浇筑)面高差(?:(?P<modality>宜)控制在|不大于)\s*(?P<value>[\d.]+)\s*(?P<unit>m)(?:以内)?",
        "≤",
    ),
    (
        "混凝土",
        "使用完毕",
        r"(?P<condition>[\u4e00-\u9fff]{2,8}条件下)(?P<modality>一般要求)在(?P<value>\d+)\s*(?P<unit>h)内使用完毕",
        "≤",
    ),
    (
        "混凝土",
        "重新搅拌使用",
        r"(?P<condition>已经达到初凝的混凝土)，(?P<modality>不得)重新搅拌使用",
        None,
    ),
    (
        "混凝土",
        "养护",
        r"(?P<condition>洞口\d+\s*m范围内|掺加[^，；]+时，)?(?:混凝土的?)?养护(?:周期|时间)(?:不小于|(?P<modality>不得)短于)(?P<value>\d+)\s*(?P<unit>d)",
        "≥",
    ),
    (
        "拱墙混凝土",
        "拆模",
        r"(?P<condition>不承受荷载)的拱墙混凝土强度(?P<modality>应)达到(?P<value>[\d.]+)\s*(?P<unit>MPa)或达到(?P<design>[^；]+?)后方可拆模",
        "达到",
    ),
    ("底面", "清除", r"(?P<condition>仰拱和底板施工前)，清除[^。；]+", None),
    ("二衬台车", "选型", r"二衬台车(?P<modality>应)(?:具|支持)[^；。]+", None),
]


def branches(text):
    hits = list(measurements(text))
    hits.extend((text.index(item["raw"]), item) for item in actions(text))
    for subject, action, pattern, op in PATTERNS:
        for m in re.finditer(pattern, text):
            hits.append(
                (
                    m.start(),
                    dict(
                        subject=subject,
                        parameter_or_action=action,
                        raw=m[0],
                        comparator=op,
                        polarity="prohibition"
                        if m[0].find("不得重新") >= 0
                        else "positive",
                        **m.groupdict(),
                    ),
                )
            )
    for n, (offset, item) in enumerate(sorted(hits, key=lambda h: h[0]), 1):
        prefix = text[:offset].rsplit("；", 1)[-1]
        if item["parameter_or_action"] == "使用完毕" and (
            origin := re.search(r"([^，；。]+?后的混凝土)，", prefix)
        ):
            item["time_origin"] = origin[1]
        if item.get("design"):
            item["prerequisite"] = {
                "modality": item["modality"],
                "metric": "强度",
                "logic": "OR",
                "before": "拆模",
                "alternatives": [
                    {"value": item["value"], "unit": item["unit"]},
                    {"reference": item.pop("design")},
                ],
            }
            item.update(modality="后方可", polarity="conditional_permission")
        if item["parameter_or_action"] == "长度" and (
            qualifier := re.search(r"[\u4e00-\u9fff]+模板台车", text)
        ):
            item["subject_full"] = qualifier[0]
        if item["parameter_or_action"] in ("高差", "浇筑速度") and (
            context := re.search(r"[^，。；\s]+分层对称浇筑", prefix)
        ):
            item["process_context"] = context[0]
        yield dict(item, branch=n)


def examples(e, previous=None, parent=None):
    if e.table_context:
        rows = list(grid(e.quote))
        if parent:
            numbers = [
                re.match(r"表\s*([A-Z0-9.]+)", t.table_context.caption)
                for t in (e, parent)
            ]
            if (
                e.document_sha256 != parent.document_sha256
                or not e.table_context.is_continued
                or not all(numbers)
                or numbers[0][1] != numbers[1][1]
            ):
                raise ValueError("unrelated parent table")
            if rows[0][0][0].isdigit():
                # Inherit only headers, never renumber physical cells or bring in parent data.
                rows.insert(0, next(grid(parent.quote)))
        yield from inspections(e, rows, previous, parent)
        for cells in rows[1:]:
            if len(cells) != 3:
                continue
            _, factor, (body, row, col) = cells
            pieces = re.split(r"(?:^|；)(\d+)\.", body)
            for number, part in zip(["0", *pieces[1::2]], pieces[::2]):
                i = int(number)
                for b in branches(part):
                    yield dict(
                        b,
                        row=row,
                        column=col,
                        item=i,
                        factor=factor[0],
                        prevention_target=factor[0]
                        if rows[0][-1][0] == "预防措施"
                        and "发现" not in part
                        and "现象" not in part
                        else None,
                        logical_row=cells[0][0],
                        context_ids=[parent.id] if parent else [],
                    )
    else:
        yield from branches(e.quote)
        for m in re.finditer(
            r"((?:二次)?衬砌混凝土(?:施工|浇筑|养护)|仰拱及填充施工|混凝土浇筑)(应|宜)(?:采用|选用)(?:带有[^，]+?功能的|全液压[^，]+?的)?([^，；。]+?(?:台车|栈桥))",
            e.quote,
        ):
            yield {
                "subject": m[3],
                "parameter_or_action": m[1],
                "raw": m[0],
                "modality": m[2],
                "equipment_selection": True,
            }
        for m in re.finditer(r"(栈桥)有效跨度(应)不小于(\d+)\s*(m)", e.quote):
            yield {
                "subject": m[1],
                "parameter_or_action": "有效跨度",
                "raw": m[0],
                "modality": m[2],
                "value": m[3],
                "unit": m[4],
                "comparator": "≥",
            }
        for m in re.finditer(
            r"(台车)长度根据实际情况选择，常用的台车长度有([^，；]+)", e.quote
        ):
            yield {
                "subject": m[1],
                "parameter_or_action": "长度",
                "raw": m[0],
                "value": m[2],
                "unit": "m",
                "comparator": "常用示例",
                "verification": "reference_only",
            }
        for part in re.split("[。；]", e.quote):
            refs = re.findall(REF, part)
            if len(refs) == 1 and "《" in part and "应" in part:
                yield {
                    "subject": re.sub(r"^\d+(?:\.\d+)+\s*", "", part.split("应")[0]),
                    "parameter_or_action": "转引",
                    "raw": part,
                    "reference": refs[0],
                    "modality": "应",
                    "verification": "reference_only",
                }


def preview(selected, lite):
    scopes = {}
    by_id = {e.unit_id: e for e, _, _ in selected}
    parents = {
        h.unit_id: by_id[h.parent_id]
        for hs in lite.table_headers.values()
        for h in hs
        if h.parent_id
    }
    for e, s, reason in selected:
        if reason != "excluded" and "scope" in s.zones and "适用于" in e.quote:
            scopes[e.document_sha256] = {
                "raw": e.quote,
                "evidence_id": e.id,
                "exception": re.findall(r"除[^。]+?外", e.quote),
            }
    result = []
    previous = None
    for e, s, reason in selected:
        if (
            reason == "guaranteed"
            and e.fact_status == "normative_source"
            and "appendix" not in s.zones
        ):
            scope = scopes.get(e.document_sha256, {})
            local = []
            if previous and previous.document_sha256 != e.document_sha256:
                previous = None
            for b in examples(e, previous, parents.get(e.unit_id)):
                start = e.quote.index(b["raw"])
                if b.get("row"):
                    row = list(re.finditer(r"<tr\b.*?</tr>", e.quote, re.DOTALL))[
                        b["row"] - 1
                    ]
                    cell = list(
                        re.finditer(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row[0], re.DOTALL)
                    )[b["column"] - 1]
                    start = row.start() + cell.start(1) + cell[1].index(b["raw"])
                key = identifier(
                    "preview",
                    e.document_sha256,
                    e.result_sha256,
                    e.unit_id,
                    b.get("row"),
                    b.get("column"),
                    b.get("item"),
                    b.get("branch"),
                    b["subject"],
                    start,
                )
                data = {
                    "subject": None,
                    "condition": "",
                    "exception": scope.get("exception", []),
                    "polarity": "positive",
                    "modality": None,
                    "comparator": None,
                    "value": None,
                    "unit": None,
                    "inspection": [],
                    "branch": 1,
                }
                data.update(b)
                data["condition"] = data["condition"] or ""
                data.update(
                    id=key,
                    source_version=e.result_sha256,
                    document_sha256=e.document_sha256,
                    section_path=list(e.section_path),
                    status="rule_example_pending_review",
                    unit_id=e.unit_id,
                    span=[start, start + len(b["raw"])],
                    scope=scope,
                    evidence_ids=[e.id]
                    + b.get("context_ids", [])
                    + ([scope["evidence_id"]] if scope else []),
                    review=["strength_unstated"] if not data["modality"] else [],
                )
                if data.get("subject_role") == "pending" or any(
                    o["role"] == "pending" for o in data.get("objects", [])
                ):
                    data["review"].append("object_role_unresolved")
                if data.get("objects"):
                    data["review"].append("coordinated_objects")
                if data["comparator"] in ("≤", "≥", "<", ">") and str(
                    data["value"]
                ).startswith("±"):
                    data["review"].append("ambiguous_signed_limit")
                    data["comparator_raw"] = data["comparator"]
                    data["comparator"] = None
                if data["comparator"] == "range" and data["unit"]:
                    data["value"] = data["value"].replace(
                        " " + data["unit"] + "～", "～"
                    )
                if "初凝" in b["raw"] or "或" in b["raw"]:
                    data["logic_raw"] = b["raw"]
                if b["parameter_or_action"] == "养护" and b.get("prevention_target"):
                    data["review"].append("compare_general_curing")
                if "隧道" in data["condition"] and b["subject"] == "台车":
                    data["review"].append("scope_coordination")
                    data["priority_over"] = [
                        x["id"]
                        for x in local
                        if x["subject"] == "台车" and x["comparator"] == "range"
                    ]
                if (
                    b.get("row")
                    and data["parameter_or_action"] == "养护"
                    and data["condition"]
                    and not data.get("prevention_target")
                ):
                    data["priority_over"] = [
                        x["id"]
                        for x in local
                        if x["parameter_or_action"] == "养护"
                        and x["row"] == b["row"]
                        and not x["condition"]
                    ]
                for plan in data["inspection"]:
                    if plan.get("locations"):
                        data["review"].append("locations_not_frequency")
                    if plan.get("reference"):
                        data["review"].append("external_inspection_frequency_unknown")
                    if re.search("[:：]", plan.get("method") or ""):
                        data["review"].append("ambiguous_method_separator")
                if b.get("joint"):
                    data["joint_group"] = identifier(
                        "joint", e.document_sha256, e.unit_id, b["row"], b["column"]
                    )
                if b.get("inspection"):
                    data["indicator_definition"] = {
                        "name": b["parameter_or_action"],
                        "unit": b["unit"],
                    }
                local.append(data)
            result.extend(local)
        previous = e
    return scopes, result
