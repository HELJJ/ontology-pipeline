"""Offline, extractive claim contract. A pass never certifies entailment."""

import re
from copy import deepcopy

from stage4.answer import nonempty

CASE = re.compile(r"案例|事故|调查报告|事例|个案")
GENERAL = re.compile(r"一般|通常|普遍|所有|平均|统计|通用|一律|常规")
NORM = re.compile(r"应采取|管控要求|应如何|必须|是否应|有何要求")
ATTRIBUTION = re.compile(r"哪[个起一座]|何处|谁|责任主体|属于|归属")
DEFINITION = re.compile(r"[“「《](.+?)[”」》]的?定义")
TABLE_ROW = re.compile(r"<tr\b[^>]*>.*?</tr>", re.DOTALL | re.IGNORECASE)


def gaps(q, claim):
    """Unproven case links must remain explicit and cannot count as resolved."""
    norm = NORM.search(q)
    if norm:
        yield norm[0], "只有本块的局部记录，缺少证明普遍要求的适用规范原件。"
    for role in re.findall(
        r"施工方|建设单位|施工单位|监理方|监理单位|责任方|承包商", q
    ):
        if role not in claim:
            yield role, "摘录描述了行为，但未直接指明题中主体，无法确定归属。"


def conditions(q):
    return re.findall(r"[\u4e00-\u9fff]{2}工况|每次|超标|未施作|未完成|不合格", q)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def case_block(b):
    # A warning signal only. Never use the filename to assert an identity.
    return bool(
        CASE.search(b["file"])
        or re.search(
            r"事发|事故发生|该[^\n，。]{0,5}(?:隧道|工程|公司)|施工单位为|造成人员",
            b["text"],
        )
    )


def topics(q):
    """Conservative lower bound on explicit parallel objects; not a parser."""
    last = re.split(r"[，？。；]", q.rstrip("？。"))[-1]
    stem = re.split(r"(?:应与|应当|是多少|分别|如何|是什么)", last)[0]
    stem = re.split(r"作为|进行|的|、", stem)[-1]
    parts = re.split(r"和|以及|及", stem)
    if len(parts) > 1 and all(2 <= len(p) <= 14 for p in parts):
        # Reduce a left-hand nominal phrase to its head for mechanical coverage.
        parts[0] = re.sub(
            r"^.*?(厚度|横坡|宽度|深度|长度|高度|温度|强度)$", r"\1", parts[0]
        )
        return list(dict.fromkeys(parts))
    return []


def anchored(topic, text):
    # Unit and grade notation are only format checks, not value judgments.
    patterns = {
        "厚度": r"\d+(?:\.\d+)?\s*(?:mm|cm|m|毫米|厘米|米)厚",
        "强度等级": r"\b[Cc]\d{2,3}(?!\d)|[^\x00-\x7f]C\d{2,3}(?!\d)",
    }
    return topic in text or (topic in patterns and re.search(patterns[topic], text))


def outcome(items):
    states = {x["state"] for x in items}
    if states == {"supported"}:
        return "answer"
    if "supported" in states:
        return "partial"
    return "clarify" if "clarify" in states else "missing"


def verify(packet, answer):
    a = deepcopy(answer)
    q = packet["question"]
    blocks = {b["id"]: b for b in packet["top5"]}
    require(len(blocks) == len(packet["top5"]) == 5, "Top5")
    require(
        set(a) == {"items", "status"} and type(a["items"]) is list and a["items"],
        "schema",
    )
    items = a["items"]
    required = topics(q)
    require(
        all(any(i["topic"] == part for i in items) for part in required),
        "omitted topic",
    )
    require(len({i["topic"] for i in items}) == len(items), "duplicate topic")
    for item in items:
        topic = item["topic"]
        require(nonempty(topic) and topic in q, "topic")
        if item["state"] != "supported":
            require(
                set(item) == {"topic", "state", "reason"}
                and item["state"] in ("missing", "clarify")
                and nonempty(item["reason"]),
                "gap",
            )
            continue
        require(
            set(item) == {"topic", "state", "scope", "quote", "refs"}
            and nonempty(item["quote"])
            and type(item["refs"]) is list
            and item["refs"],
            "claim",
        )
        refs = item["refs"]
        for ref in refs:
            require(
                set(ref) == {"id", "quote"}
                and ref["id"] in blocks
                and nonempty(ref["quote"]),
                "ref",
            )
            b = blocks[ref["id"]]
            require(ref["quote"] in b["text"], "nonliteral")
            ref.update(file=b["file"], location=b["location"])
        claim = item["quote"]
        require(claim in refs[0]["quote"], "unquoted claim")
        require(all(token in claim for token in conditions(q)), "condition absent")
        require(not claim.strip().endswith(("：", ":")), "heading only")
        if topic in required:
            require(anchored(topic, claim), "parallel topic absent from claim")
        case = any(case_block(blocks[r["id"]]) for r in refs)
        require(item["scope"] in ("case", "source"), "scope")
        if case or item["scope"] == "case":
            require(
                item["scope"] == "case" and len({r["id"] for r in refs}) == 1,
                "case scope",
            )
            require(
                not GENERAL.search(q) and not ATTRIBUTION.search(q),
                "case extrapolation",
            )
            for missing, _ in gaps(q, claim):
                require(
                    any(
                        g["topic"] == missing and g["state"] == "missing" for g in items
                    ),
                    "case gap unreported",
                )
            item["limit"] = "仅为本块记录，未核实具体事件归属或普遍适用性。"
        b = blocks[refs[0]["id"]]
        rows = TABLE_ROW.findall(b["text"])
        if rows and any(claim in row or row in claim for row in rows):
            cited = [r["quote"] for r in refs if r["id"] == b["id"]]
            require(
                any(rows[0] in s for s in cited)
                and any(
                    (claim in row or row in claim) and row in refs[0]["quote"]
                    for row in rows[1:]
                ),
                "table context",
            )
        definition = DEFINITION.search(q)
        if definition:
            require(
                definition[1] in claim and "\n" in claim and "。" in claim,
                "definition context",
            )
    require(a["status"] == outcome(items), "inconsistent status")
    require(
        len({i["refs"][0]["id"] for i in items if i.get("scope") == "case"}) <= 1,
        "case join",
    )
    return a
