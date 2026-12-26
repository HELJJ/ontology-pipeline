"""Second-batch offline restrictions. These never override the production gate."""

import hashlib
import itertools
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from .quality_gate import fingerprint
from .semantic_units import READABLE


def fold(text):
    return (
        re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
        .replace("—", "-")
        .replace("–", "-")
        .replace("‑", "-")
        .replace("**", "")
    )


CODE = re.compile(
    r"(?:DB\d{2,4}|GB|NB|TB|DL|JT[G]?|JGJ|AQ|MT|SL)(?:/?T)?\d+(?:\.\d+)?-(?:19|20)\d{2}|CN\d{9}[ABU]"
)
PREFIX = re.compile(r"(?:DB\d{2,4}/?T|GB|NB/T|TB/T|DL/T|CN)\d")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\ufffd]")


def page(u):
    return u["sources"][0]["physical_page"]


def identity(filename, units):
    name = fold(Path(filename).stem).replace("+", "").split("_")[0].split("[")[0]
    cover = [fold(u["text"]) for u in units if page(u) == 1]
    heads = {
        fold(u["text"])
        for u in units
        if page(u) > 1 and u["sources"][0]["type"] == "header"
    }
    codes = {m[0] for t in cover if not t.startswith("代替") for m in CODE.finditer(t)}
    headers = {m[0] for t in heads for m in CODE.finditer(t)}
    errors = set()
    if any(CONTROL.search(u["text"]) for u in units if page(u) == 1):
        errors.add("封面乱码")
    if any(re.search("省地标准|^方标准$", t) for t in cover):
        errors.add("封面地方标准残缺")
    if any(PREFIX.match(t) and not CODE.match(t) for t in cover):
        errors.add("封面编号粘连或破损")
    if len(codes) != 1:
        errors.add("封面编号缺失或多义")
    if (
        not headers
        or codes != headers
        or any(PREFIX.match(t) and not CODE.match(t) for t in heads)
    ):
        errors.add("页眉编号缺失或冲突")
    code = next(iter(sorted(codes)), "")
    filecode = CODE.match(name)
    if filecode:
        if filecode[0].replace("/", "") != code.replace("/", ""):
            errors.add("文件编号冲突")
        name = name[filecode.end() :].removeprefix("FDIS")
    elif re.match(r"\d{2,6}-\d{4}", name):
        short = name.split("-", 2)
        if not code.endswith("-".join(short[:2])):
            errors.add("文件编号冲突")
        name = short[-1]
    elif re.match(r"\d{8}--", name):
        name = name[10:]
    elif re.match(r"\d+", name):
        n = re.match(r"\d+", name)[0]
        if not code.split("-")[0].endswith(n):
            errors.add("文件编号冲突")
        name = name[len(n) :]
    title = name.strip("-")
    if len(title) < 5 or title not in cover:
        errors.add("文件名与封面题名未互证")
    if not any(
        page(u) > 1 and u["role"] == "heading" and fold(u["text"]) == title
        for u in units
    ):
        errors.add("正文题名未互证")
    for t in heads:
        if (
            re.search(r"[\u4e00-\u9fff]{5}", t)
            and t not in ("权利要求书", "说明书附图")
            and title not in t
        ):
            errors.add("页眉题名待核")
    return errors, ("|".join(sorted(codes)), "|".join(sorted(headers)), title)


def order_risk(units):
    last_page = 0
    bottom = 0
    for u in units:
        if u["role"] not in READABLE | {"heading"}:
            continue
        for s in u["sources"]:
            p = s["physical_page"]
            box = s["evidence"]["bbox"]
            if p < last_page or not box or (last_page == p and box[1] < bottom - 0.035):
                return True
            last_page, bottom = p, box[3]
    return False


# Only the two complete tables checked cell-by-cell against the original page.
TABLES = {
    "41af11716758fc8dda5bb0af283a6da1014bab578784f34722fd8c03ab7167f8": "30fd65ef7a7fd3fd2154efa8b1500d06d1730729a3bf5a37523ad5e0751c2ad0",
    "27846d40eb091508614878470ad4f8e082229a224d1413f38b15ab28ed61c169": "57b8213dc15785d5aff1836f37d916679963be6103ac8411e18a8be08e9cf2a1",
}


def independent(t, patent):
    if patent:
        return bool(
            re.match(
                r"^\[\d{4}\]\s*(?:本发明|本实用新型|本申请|目前|现有|一种|在本实施例|本实施例|为了|随着|通常|根据隧道)",
                t,
            )
        )
    return bool(
        re.match(r"^(?:\d+(?:\s*\.\s*\d+)+\s|本(?:标准|文件)(?:规定|适用|给出))", t)
    )


def assess(filename, artifact, report, pdf_pages, holds):
    """Evaluate only authenticated local replay inputs; no waiver or release semantics."""
    g = report["gate"]
    us = artifact["units"]
    rag = g["purposes"]["rag"]
    if (
        fingerprint(artifact) != g["semantic_digest"]
        or report["document_sha256"] != artifact["document_sha256"]
        or len(pdf_pages) != report["pages"]
    ):
        raise ValueError("snapshot mismatch")
    fatal, info = identity(filename, us)
    fatal.update(holds)
    if any(g["risk"] == "high" for g in report["gate"]["groups"]):
        fatal.add("高风险")
    if rag["decision"] != "review":
        fatal.add("原阻断" if rag["decision"] == "block" else "原通过另走严格路径")
    if not report["source_verified"]:
        fatal.add("来源未证实")
    # Patent front matter is a form, not flowing prose. Never export it or its descendants.
    patent = info[0].startswith("CN")
    if order_risk([u for u in us if not patent or page(u) > 1]):
        fatal.add("阅读顺序或坐标待核")
    front = fold(pdf_pages[0])
    if not front or info[2] not in front or info[0] not in front:
        fatal.add("原件封面文本未互证")
    for u in us:
        if (
            page(u) == 1
            and "地方标准" in fold(u["text"])
            and fold(u["text"]) not in front
        ):
            fatal.add("封面标准类别与原件冲突")
    reasons = defaultdict(set)
    bad_pages = defaultdict(set)
    tainted = set()
    scope = set(rag["scope"])
    if scope != {u["id"] for u in us if u["role"] in READABLE}:
        raise ValueError("scope mismatch")
    known_blocks = {s["block"] for u in us for s in u["sources"]}
    table_hold = False
    for group in g["groups"]:
        if group["risk"] == "low":
            continue
        f = group["family"]
        if (
            f
            not in {
                "boundary",
                "unresolved_boundary",
                "incomplete_section",
                "section_parent",
                "continuation_unverified",
                "missing_section_parent",
                "decimal_spacing",
                "special_character",
                "unverified_continued_table",
                "continued_table",
                "open_condition",
                "unpaired_resume",
            }
            or not group["locations"]
        ):
            fatal.add("无法界定:" + f)
        if "table" in f:
            table_hold = True
        label = f + "#" + str(group["id"])
        for uid in group["unit_ids"]:
            reasons[uid].add(label)
        for loc in group["locations"]:
            p = loc["page_idx"] + 1
            if not 1 <= p <= len(pdf_pages):
                fatal.add("位置越界")
            if f != "decimal_spacing" or not group["unit_ids"]:
                bad_pages[p].add(label)
            block = f"/pages/{p - 1}/blocks/{loc['block_idx']}"
            if block not in known_blocks:
                fatal.add("无法定位风险块")
            tainted.add(block)
    # A page touched by a split or continuation also loses its incoming/outgoing endpoints.
    flow = [u for u in us if u["id"] in scope]
    for i, u in enumerate(flow):
        why = reasons[u["id"]]
        pages = {s["physical_page"] for s in u["sources"]}
        for p in pages:
            why.update(bad_pages.get(p, ()))
        if len(pages) != 1 or page(u) == 1:
            why.add("跨页或封面")
        if u["status"] != "ready" or u["review_reasons"]:
            why.add("M6未就绪")
        if (
            not u["section_path"]
            or patent
            and any(b.startswith("/pages/0/") for b in u["section_path"])
        ):
            why.add("章节缺失或源自封面")
        if (
            i
            and page(flow[i - 1]) in bad_pages
            or i + 1 < len(flow)
            and page(flow[i + 1]) in bad_pages
        ):
            why.add("隔离页相邻端点")
        t = u["text"].strip()
        if u["role"] != "table" and not independent(t, patent):
            why.add("非独立条款或段落")
        if u["role"] == "table":
            if (
                table_hold
                or TABLES.get(u["id"]) != hashlib.sha256(t.encode()).hexdigest()
                or "续" in t
                or t.count("<table") != 1
                or not re.search(r"表\s*\d+\s+\S+", t)
            ):
                why.add("续表或表题未证实")
        elif not t.endswith("。") or u["role"] not in {"clause", "body", "term"}:
            why.add("非完整陈述")
        if CONTROL.search(t) or not t:
            why.add("异常文字")
        if not fatal:
            raw = fold(pdf_pages[page(u) - 1])
            if info[0] not in raw:
                why.add("原页编号不符")
            if u["role"] != "table" and fold(t) not in raw:
                why.add("原页文本未互证")
        if why:
            tainted.update(s["block"] for s in u["sources"])
    # A rejected split taints both ends, including endpoints across layout blocks.
    for left, right in itertools.pairwise(flow):
        if (
            left["role"] in {"body", "clause"}
            and not left["text"].rstrip().endswith("。")
            and left["section"] == right["section"]
            and not independent(right["text"].strip(), patent)
        ):
            for endpoint in (left, right):
                reasons[endpoint["id"]].add("断句关联")
                tainted.update(s["block"] for s in endpoint["sources"])
    # Close over shared source blocks and rejected ancestors, including non-RAG headings.
    for u in us:
        if reasons.get(u["id"]) or any(b in tainted for b in u["section_path"]):
            tainted.update(s["block"] for s in u["sources"])
    for u in flow:
        why = reasons[u["id"]]
        if tainted.intersection(u["section_path"]):
            why.add("章节依赖隔离")
        if any(s["block"] in tainted for s in u["sources"]) and not why:
            why.add("同块隔离")
        why.update(fatal)
    return sorted(fatal), info, {u["id"]: sorted(reasons[u["id"]]) for u in flow}
