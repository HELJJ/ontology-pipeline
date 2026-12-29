"""Local structural proposals. No network, model, ontology or CQ routing."""

import re
from collections import Counter
from uuid import uuid4

from .o1_lite import write
from .o3 import digest, guard_batch, require

KINDS = ("object", "metric", "role", "dimension", "value", "qualifier")
PARTS = ("terms", "aliases", "redirects", "value_normalization", "unit_rules")
UNITS = {
    "mm": ("length", "1"),
    "cm": ("length", "10"),
    "m": ("length", "1000"),
    "MPa": ("pressure", "1"),
    "%": ("ratio", "0.01"),
    "℃": ("temperature", "1"),
    "h": ("time", "3600"),
    "d": ("time", "86400"),
    "台": ("count", "1"),
}
OPS = {
    "不应小于": "ge",
    "不宜小于": "ge",
    "不得小于": "ge",
    "不少于": "ge",
    "不应大于": "le",
    "不得大于": "le",
    "不宜大于": "le",
    "不应超过": "le",
    "不宜超过": "le",
    "小于": "lt",
    "大于": "gt",
    "低于": "lt",
    "≤": "le",
    "≥": "ge",
    "±": "symmetric",
    "～": "range",
}


def issue(registry, kind):
    require(kind in KINDS, "invalid kind")
    eid = uuid4().hex
    require(eid not in registry, "reused identity")
    registry[eid] = kind
    return eid


def seed(data, out):
    registry = {}
    terms = {}
    proposals = {}
    trial = []

    def scan(uid, row):
        u = row["unit"]
        scope = row["scope"]
        t = u["text"]

        def add(kind, label, rule, parent=None):
            label = label.strip()
            if not label or len(label) > 32 or label not in t:
                return
            key = (digest(scope), kind, label, parent)
            if key not in terms:
                terms[key] = {
                    "elem_id": issue(registry, kind),
                    "kind": kind,
                    "label": label,
                    "scope": scope,
                    "status": "pending",
                    "basis": [],
                    "parent_dimension_id": parent,
                }
            item = terms[key]
            basis = {"unit_id": uid, "quote": label, "rule": rule}
            if basis not in item["basis"]:
                item["basis"].append(basis)
            return item["elem_id"]

        def propose(part, token, **attrs):
            key = (part, digest(scope), token, digest(attrs))
            p = proposals.setdefault(
                key, dict(token=token, scope=scope, status="pending", basis=[], **attrs)
            )
            if not p["basis"] or p["basis"][-1]["unit_id"] != uid:
                p["basis"].append({"unit_id": uid, "quote": token, "rule": part})

        if u["term"]:
            for name in u["term"]["names"]:
                add("object", name.split()[0], "definition")
        for long, short in re.findall(r"([\u4e00-\u9fff]+)（以下简称“([^”]+)”", t):
            eid = add("object", long, "explicit_short_form")
            propose("aliases", short, elem_id=eid, relation="abbreviation")
        carry = equipment_span = 0
        for text in re.findall(r"<tr\b[^>]*>(.*?)</tr>", t, re.DOTALL):
            cells = [
                re.sub("<[^>]*>", "", v).strip()
                for v in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", text, re.DOTALL)
            ]
            for c in cells:
                if c in {
                    "检查频率",
                    "检查方法",
                    "规定值或允许偏差",
                    "控制指标",
                    "规格",
                    "数量/台",
                }:
                    add("role", c, "table_header")
                if c in {"单车道", "双车道", "三车道"}:
                    add("value", c, "column_condition")
            if len(cells) > 2 and cells[0].isdigit():
                if "检查项目</td>" in t:
                    add("metric", cells[1], "inspection_row")
                elif "控制要素</td>" in t:
                    add("object", cells[1], "control_row")
            if cells and "机械名称</td>" in t:
                dim = add("dimension", "类型", "table_header")
                if carry:
                    if not equipment_span:
                        add("object", cells[0], "equipment_rowspan")
                    else:
                        equipment_span -= 1
                    carry -= 1
                elif re.fullmatch("(?:[IⅠⅡⅢ]+型、?)+", cells[0]):
                    for typ in re.findall("[IⅠⅡⅢ]+型", cells[0]):
                        add("value", typ, "row_condition", dim)
                    span = re.match(r'\s*<td[^>]*rowspan="(\d+)"', text)
                    carry = int(span[1]) - 1 if span else 0
                    tags = re.findall(r"<td\b[^>]*>", text)
                    span = (
                        re.search(r'rowspan="(\d+)"', tags[1])
                        if len(tags) > 1
                        else None
                    )
                    equipment_span = int(span[1]) - 1 if span else 0
                    if len(cells) > 1:
                        add("object", cells[1], "equipment_row")
        for label in re.findall(
            r"(?m)^(?:\d+[.、]\s*)?([\u4e00-\u9fff]{2,14})[：:]", t
        ):
            add("dimension" if scope["role"] == "case" else "role", label, "field")
        for label in re.findall(
            r"适用于[^，。；\n<]{2,28}|除[^，。；\n<]{1,16}外|[\u4e00-\u9fff]{2,10}(?:浇筑前|施工时|安装后)",
            t,
        ):
            add("qualifier", label, "applicability")
        for label in re.findall(
            r"[\u4e00-\u9fff]{0,6}(?:厚度|温差|温度|间距|跨度|搭接宽度|养护时长|压力|强度)",
            t,
        ):
            add("metric", label, "measurement_suffix")
        for token in re.findall("|".join(map(re.escape, OPS)), t):
            add("role", token, "comparison")
            propose("value_normalization", token, operator=OPS[token])
        for token in re.findall(r"\+\d+，-\d+", t):
            propose("value_normalization", token, operator="asymmetric")
        for symbol in set(
            re.findall(
                r"(?:\d\s*|[（(]|数量/)(mm|cm|m|MPa|%|℃|h|d|台)(?![a-zA-Z0-9²³/])", t
            )
        ):
            dim, factor = UNITS[symbol]
            propose("unit_rules", symbol, dimension=dim, factor=factor)
            if symbol == "℃" and "温差" in t:
                propose(
                    "unit_rules", symbol, dimension="temperature_delta", factor=factor
                )
        if (
            (u["role"] == "table" and ("衬砌" in t or "检查项目" in t))
            or ("二次衬砌" in t and scope["role"] == "procedure")
            or ("环境温度" in t and scope["role"] == "case")
            or "以下简称" in t
        ):
            trial.append(
                {
                    "unit_id": uid,
                    "scope": scope,
                    "order": u["order"],
                    "heading": row["heading"],
                    "excerpt": t[:90],
                    "status": "pending",
                    "purpose": "context" if scope["role"] != "standard" else "review",
                }
            )

    for uid, row in sorted(data["units"].items()):
        scan(uid, row)
    out.mkdir(mode=0o700)
    items = list(terms.values())
    registry = {r["elem_id"]: registration(r) for r in items}
    book = {
        "snapshot_id": data["snapshot_id"],
        "terms": items,
        "required": [],
        "registry_version": 1,
        "rules_version": 1,
    }
    for part in PARTS[1:]:
        book[part] = [v for k, v in sorted(proposals.items()) if k[0] == part]
    index = []
    for item in items:
        ids = sorted({r["unit_id"] for r in item["basis"]})
        index.append(
            {
                "elem_id": item["elem_id"],
                "kind": item["kind"],
                "label": item["label"],
                "source": data["documents"][item["scope"]["document_sha256"]]["name"],
                "heading": data["units"][ids[0]]["heading"],
                "units": len(ids),
                "mentions": sum(
                    data["units"][uid]["unit"]["text"].count(item["label"])
                    for uid in ids
                ),
                "needs_parent": item["kind"] == "value"
                and not item["parent_dimension_id"],
                "trial": any(x["unit_id"] in ids for x in trial),
            }
        )
    write(
        out / "index.jsonl",
        sorted(
            index,
            key=lambda x: (not x["trial"], -x["units"], -x["mentions"], x["label"]),
        ),
        lines=True,
    )
    write(out / "registry.json", registry)
    write(out / "review.json", book)
    write(
        out / "trial.jsonl",
        sorted(trial, key=lambda x: (x["scope"]["document_sha256"], x["order"])),
        lines=True,
    )
    return {
        "counts": Counter(t["kind"] for t in items),
        "trial": len(trial),
        "registry_digest": digest(registry),
    }


def registration(row):
    return digest([row["kind"], row["scope"], row["basis"][0]])


def feedback(data, book, registry, uid, kind, quote, parent=None):
    row = data["units"][uid]
    guard_batch(quote)
    require(
        quote.strip()
        and quote in row["unit"]["text"]
        and book["snapshot_id"] == data["snapshot_id"],
        "ungrounded feedback",
    )
    eid = issue(registry, kind)
    book["registry_version"] += 1
    book["terms"].append(
        {
            "elem_id": eid,
            "kind": kind,
            "label": quote,
            "scope": row["scope"],
            "status": "pending",
            "parent_dimension_id": parent,
            "basis": [{"unit_id": uid, "quote": quote, "rule": "feedback"}],
        }
    )
    registry[eid] = registration(book["terms"][-1])
    return eid
