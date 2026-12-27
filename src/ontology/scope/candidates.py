"""Propose typed roles from structural evidence, never a cross product of mentions."""

import re
from collections import defaultdict

from .bindings import grid


def candidates(selected, lite, bindings, proposals=()):
    mentions = []
    links = []
    grouped = defaultdict(list)
    for b in bindings:
        grouped[b["unit_id"]].append(b)
    selected_units = {e.unit_id: e for e, _, reason in selected if reason != "excluded"}
    evidence = {e.id: e for e in selected_units.values()}
    for proposal in proposals:
        role = proposal["merge_role"]
        if not role or role == "设备":
            continue
        for obs in proposal["observations"]:
            e = evidence[obs["evidence_id"]]
            word = (
                obs["example"].split("（")[0]
                if proposal["candidate"] == "检查项目"
                else obs["example"]
                if role == "质量偏差"
                else proposal["candidate"]
            )
            if word:
                mentions.append(
                    (
                        role,
                        word,
                        e,
                        "表头",
                        {
                            "header": proposal["candidate"],
                            "row": obs["row"],
                            "column": obs["column"],
                        },
                    )
                )
    for w in lite.terms_and_keywords.values():
        for t in w.terms:
            e = selected_units.get(t["unit_id"])
            if not e or t["definition_id"] not in selected_units:
                continue
            for suffix, role in (
                ("车|仪|设备|机械手", "设备"),
                ("衬砌", "构件"),
                ("注浆", "工序"),
            ):
                if re.search("(" + suffix + ")$", t["label"]):
                    mentions.append(
                        (
                            role,
                            t["label"],
                            e,
                            "术语",
                            {"definition_id": t["definition_id"]},
                        )
                    )
    sections = defaultdict(list)
    for e in selected_units.values():
        sections[e.document_sha256, e.section_path].append(e)

    for e in selected_units.values():

        def link(left, verb, right, basis, e=e, **context):
            (a, x), (b, y) = left, right
            if not x or not y or x not in e.quote or y not in e.quote:
                raise ValueError((e.unit_id, left, verb, right))
            for role, word in (left, right):
                mentions.append((role, word, e, basis, context))
            links.append((a, verb, b, x, y, e, basis, context))

        if e.fact_status == "case_pending_verification":
            for m in re.finditer(
                r"([^，。；：]+不足)，([^，。；]+)，导致([^，。；]+)", e.quote
            ):
                for effect in m[3].split("、"):
                    link(
                        ("质量偏差", m[1] + "，" + m[2]),
                        "导致",
                        ("质量偏差", effect),
                        "案例归因待核",
                        case_id=e.section_path[0],
                        raw=m[0],
                    )
            continue
        if e.fact_status == "process_source":
            for m in re.finditer(
                r"利用([^，]+台车)，(绑扎)(钢筋)(（如有）)，(浇筑)([^，。]+混凝土)",
                e.quote,
            ):
                link(("工序", m[5]), "使用设备", ("设备", m[1]), "工序描述", raw=m[0])
                link(
                    ("工序", m[2]),
                    "使用材料",
                    ("材料", m[3]),
                    "工序描述",
                    condition=m[4],
                    raw=m[0],
                )
                link(("工序", m[5]), "使用材料", ("材料", m[6]), "工序描述", raw=m[0])
                seq = sections[e.document_sha256, e.section_path]
                seq = seq[: seq.index(e) + 1]
                if re.search(
                    "初期支护变形基本稳定后.*铺设.*防水板.*二次衬砌",
                    "".join(x.quote for x in seq),
                ):
                    other = next(
                        x for x in seq if "铺设" in x.quote and "防水板" in x.quote
                    )
                    ids = [x.id for x in seq]
                    mentions.append(
                        ("工序", "铺设", other, "工序顺序", {"evidence_ids": ids})
                    )
                    links.append(
                        (
                            "工序",
                            "前置于",
                            "工序",
                            "铺设",
                            m[5],
                            e,
                            "同节列序待核",
                            {
                                "evidence_ids": ids,
                                "domain_evidence_id": other.id,
                                "condition": "初期支护变形基本稳定后",
                                "raw": m[0],
                                "preceding_quote": other.quote,
                            },
                        )
                    )
            continue
        if "附录" in e.section_path[0]:
            continue
        if e.table_context:
            rows = list(grid(e.quote))
            for header, r, c in rows[0]:
                if re.search(r"[（(][^）)]+[）)]$", header):
                    mentions.append(
                        (
                            "指标",
                            header,
                            e,
                            "表头",
                            {"row": r, "column": c, "header": header},
                        )
                    )
            heads = [x[0] for x in rows[0]]
            if "机械名称" in heads:
                col = heads.index("机械名称")
                for cells in rows[len(e.table_context.headers) :]:
                    if len(cells) > col:
                        word, r, c = cells[col]
                        mentions.append(
                            (
                                "设备",
                                word,
                                e,
                                "表头",
                                {"row": r, "column": c, "header": heads[col]},
                            )
                        )
            if heads[1:] == ["常见问题", "预防措施"]:
                for cells in rows[1:]:
                    problem, r, _ = cells[1]
                    for m in re.finditer(
                        r"(衬砌)(?:背后不密贴或存在|混凝土)(空洞|裂缝)", problem
                    ):
                        link(
                            ("构件", m[1]),
                            "可能出现",
                            ("质量偏差", m[2]),
                            "问题列",
                            row=r,
                            raw=problem,
                        )
                    for item in re.split(r"(?:^|；)\d+\.", cells[2][0]):
                        if "裂缝" in problem and "养护时间" in item:
                            link(
                                ("工序", "养护"),
                                "预防",
                                ("质量偏差", problem),
                                "预防措施列",
                                row=r,
                                raw=item,
                            )
                        if "不密贴" in problem and re.search(
                            "对.+不密贴现象，.+进行充填注浆", item
                        ):
                            link(
                                ("工序", "充填注浆"),
                                "处置",
                                ("质量偏差", "不密贴"),
                                "异常后处理",
                                row=r,
                                raw=item,
                            )
        for b in grouped[e.unit_id]:
            raw = b["raw"]
            req = ("要求", raw)
            action = b["parameter_or_action"]
            subject = b["subject"]
            ctx = {
                "binding_id": b["id"],
                "row": b.get("row"),
                "column": b.get("column"),
                "item": b.get("item"),
                "branch": b.get("branch"),
                "factor": b.get("factor"),
                "raw": raw,
                "evidence_ids": b["evidence_ids"],
            }
            for m in re.finditer(
                r"([^，；]+台车)应(具备|具有|支持)([^，；]+?浇筑)功能", raw
            ):
                link(("设备", m[1]), m[2], ("工序", m[3]), "设备功能谓词", **ctx)
            if "reference" in b:
                link(req, "转引", ("依据", b["reference"]), "未核被引正文", **ctx)
                continue
            source = re.match(r"\d+(?:\.\d+)+|表\s*\d+(?:（续）)?", e.quote)
            if b.get("verification") == "reference_only":
                continue
            if source:
                link(
                    ("依据", source[0]),
                    "规定",
                    req,
                    "本文件条表",
                    document=lite.document_types[e.document_sha256].basis,
                    **ctx,
                )
            if b["inspection"]:
                metric = ("指标", action)
                link(req, "限定参数", metric, "检查项目列", **ctx)
                if subject in e.quote:
                    link(req, "适用构件", ("构件", subject), "实测项目标题", **ctx)
                for p in b["inspection"]:
                    test = ("检验", p["method"])
                    detail = dict(ctx, plan=p, metric=action)
                    link(req, "绑定检验", test, "检查方法列", **detail)
                    link(test, "核查指标", metric, "同行项目与方法", **detail)
                    if subject in e.quote:
                        link(
                            test,
                            "检测对象",
                            ("构件", subject),
                            "实测项目标题",
                            **detail,
                        )
            else:
                if b.get("equipment_selection"):
                    link(
                        ("工序", action),
                        "使用设备",
                        ("设备", subject),
                        "选用谓词",
                        **ctx,
                    )
                    link(req, "约束工序", ("工序", action), "选用谓词", **ctx)
                if subject in raw or subject in b.get("factor", ""):
                    role = (
                        "设备"
                        if re.search("台车|栈桥", subject)
                        else "构件"
                        if subject == "底面"
                        else "材料"
                    )
                    if action in ("养护", "拆模"):
                        role = "构件"
                    link(req, "适用" + role, (role, subject), "分项受约束对象", **ctx)
                if action in ("高差", "长度", "浇筑速度", "有效跨度"):
                    link(req, "限定参数", ("指标", action), "分句指标", **ctx)
                elif action in ("养护", "清除", "拆模", "重新搅拌使用"):
                    link(req, "约束工序", ("工序", action), "分句动作", **ctx)
                    if (
                        subject in raw or subject in b.get("factor", "")
                    ) and action in ("养护", "清除", "拆模"):
                        link(
                            ("工序", action),
                            "作用于",
                            ("构件", subject),
                            "分句动作对象",
                            **ctx,
                        )
    return mentions, links


def boundary_proposals(selected, lite):
    """Open vocabulary. Propose groups from column semantics before role consolidation."""
    groups = defaultdict(list)
    terms = {t["unit_id"]: t for w in lite.terms_and_keywords.values() for t in w.terms}
    for e, section, reason in selected:
        if reason == "excluded" or "appendix" in section.zones:
            continue
        if t := terms.get(e.unit_id):
            groups[("术语", t["label"])].append(
                {
                    "evidence_id": e.id,
                    "definition_id": t["definition_id"],
                    "example": t["label"],
                }
            )
        if not e.table_context:
            continue
        rows = list(grid(e.quote))
        depth = len(e.table_context.headers)
        for j, (header, _, _) in enumerate(rows[depth - 1]):
            if header in ("序号", "项次"):
                continue
            for row in rows[depth:]:
                if len(row) <= j:
                    continue
                value, r, c = row[j]
                if value and value != "-":
                    groups[("列", header)].append(
                        {
                            "evidence_id": e.id,
                            "row": r,
                            "column": c,
                            "example": value[:60],
                        }
                    )
    for (source, name), occurrences in groups.items():
        role = None
        if source == "列":
            if name == "机械名称":
                role = "设备"
            elif name == "常见问题":
                role = "质量偏差"
            elif name == "检查项目" or re.search(r"[（(][^）)]+[）)]$", name):
                role = "指标"
        yield {
            "source": source,
            "candidate": name,
            "merge_role": role,
            "decision": "propose_merge" if role else "review_separately",
            "observations": occurrences,
        }
