"""P0 offline RAG selection. This module consumes no adjudications."""

import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from .partial_gate import CONTROL, fold, identity, independent, page
from .quality_gate import fingerprint
from .semantic_units import READABLE, ROW, _simple_rows

_LATEX_RANGE = re.compile(
    r"\$\s*(\d+(?:\.\d+)?)\s*(?:\\,\s*)?([A-Za-z]+)?\s*\\sim\s*"
    r"(\d+(?:\.\d+)?)\s*(?:\\,\s*)?([A-Za-z]+)?\s*\$"
)
_LATEX_DEG = re.compile(r"\$\s*(\d+(?:\.\d+)?)\s*\^\{\\circ\}\s*\$")
_OCR_NUM_UNIT = re.compile(
    r"\d+(?:\.\d+)?(?:\s*(?:mm|cm|km|m/min|km/h|m/s|m|MPa|kPa|Pa|min|h|d|s|kV|V|kg|t|℃|°|%))?"
)
_OCR_CTRL = re.compile(r"不得|禁止|不应|不可|严禁|必须|不小于|不大于|大于|小于|超过")


def _clean_inline_escapes(t):
    t = re.sub(r"(?m)^\\-(?=\s)", "-", t)
    t = re.sub(r"(?<=\d|°)\\~(?=\d|-)", "~", t)
    t = _LATEX_RANGE.sub(
        lambda m: f"{m[1]}{m[2] or ''}～{m[3]}{m[4] or ''}",
        t,
    )
    return _LATEX_DEG.sub(r"\1°", t)


def _strip_internal_lists(t):
    t = re.sub(r"[（(]以下简称[^）)\n]{1,30}[）)]", "", t)
    return re.sub(
        r"(?:以下|如下|下列)[^。\n]{0,16}[:：](?=\n(?:——|\\?-\s))",
        "",
        t,
    )


def _norm_quotes(s):
    return (
        s.replace("“", '"')
        .replace("”", '"')
        .replace("‘", "'")
        .replace("’", "'")
    )


def _ocr_norm(s):
    s = _clean_inline_escapes(s)
    s = re.sub(r"(?m)^(?:——+|\\?-\s*|[•·]\s*)", "", s)
    s = re.sub(r"(?<=[；;])——+", "", s)
    f = _norm_quotes(fold(s))
    return (
        f.replace("～", "~")
        .replace("：", ":")
        .replace("；", ";")
        .replace("，", ",")
        .replace("（", "(")
        .replace("）", ")")
        .replace("·", "")
        .replace("•", "")
    )


def _simple_html_table(t):
    if t.count("<table") != 1 or t.count("</table>") != 1 or CONTROL.search(t):
        return None
    start = t.index("<table")
    end = t.rindex("</table>") + len("</table>")
    prefix = t[:start].strip()
    html = t[start:end]
    suffix = t[end:].strip()
    if suffix or re.search(
        r"(?:row|col)span|<eq\b|<su[bp]\b|\$|\\|\.\.\.|[①-⑳]", html, re.IGNORECASE
    ):
        return None
    if not re.search(r"表\s*\d+(?:\.\d+)?\s*\S+", prefix) or "续" in prefix:
        return None
    if not _simple_rows(html):
        return None
    rows = ROW.findall(html)
    widths = {len(re.findall(r"<t[dh]\b", r, re.IGNORECASE)) for r in rows}
    if len(widths) != 1 or next(iter(widths)) < 2:
        return None
    cells = [
        re.sub(r"<[^>]+>", "", c).strip()
        for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", html, re.IGNORECASE | re.DOTALL)
    ]
    return prefix, cells


def _verify_table_cells(u, raw, code):
    parsed = _simple_html_table(u["text"].strip())
    if parsed is None:
        return False
    prefix, cells = parsed
    pages = sorted({s["physical_page"] for s in u["sources"]})
    if any(code not in raw[p - 1] for p in pages):
        return False
    joined = _norm_quotes("".join(raw[p - 1] for p in pages))
    for line in prefix.splitlines():
        fl = _norm_quotes(fold(line))
        if fl and fl not in joined:
            return False
    for cell in cells:
        fc = _norm_quotes(fold(cell))
        if fc and fc not in joined:
            return False
    return True


def _verify_ocr_unit(u, raw_page, ocr_blocks):
    page_norm = _ocr_norm(raw_page)
    for s in u["sources"]:
        start, end = s["span"]
        piece = u["text"][start:end].strip()
        if not piece:
            continue
        lines_ok = all(
            (nl := _ocr_norm(line)) == "" or nl in page_norm
            for line in piece.splitlines()
        )
        if lines_ok:
            continue
        crop_raw = ocr_blocks.get(s["block"], "")
        if not crop_raw:
            return False
        m_norm = _ocr_norm(piece)
        c_norm = _ocr_norm(crop_raw)
        if not m_norm or not c_norm:
            return False
        if m_norm in c_norm:
            continue
        if _OCR_NUM_UNIT.findall(m_norm) != _OCR_NUM_UNIT.findall(c_norm):
            return False
        if _OCR_CTRL.findall(m_norm) != _OCR_CTRL.findall(c_norm):
            return False
        matcher = SequenceMatcher(None, m_norm, c_norm)
        if matcher.ratio() < 0.96:
            return False
        edits = sum(
            max(i2 - i1, j2 - j1)
            for tag, i1, i2, j1, j2 in matcher.get_opcodes()
            if tag != "equal"
        )
        if edits > max(1, len(m_norm) // 30):
            return False
    return True


def genre(filename, units):
    if filename.lower().endswith(".docx"):
        return "DOCX"
    cover = "".join(fold(u["text"]) for u in units if page(u) == 1)
    if re.search(
        r"地方标准|国家标准|行业标准|(?:DB\d+|GB|DL|TB)/?T?\d", cover[:180]
    ) or re.match(r"(?:DB|GB|DL|TB)", fold(filename)):
        return "标准"
    if re.search(r"\(12\)(?:发明专利|实用新型)", cover):
        return "专利"
    if "报告编号" in cover and "超前地质预报报告" in cover:
        return "报告"
    if ("摘要" in cover and "关键词" in cover) or (
        "abstract" in cover.lower() and "keywords" in cover.lower()
    ):
        return "论文"
    return "待核"


def verify(filename, units, pages, kind):
    if kind == "DOCX":
        errors = set()
        if any(CONTROL.search(u["text"]) for u in units):
            errors.add("正文乱码")
        title = fold(Path(filename).stem)
        if len(title) < 2:
            errors.add("题名缺失")
        if len(pages) != 1 or not pages[0]:
            errors.add("原件封面文本未互证")
        return errors, ("", "", title)
    errors, info = identity(filename, units)
    front = pages[0]
    cover = [fold(u["text"]) for u in units if page(u) == 1]
    if kind == "标准":
        if any("地方标准" in t and t not in front for t in cover):
            errors.add("封面标准类别与原件冲突")
    elif kind == "专利":
        # Only field 10 is authoritative. Fields 56 and 65 may contain other publications.
        ids = [
            m[1]
            for t in cover
            for m in re.finditer(r"\(10\)(?:授权公告号|申请公布号)(CN\d{9}[ABU])", t)
        ]
        code = ids[0] if len(ids) == 1 else ""
        errors -= {"封面编号缺失或多义", "页眉编号缺失或冲突"}
        if (
            not code
            or info[1] != code
            or any(re.fullmatch(r"CN\d+[A-Z]", t) and t != code for t in cover)
        ):
            errors.add("专利主号缺失或冲突")
        info = code, info[1], info[2]
    elif kind in {"报告", "论文"}:
        errors &= {"封面乱码", "封面地方标准残缺", "封面编号粘连或破损"}
        title = fold(re.sub(r" \(1\)$", "", Path(filename).stem.split("_")[0]))
        code = ""
        if kind == "报告":
            match = re.search(r"[ZK]+\d+\+\d+~[ZK]+\d+\+\d+", title)
            title = match[0] if match else ""
            ids = [t.split(":", 1)[1] for t in cover if t.startswith("报告编号:")]
            code = ids[0] if len(ids) == 1 else ""
            if (
                not code
                or title not in "".join(cover).replace("\\", "")
                or not any(title in p for p in pages[1:])
            ):
                errors.add("报告编号或里程待核")
        elif not any(
            page(u) == 1 and u["role"] == "heading" and title == fold(u["text"])
            for u in units
        ):
            errors.add("论文题名待核")
        if len(title) < 6:
            errors.add("题名缺失")
        info = code, "", title
    else:
        errors.add("体裁待核")
    if not front or info[2] not in front or info[0] not in front:
        errors.add("原件封面文本未互证")
    return errors, info


def order_risk(units):
    last = 0
    switched = False
    boxes = []
    for u in units:
        if u["role"] not in READABLE | {"heading"}:
            continue
        for s in u["sources"]:
            p = s["physical_page"]
            box = s["evidence"]["bbox"]
            if not box or len(box) != 4 or p < last:
                return True
            x, y, r, b = box
            if not (0 <= x < r <= 1 and 0 <= y < b <= 1):
                return True
            if last != p:
                boxes = []
                switched = False
            if boxes and switched and r <= 0.52:
                return True
            # Compare with all overlapping columns, including spanning headings.
            for _, _, c, d in boxes:
                if y < d - 0.035 and (x < c - 0.01 or x < 0.45 or c > 0.55):
                    return True
            if boxes and y < boxes[-1][3] - 0.035:
                switched = True
            boxes.append(box)
            last = p
    return False


def safeguards(us, groups, raw):
    errors = set()
    for g in groups:
        if g["risk"] != "low" and g["family"] in {
            "open_condition",
            "special_character",
        }:
            errors.add("未闭合条件或异常字符")
    previous_table = None
    for u in us:
        # An orphan or format break makes the cross-page extent unreliable.
        if "unverified_continued_table" in u["review_reasons"] and (
            previous_table is None
            or page(previous_table) + 1 != page(u)
            or "<table" not in previous_table["text"]
            or "<table" not in u["text"]
        ):
            errors.add("续表关系未明")
        if u["role"] == "table":
            previous_table = u
        if (
            "unresolved_boundary" in u["review_reasons"]
            and u["role"] in {"body", "clause", "term"}
            and fold(u["text"]) not in raw[page(u) - 1]
        ):
            errors.add("未决断点正文失配")
    return errors


def grade(u, kind):
    t = u["text"].strip()
    if u["role"] == "table":
        if kind == "标准" and _simple_html_table(t) is not None:
            return ""
        return "表格待逐格核验"
    if u["role"] not in {"clause", "body", "term"} or not t.endswith(("。", ".")):
        return "非完整陈述"
    cleaned = _clean_inline_escapes(t) if kind == "标准" else t
    if CONTROL.search(cleaned) or re.search(r"[<>$|\\]|[①-⑳]|\.\.\.", cleaned):
        return "异常文字"
    checked_ctx = _strip_internal_lists(cleaned) if kind == "标准" else cleaned
    ctx_pat = (
        r"以上(?:流程|内容|步骤|措施|规定|要求|所述|各项)|以下|如下|下列|上述|前述|(?:见|如|符合|按照|按|参照|参见|详见)[图表]\s*\d*|如说明书附图|所述|其余|前款|下文|下述"
        if kind == "DOCX"
        else r"以下|如下|下列|上述|前述|(?:见|如|符合|按照|按|参照|参见|详见)[图表]\s*\d*|如说明书附图|所述|其余|前款|下文|下述"
    )
    if re.search(ctx_pat, checked_ctx):
        return "引导或依赖上下文"
    if kind == "DOCX":
        if u["role"] != "body" or len(t) < 10:
            return "非独立条款或段落"
        return ""
    if kind == "报告" and (
        re.search(r"\d|[：:]", t) or not re.search("地质|围岩|隧道|掌子面", t)
    ):
        return "报告语境依赖"
    if kind == "专利":
        if not re.search(
            "隧道|钻爆|通风|开挖|岩体|施工|掌子面|爆破|地质|本发明|本申请|本实用新型", t
        ):
            return "专利语境依赖"
        if not re.match(r"^\[\d{4}\]\s*[\u4e00-\u9fff]{2}", t) or re.match(
            r"^\[\d{4}\]\s*(?:所述|上述|其中|其|该|如图|进一步|优选|可选|在此|还包括|以及|并|通过上述|此外|具体|作为|优化|综上|为了解决|为了更|在一些|待|将|然后|此时|本实施|在本实施|在其他|在其它|当|通过|在步骤|最后|首先|其次|在上述|对此|此处|步骤|由此|还|相应|采用|如|从而|若|所示|例如|图|表|这样|因此|所以|为此|该|除|在本发明|本技术领域|上述|同样|还可以|但|相比|根据前|与此|接着|另一|类似|同理)",
            t,
        ):
            return "非独立条款或段落"
    elif not independent(t, False):
        if u["role"] == "term" and re.match(r"^\d+(?:\.\d+)+\s+\S+", t):
            return ""
        if (
            kind not in {"论文", "报告"}
            or u["role"] != "body"
            or not re.match(r"^[\u4e00-\u9fff]{3}", t)
            or len(t) < 25
            or re.match(
                r"^(?:方案[一二三四五六]|本轴线|该|这|其|上述|其中|由图|由表|因此|所以|同时|此外|但是|而|并|如图|从图|在此|一是|二是|三是|根据表|可以看出)",
                t,
            )
        ):
            return "非独立条款或段落"
    return ""


LOCAL = {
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


def assess(filename, artifact, report, pdf_pages, stage=4, *, ocr_blocks=None):
    if stage not in range(1, 5):
        raise ValueError("invalid stage")
    g = report["gate"]
    rag = g["purposes"]["rag"]
    us = artifact["units"]
    scope = set(rag["scope"])
    flow = [u for u in us if u["role"] in READABLE]
    if (
        not pdf_pages
        or len(pdf_pages) != report["pages"]
        or fingerprint(artifact) != g["semantic_digest"]
        or artifact["document_sha256"] != report["document_sha256"]
        or scope != {u["id"] for u in flow}
        or len(flow) != len(scope)
        or any(
            not 1 <= s["physical_page"] <= len(pdf_pages)
            for u in us
            for s in u["sources"]
        )
    ):
        raise ValueError("snapshot mismatch")
    raw = list(map(fold, pdf_pages))
    kind = genre(filename, us)
    is_docx = kind == "DOCX"
    fatal, info = verify(filename, us, raw, kind)
    fatal.update(safeguards(us, g["groups"], raw))
    if rag["decision"] != "review":
        fatal.add("原阻断" if rag["decision"] == "block" else "原通过另走严格路径")
    if not report["source_verified"]:
        fatal.add("来源未证实")
    from . import partial_gate as old

    patent = kind == "专利"
    if stage < 4 and not is_docx:
        errors, prev = identity(filename, us)
        fatal.update(errors)
        if prev[0] not in raw[0] or prev[2] not in raw[0]:
            fatal.add("原件封面文本未互证")
    order = order_risk if stage == 4 else old.order_risk
    if order([u for u in us if not patent or page(u) > 1]):
        fatal.add("阅读顺序或坐标待核")
    reasons = defaultdict(set)
    blocks = defaultdict(set)
    low_table_join_blocks = defaultdict(set)
    structural = set()
    by_id = {u["id"]: u for u in us}
    all_ids = set(by_id)
    known = {s["block"] for u in us for s in u["sources"]}
    for group in g["groups"]:
        if group["risk"] == "low":
            is_verified_table_join = (
                kind == "标准"
                and ocr_blocks is None
                and group["family"] == "boundary"
                and len(group["unit_ids"]) == 1
                and by_id.get(group["unit_ids"][0], {}).get("role") == "table"
                and by_id[group["unit_ids"][0]]["status"] == "ready"
                and not by_id[group["unit_ids"][0]]["review_reasons"]
            )
            for loc in group["locations"]:
                bkey = f"/pages/{loc['page_idx']}/blocks/{loc['block_idx']}"
                if is_verified_table_join:
                    low_table_join_blocks[group["unit_ids"][0]].add(bkey)
                else:
                    blocks[bkey].add("低风险锚点")
            continue
        f = group["family"]
        if is_docx and f == "docx_unpaginated" and group["risk"] == "medium":
            continue
        if group["risk"] not in {"low", "medium"}:
            fatal.add("高风险")
        if f not in LOCAL or not group["locations"] or set(group["unit_ids"]) - all_ids:
            fatal.add("无法界定:" + f)
        for uid in group["unit_ids"]:
            reasons[uid].add(f)
        for loc in group["locations"]:
            p, b = loc["page_idx"], loc["block_idx"]
            key = f"/pages/{p}/blocks/{b}"
            if key not in known:
                fatal.add("无法定位风险块")
            blocks[key].add(f)
            if f != "decimal_spacing":
                structural.add(key)
                for near in (b - 1, b + 1):
                    blocks[f"/pages/{p}/blocks/{near}"].add("邻块待核")
    for u in us:
        if (
            u["review_reasons"]
            or u["status"] == "review"
            or reasons[u["id"]] - {"decimal_spacing"}
            or (
                u["role"] == "heading"
                and (not fold(u["text"]) or CONTROL.search(u["text"]))
            )
        ):
            structural.update(s["block"] for s in u["sources"])
    # A section path may reference a parent without listing every ancestor.
    while True:
        size = len(structural)
        for u in us:
            if structural.intersection(u["section_path"]):
                structural.update(s["block"] for s in u["sources"])
        if len(structural) == size:
            break
    rejected = set()
    for i, u in enumerate(flow):
        why = reasons[u["id"]]
        for s in u["sources"]:
            why.update(blocks[s["block"]])
        pages_u = sorted({s["physical_page"] for s in u["sources"]})
        is_verified_joined_table = (
            kind == "标准"
            and ocr_blocks is None
            and u["role"] == "table"
            and u["status"] == "ready"
            and not u["review_reasons"]
            and len(pages_u) > 1
            and pages_u[0] > 1
            and pages_u == list(range(pages_u[0], pages_u[-1] + 1))
            and _simple_html_table(u["text"].strip()) is not None
            and bool(low_table_join_blocks.get(u["id"]))
        )
        if not is_docx and not is_verified_joined_table and (
            len(pages_u) != 1 or page(u) == 1
        ):
            why.add("跨页或封面")
        if u["review_reasons"] or u["status"] != "ready":
            why.add("M6未就绪")
        if (
            not u["section_path"]
            or patent
            and any(b.startswith("/pages/0/") for b in u["section_path"])
        ):
            why.add("章节缺失或源自封面")
        if structural.intersection(u["section_path"]) or set(u["section_path"]) - known:
            why.add("章节依赖隔离")
        t = u["text"].strip()
        reason = grade(u, kind)
        if reason:
            why.add(reason)
        if stage == 1 and (not independent(t, patent) or not t.endswith("。")):
            why.add("非独立条款或段落")
        if not fatal:
            if u["role"] == "table":
                if not (
                    kind == "标准"
                    and ocr_blocks is None
                    and _verify_table_cells(u, raw, info[0])
                ):
                    why.add("原页文本未互证")
            else:
                original = raw[page(u) - 1]
                if (
                    kind in {"标准", "专利"}
                    and info[0] not in original
                    or kind == "报告"
                    and info[2] not in original
                ):
                    why.add("原页编号不符")
                if ocr_blocks is not None and not is_docx:
                    if not t or not _verify_ocr_unit(u, pdf_pages[page(u) - 1], ocr_blocks):
                        why.add("原页文本未互证")
                elif not t or fold(t) not in original:
                    why.add("原页文本未互证")
        if i:
            prev = flow[i - 1]
            if (
                u["role"] == "body"
                and prev["role"] == "body"
                and prev["section"] == u["section"]
                and re.match(
                    r"^(?:\(?\d+\)|[a-z]\)|[一二三四五六七八九十]+、)",
                    fold(prev["text"]),
                )
            ):
                why.add("列表延续待核")
            if (
                prev["role"] in {"body", "clause"}
                and prev["section"] == u["section"]
                and not prev["text"].rstrip().endswith(("。", "."))
                and not independent(t, patent)
            ):
                if stage < 3:
                    reasons[prev["id"]].add("断句关联")
                if stage < 3 or not re.match(r"^\[\d{4}\]", t):
                    why.add("断句关联")
    # Connected components via common source blocks, even for multi-block units.
    while True:
        changed = False
        for u in flow:
            keys = {s["block"] for s in u["sources"]}
            if keys & rejected and not reasons[u["id"]]:
                reasons[u["id"]].add("同块隔离")
            if reasons[u["id"]] and keys - rejected:
                rejected.update(keys)
                changed = True
        if not changed:
            break
    return (
        sorted(fatal),
        info,
        {u["id"]: sorted(reasons[u["id"]] | fatal) for u in flow},
    )
