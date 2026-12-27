"""P1 offline RAG selection. Consumes no adjudications or defect lists."""

import html
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from . import p0_gate as p0
from .partial_gate import CONTROL, fold, identity, independent, page
from .quality_gate import fingerprint
from .semantic_units import READABLE

STAGES = ("P0", "P1-A1", "P1-A2", "P1-B1", "P1-B2", "P1-B3")

POLICY_HINT_M6 = frozenset({"missing_section_parent"})
POLICY_HINT_M7_MEDIUM = frozenset({"missing_section_parent", "section_parent"})
BENIGN_M7_LOW = frozenset(
    {
        "boundary",
        "decimal_spacing",
        "interleaved_page_number",
        "missing_section_parent",
        "multiple_printed",
        "order_crosses_marker",
        "possible_neighbor",
        "printed_jump",
        "verified_blank_page",
        "verified_empty_margin",
    }
)

_INLINE_HTML_RE = re.compile(r"</?(?:sup|sub|u|strong|b|i|em|br\s*/?)>", re.IGNORECASE)
_ANY_HTML_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]*(?:\s[^<>]*)?/?>")

_LATEX_SYMBOLS = (
    (r"\\times(?![A-Za-z])", "×"),
    (r"\\cdot(?![A-Za-z])", "·"),
    (r"\\pm(?![A-Za-z])", "±"),
    (r"\\mp(?![A-Za-z])", "∓"),
    (r"\\div(?![A-Za-z])", "÷"),
    (r"\\sim(?![A-Za-z])", "~"),
    (r"\\approx(?![A-Za-z])", "≈"),
    (r"\\equiv(?![A-Za-z])", "≡"),
    (r"\\leqslant(?![A-Za-z])", "≤"),
    (r"\\leq(?![A-Za-z])", "≤"),
    (r"\\le(?![A-Za-z])", "≤"),
    (r"\\geqslant(?![A-Za-z])", "≥"),
    (r"\\geq(?![A-Za-z])", "≥"),
    (r"\\ge(?![A-Za-z])", "≥"),
    (r"\\neq(?![A-Za-z])", "≠"),
    (r"\\ne(?![A-Za-z])", "≠"),
    (r"\\infty(?![A-Za-z])", "∞"),
    (r"\\circ(?![A-Za-z])", "°"),
    (r"\\degree(?![A-Za-z])", "°"),
    (r"\\angle(?![A-Za-z])", "∠"),
    (r"\\triangle(?![A-Za-z])", "Δ"),
    (r"\\perp(?![A-Za-z])", "⊥"),
    (r"\\parallel(?![A-Za-z])", "∥"),
    (r"\\partial(?![A-Za-z])", "∂"),
    (r"\\nabla(?![A-Za-z])", "∇"),
    (r"\\propto(?![A-Za-z])", "∝"),
    (r"\\rightarrow(?![A-Za-z])", "→"),
    (r"\\leftarrow(?![A-Za-z])", "←"),
    (r"\\leftrightarrow(?![A-Za-z])", "↔"),
    (r"\\prime(?![A-Za-z])", "'"),
    (r"\\emptyset(?![A-Za-z])", "∅"),
    (r"\\in(?![A-Za-z])", "∈"),
    (r"\\sum(?![A-Za-z])", "∑"),
    (r"\\prod(?![A-Za-z])", "∏"),
    (r"\\int(?![A-Za-z])", "∫"),
    (r"\\ln(?![A-Za-z])", "ln"),
    (r"\\log(?![A-Za-z])", "log"),
    (r"\\sin(?![A-Za-z])", "sin"),
    (r"\\cos(?![A-Za-z])", "cos"),
    (r"\\tan(?![A-Za-z])", "tan"),
    (r"\\max(?![A-Za-z])", "max"),
    (r"\\min(?![A-Za-z])", "min"),
    (r"\\exp(?![A-Za-z])", "exp"),
    (r"\\lim(?![A-Za-z])", "lim"),
)

_GREEK = (
    ("alpha", "α"),
    ("beta", "β"),
    ("gamma", "γ"),
    ("delta", "δ"),
    ("Delta", "Δ"),
    ("varepsilon", "ε"),
    ("epsilon", "ε"),
    ("zeta", "ζ"),
    ("eta", "η"),
    ("vartheta", "θ"),
    ("theta", "θ"),
    ("iota", "ι"),
    ("kappa", "κ"),
    ("lambda", "λ"),
    ("Lambda", "Λ"),
    ("mu", "μ"),
    ("nu", "ν"),
    ("xi", "ξ"),
    ("pi", "π"),
    ("Pi", "Π"),
    ("rho", "ρ"),
    ("sigma", "σ"),
    ("Sigma", "Σ"),
    ("tau", "τ"),
    ("varphi", "φ"),
    ("phi", "φ"),
    ("Phi", "Φ"),
    ("chi", "χ"),
    ("psi", "ψ"),
    ("omega", "ω"),
    ("Omega", "Ω"),
)

_MATH_WRAP_RE = re.compile(
    r"\\(?:mathrm|mathbf|boldsymbol|mathit|mathsf|mathtt|mathcal|mathbb|text|textrm|textbf|textit|operatorname|bar|hat|tilde|vec|overline|underline)\{([^{}]*)\}"
)
_MATH_NOISE_RE = re.compile(
    r"\\(?:left|right|bigl?|bigr?|Bigl?|Bigr?|quad|qquad|displaystyle|limits|nolimits)(?![A-Za-z])"
)


def _normalize_latex_body(body: str) -> str:
    # Inside LaTeX math, bare '~' is a non-breaking space, whereas '\sim' is '~'.
    t = body.replace("~", "")
    t = re.sub(r"\\tag\{([^}]*)\}", r"(\1)", t)
    for pattern, rep in _LATEX_SYMBOLS:
        t = re.sub(pattern, rep, t)
    for name, sym in _GREEK:
        t = re.sub(rf"\\{name}(?![A-Za-z])", sym, t)
    for _ in range(3):
        t = _MATH_WRAP_RE.sub(r"\1", t)
    t = _MATH_NOISE_RE.sub("", t)
    t = re.sub(r"\\[,;:!\s]", "", t)
    t = re.sub(r"\\([%$#&_{}\[\]()])", r"\1", t)
    return t.replace("^", "").replace("_", "").replace("{", "").replace("}", "")


def canonical_verify_text(text: str) -> str:
    """Lossless canonicalization for original-page cross-verification.

    Normalizes inline LaTeX formulas, HTML entities/inline tags, Markdown escapes,
    full/half-width punctuation, and PDF dash bullets without dropping digits
    or prose tokens (so genuine OCR substitutions such as 0_2 vs O_2 fail).
    """
    t = html.unescape(text)
    t = _INLINE_HTML_RE.sub("", t)
    t = re.sub(r"\$([^$\n]+)\$", lambda m: _normalize_latex_body(m.group(1)), t)
    t = re.sub(r"\\([~_*%$#&\[\](){}\-+^|\\])", r"\1", t)
    t = unicodedata.normalize("NFKC", t)
    t = re.sub(r"\s+", "", t)
    for ch, rep in (
        ("—", "-"),
        ("–", "-"),
        ("‑", "-"),
        ("−", "-"),
        ("―", "-"),
        ("─", "-"),
        ("￣", "-"),
        ("△", "Δ"),
        ("“", '"'),
        ("”", '"'),
        ("‘", "'"),
        ("’", "'"),
        ("℃", "°C"),
        ("。", "."),
        ("，", ","),
        ("；", ";"),
        ("：", ":"),
        ("、", ","),
        ("（", "("),
        ("）", ")"),
        ("《", "<"),
        ("》", ">"),
    ):
        t = t.replace(ch, rep)
    t = t.replace("**", "")
    t = re.sub(r"-{3,}", "", t)
    return t


def verify_on_page(text: str, raw_page_canon: str) -> bool:
    """Check whether unit text is corroborated on the original PDF page."""
    ct = canonical_verify_text(text)
    if not ct:
        return False
    if ct in raw_page_canon:
        return True
    lines = [canonical_verify_text(ln) for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    if len(lines) < 2:
        return False
    pos = 0
    for ln in lines:
        idx = raw_page_canon.find(ln, pos)
        if idx < 0:
            return False
        pos = idx + len(ln)
    return True


def genre(filename, units, *, allow_accident_report=True):
    kind = p0.genre(filename, units)
    if kind != "待核" or not allow_accident_report:
        return kind
    cover = "".join(fold(u["text"]) for u in units if page(u) == 1)
    if "事故调查报告" in cover and any(
        page(u) == 1 and u["role"] == "heading" and "事故" in u["text"] for u in units
    ):
        return "事故报告"
    return "待核"


def verify_doc(filename, units, pages, kind, *, allow_p1_doc=True):
    """P1 document identity verification; keeps every cover/code defense intact."""
    errors, info = identity(filename, units)
    front = pages[0]
    cover = [fold(u["text"]) for u in units if page(u) == 1]
    if kind == "标准":
        if any("地方标准" in t and t not in front for t in cover):
            errors.add("封面标准类别与原件冲突")
        # Provincial engineering standards (e.g. DB37/T 5129-2025) may omit running code headers.
        # Allow ONLY when cover code, cover title, body title, and original cover are all verified
        # and there are zero conflicting code headers.
        if (
            allow_p1_doc
            and info[0]
            and not info[1]
            and not (errors - {"页眉编号缺失或冲突", "页眉题名待核"})
            and info[0] in front
            and info[2] in front
        ):
            errors -= {"页眉编号缺失或冲突", "页眉题名待核"}
    elif kind == "专利":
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
    elif kind in {"报告", "论文", "事故报告"}:
        errors &= {"封面乱码", "封面地方标准残缺", "封面编号粘连或破损"}
        title = fold(re.sub(r" \(1\)$", "", Path(filename).stem.split("_")[0]))
        code = ""
        if kind == "报告":
            match = re.search(r"[ZK]+\d+\+\d+~[ZK]+\d+\+\d+", title)
            title = match[0] if match else ""
            raw_ids = []
            for t in cover:
                clean_t = _INLINE_HTML_RE.sub("", t) if allow_p1_doc else t
                if clean_t.startswith("报告编号:"):
                    raw_ids.append(clean_t.split(":", 1)[1])
            code = raw_ids[0] if len(raw_ids) == 1 else ""
            if (
                not code
                or title not in "".join(cover).replace("\\", "")
                or not any(title in p for p in pages[1:])
            ):
                errors.add("报告编号或里程待核")
        elif kind == "事故报告":
            # Verify cover heading against filename core tokens and original page 1 text.
            headings = [
                fold(u["text"])
                for u in units
                if page(u) == 1 and u["role"] == "heading"
            ]

            # Strip punctuation/quotes for comparison (e.g. "2·17" vs "217").
            def _alnum_zh(s):
                return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", s)

            stem_key = _alnum_zh(title)
            matched_heading = next(
                (
                    h
                    for h in headings
                    if len(stem_key) >= 8 and stem_key in _alnum_zh(h) and h in front
                ),
                "",
            )
            if not matched_heading:
                errors.add("报告题名待核")
            title = matched_heading or title
        else:

            def _clean_heading(text: str) -> str:
                s = _INLINE_HTML_RE.sub("", text)
                if allow_p1_doc:
                    s = re.sub(r"\\\*", "", s)
                return fold(s)

            if not any(
                page(u) == 1
                and u["role"] == "heading"
                and title == _clean_heading(u["text"])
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


def order_risk(units, *, patent=False, horizontal_bands=True):
    """Multi-column and horizontal-band aware reading-order check."""
    last = 0
    switched = False
    boxes = []
    max_b = 0.0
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
                max_b = 0.0
            elif horizontal_bands and boxes and y >= max_b - 0.01:
                boxes = []
                switched = False
            if boxes and switched and r <= 0.52:
                return True
            for bx, by, c, d in boxes:
                if (
                    horizontal_bands
                    and patent
                    and u["role"] == "table"
                    and c <= 0.20
                    and x >= c + 0.01
                    and by <= b + 0.02
                    and d >= y - 0.02
                ):
                    continue
                if y < d - 0.035 and (x < c - 0.01 or x < 0.45 or c > 0.55):
                    return True
            if boxes and y < boxes[-1][3] - 0.035:
                switched = True
            boxes.append(box)
            max_b = max(max_b, b)
            last = p
    return False


def safeguards(us, groups, raw, kind, *, skip_patent_cover_unresolved=True):
    """Doc-level safeguards preserving zero-leakage without any defect hold list."""
    errors = set()
    for g in groups:
        if g["risk"] != "low" and g["family"] in {
            "open_condition",
            "special_character",
        }:
            errors.add("未闭合条件或异常字符")
    previous_table = None
    for u in us:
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
            and not (skip_patent_cover_unresolved and kind == "专利" and page(u) == 1)
            and fold(u["text"]) not in raw[page(u) - 1]
        ):
            errors.add("未决断点正文失配")
    return errors


_CAPTION_RE = re.compile(
    r"(?:^|\n)\s*(?:附\s*)?表\s*(?:[A-Za-z]\s*[\.\-]\s*\d+|\d+(?:\s*[\.\-]\s*\d+)*)\s*\S+"
)
_CAPTION_NUM_RE = re.compile(
    r"(?:^|\n)\s*(?:附\s*)?表\s*([A-Za-z]\s*[\.\-]\s*\d+|\d+(?:\s*[\.\-]\s*\d+)*)"
)
_CONT_TABLE_RE = re.compile(r"续\s*表|表[^\n|]{0,16}[（(]\s*续\s*[）)]")
_MD_SEP_RE = re.compile(r"^\|?(?:\s*:?-{2,}:?\s*\|)+(?:\s*:?-{2,}:?\s*)?\|?$")


def _parse_md_table(lines: list[str]) -> tuple[list[str], list[list[str]]] | None:
    pipe_idx = [
        i
        for i, ln in enumerate(lines)
        if ln.strip().startswith("|") and ln.strip().endswith("|")
    ]
    if len(pipe_idx) < 3:
        return None
    start, end = pipe_idx[0], pipe_idx[-1]
    if pipe_idx != list(range(start, end + 1)):
        return None
    table_lines = [lines[i].strip() for i in range(start, end + 1)]
    if not _MD_SEP_RE.match(table_lines[1]):
        return None
    rows = []
    col_count = None
    for idx, ln in enumerate(table_lines):
        if idx == 1:
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if col_count is None:
            col_count = len(cells)
            if col_count < 2:
                return None
        elif len(cells) != col_count:
            return None
        rows.append(cells)
    if len(rows) < 2:
        return None
    return lines[:start], rows


def _parse_html_table(text: str) -> tuple[str, list[str]] | None:
    if text.count("<table") != 1 or text.count("</table>") != 1:
        return None
    if text.count("<tr") != text.count("</tr>") or text.count("<tr") < 2:
        return None
    if (text.count("<td") + text.count("<th")) != (
        text.count("</td>") + text.count("</th>")
    ):
        return None
    start = text.index("<table")
    end = text.index("</table>") + len("</table>")
    prefix = text[:start]
    body = text[start:end]
    cells = [
        re.sub(r"<[^>]+>", "", m.group(1)).strip()
        for m in re.finditer(
            r"<t[dh][^>]*>(.*?)</t[dh]>", body, re.DOTALL | re.IGNORECASE
        )
    ]
    if len(cells) < 4:
        return None
    return prefix, cells


def verify_table_unit(u, raw_page_canon: str, kind: str) -> str:
    """Validate legal Markdown pipe tables and HTML tables with appendix captions."""
    t = u["text"].strip()
    if CONTROL.search(t) or not t:
        return "异常文字"
    if _CONT_TABLE_RE.search(t):
        return "续表未证实"
    if "..." in t or "………" in t:
        return "异常文字"
    first_line = t.splitlines()[0].strip()
    if first_line.startswith((",", "，", ";", "；", "、")):
        return "表格前文残缺"

    caption_match = _CAPTION_RE.search(t)
    prefix_text = ""
    cell_tokens: list[str] = []

    if "<table" in t:
        parsed = _parse_html_table(t)
        if not parsed:
            return "表格结构待核"
        prefix_text, cells = parsed
        cell_tokens = [c for c in cells if c]
    else:
        lines = [ln for ln in t.splitlines() if ln.strip()]
        parsed = _parse_md_table(lines)
        if not parsed:
            return "表格结构待核"
        prefix_lines, rows = parsed
        prefix_text = "\n".join(prefix_lines)
        cell_tokens = [c for row in rows for c in row if c]

    # Reject multi-caption attachment (e.g. next table's caption glued into current table prefix).
    prefix_caps = {re.sub(r"\s+", "", m) for m in _CAPTION_NUM_RE.findall(prefix_text)}
    if len(prefix_caps) > 1:
        return "多表题混挂"

    if not caption_match:
        header_flat = "".join(cell_tokens[:8])
        is_report_conclusion = (
            kind == "报告"
            and "里程" in header_flat
            and ("推断结果" in header_flat or "长度" in header_flat)
        )
        if not is_report_conclusion:
            return "表题缺失"

    if prefix_text.strip() and not verify_on_page(prefix_text.strip(), raw_page_canon):
        return "表题或前文未互证"
    non_trivial = [canonical_verify_text(c) for c in cell_tokens]
    non_trivial = [c for c in non_trivial if len(c) >= 2]
    if len(non_trivial) < 2:
        return "表格内容不足"
    # Zero tolerance for garbled multi-character Chinese prose cells (catches vertical column-shuffle OCR).
    for cell in non_trivial:
        if (
            len(re.findall(r"[\u4e00-\u9fff]", cell)) >= 4
            and cell not in raw_page_canon
        ):
            return "表格原页未互证"
    matched = sum(1 for c in non_trivial if c in raw_page_canon)
    if matched / len(non_trivial) < 0.95:
        return "表格原页未互证"
    return ""


_LIST_INTRO_CUE_RE = re.compile(
    r"(?:"
    r"(?:以下|如下|下列|包括)[^。！？\n]{0,14}[：:。]?$|"
    r"(?:条件|规定|要求|原则|措施|注意事项|如下建议|如下结论|以下几个方面|主要结论|以下几点|以下事项)[：:。]?$"
    r")"
)
_LIST_FORBIDDEN_INTRO_RE = re.compile(
    r"图中标记|附图标记|图示|本报告无效|试\s*验\s*[:：]|审\s*核\s*[:：]|签\s*发\s*[:：]|预报流程\s*[:：]|式\s*[（(]?\d*[）)]?\s*中\s*[:：]"
)
_LIST_ITEM_RE = re.compile(
    r"^(?:\[\d{4}\]\s*)?(?:"
    r"(?:\(\d+\)|（\d+）|\d+[)）\.、]|"
    r"[1-9]\s+[\u4e00-\u9fff]|"
    r"[Ss]\d+[、\.：:]|"
    r"[a-zA-Z][)）]|"
    r"[一二三四五六七八九十]+[、.]|"
    r"[①-⑳]"
    r")\s*\S?)"
)
_NUM_ITEM_EXTRACT_RE = re.compile(
    r"^(?:\[\d{4}\]\s*)?(?:[\(（](\d+)[\)）]|(\d+)[)）\.、]|[Ss](\d+)[、\.：:]|([1-9])\s+[\u4e00-\u9fff])"
)


def _item_number(text: str) -> int | None:
    t = text.strip()
    m = _NUM_ITEM_EXTRACT_RE.match(t)
    if m:
        val = m.group(1) or m.group(2) or m.group(3) or m.group(4)
        return int(val) if val and val.isdigit() else None
    m2 = re.match(r"^(?:\[\d{4}\]\s*)?([①-⑳])", t)
    if m2:
        return ord(m2.group(1)) - ord("①") + 1
    return None


def _next_continues_list(flow: list[dict], items: list[int], kind: str) -> bool:
    """True if the unit immediately after `items[-1]` in the same section is a dropped list item."""
    last_idx = items[-1]
    if last_idx + 1 >= len(flow):
        return False
    last_u = flow[last_idx]
    nxt = flow[last_idx + 1]
    if nxt["section"] != last_u["section"]:
        return False
    nt = nxt["text"].strip()
    if kind == "标准" and independent(nt, False):
        return False
    if kind == "专利" and re.match(r"^[2-9]\s*\.\s*(?:根据)?权利要求", nt):
        return False
    last_num = _item_number(last_u["text"].strip())
    next_num = _item_number(nt)
    if last_num is not None and next_num == last_num + 1:
        return True
    if last_num is None and next_num is not None and next_num > 1:
        return True
    # Unnumbered semicolon-chained list continuing after a non-period or with another bullet.
    return bool(last_u["text"].strip().endswith(("；", ";")))


def _is_self_contained_list_unit(text: str) -> bool:
    """True when a single M6 unit already bundles its lead-in and list items."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    if _LIST_FORBIDDEN_INTRO_RE.search(lines[0]):
        return False
    if len(lines) >= 2:
        first, last = lines[0], lines[-1]
        if first.endswith(("：", ":")) and last.endswith(("。", ".")):
            body_lines = lines[1:]
            if all(
                ln.endswith((";", "；", "。", ".")) or bool(_LIST_ITEM_RE.match(ln))
                for ln in body_lines
            ):
                return True
    # Single-line self-contained list clause (e.g. "8.1.6 检验批应按下列规定划分:...")
    return bool(
        re.search(
            r"(?:以下|如下|下列)[^。！？\n]{0,12}[：:].{12,}[。.]\s*$", text.strip()
        )
    )


def _has_illegal_text(t: str, *, allow_formatted: bool) -> bool:
    if CONTROL.search(t) or not t:
        return True
    if "..." in t or "………" in t:
        return True
    # Guard against flattened scientific-notation frequencies like 106～109Hz (actually 10^6~10^9 Hz).
    if re.search(r"10[4-9][~～\-—]10[4-9]\s*[Hh]z", t):
        return True
    if not allow_formatted:
        return bool(re.search(r"[<>$|\\]|[①-⑳]", t))
    if t.count("$") % 2 != 0:
        return True
    if "|" in t and not re.search(r"\\\|", t):
        return True
    stripped = _INLINE_HTML_RE.sub("", t)
    if _ANY_HTML_TAG_RE.search(stripped):
        return True
    no_math = re.sub(r"\$[^$]+\$", "", stripped)
    if re.search(r"[<>]", no_math):
        cleaned = re.sub(r"[<>]=?\s*\d", "", no_math)
        if re.search(r"[<>]", cleaned):
            return True
    return False


_DEPENDENCY_RE = re.compile(
    r"以下|如下|下列|上述|前述|见[图表]|如[图表]|如说明书附图|所述|其余|前款|下文|下述"
)
_HARD_DEPENDENCY_RE = re.compile(r"上述|前述|如说明书附图|所述|其余|前款|下文|下述")
_FIG_REF_RE = re.compile(
    r"(?:[（(][^）)]{0,12}[见如][图表][^）)]{0,12}[）)]|"
    r"[^。；\n]{0,20}如[图表]\s*[\dA-Za-z\-—\.]+\s*所示[。；，,]?|"
    r"[见如][图表]\s*[\dA-Za-z\-—\.~～]+)"
)
_FIG_LED_RE = re.compile(
    r"^(?:如图|如表|见图|见表|由图|由表|从图|根据表|图\s*\d|表\s*\d)"
)

_PATENT_BAD_START_RE = re.compile(
    r"^\[\d{4}\]\s*(?:所述|上述|其中|其|该|如图|如上|如下|如此|如果|进一步|优选|可选|在此|还包括|以及|并且|并[将把使在]|通过上述|此外|具体|作为|优化|综上|为了解决|为了更|在一些|待|将|然后|此时|本实施|在本实施|在其他|在其它|当[其该所述]|通过|在步骤|最后|首先|其次|在上述|对此|此处|步骤|由此|还|相应|采用|从而|若|所示|例如|图\s*\d|图中|图示|表\s*\d|表中|这样|因此|所以|为此|除外|除此之外|除了|在本发明|本技术领域|同样|还可以|但是|但[是在]|相比|根据前|与此|接着|另一|类似|同理)"
)
_PATENT_BAD_START_P0_RE = re.compile(
    r"^\[\d{4}\]\s*(?:所述|上述|其中|其|该|如图|进一步|优选|可选|在此|还包括|以及|并|通过上述|此外|具体|作为|优化|综上|为了解决|为了更|在一些|待|将|然后|此时|本实施|在本实施|在其他|在其它|当|通过|在步骤|最后|首先|其次|在上述|对此|此处|步骤|由此|还|相应|采用|如|从而|若|所示|例如|图|表|这样|因此|所以|为此|该|除|在本发明|本技术领域|上述|同样|还可以|但|相比|根据前|与此|接着|另一|类似|同理)"
)
_PAPER_BAD_START_RE = re.compile(
    r"^(?:方案[一二三四五六]|本轴线|该|这|其|上述|其中|由图|由表|因此|所以|同时|此外|但是|而|并|如图|从图|在此|一是|二是|三是|根据表|可以看出|[①-⑳])"
)


def _has_context_dependency(
    t: str, *, allow_incidental_fig: bool, allow_self_list: bool
) -> bool:
    if allow_self_list and _is_self_contained_list_unit(t):
        if _HARD_DEPENDENCY_RE.search(t):
            return True
        return bool(not allow_incidental_fig and re.search(r"见[图表]|如[图表]", t))
    if not allow_incidental_fig:
        return bool(_DEPENDENCY_RE.search(t))
    if _HARD_DEPENDENCY_RE.search(t) or re.search(r"以下|如下|下列", t):
        return True
    if re.search(r"见[图表]|如[图表]", t):
        if _FIG_LED_RE.match(t):
            return True
        prose = _FIG_REF_RE.sub("", t).strip()
        if len(prose) < 35:
            return True
    return False


def grade_unit(
    u,
    kind: str,
    *,
    allow_formatted: bool,
    allow_p1_prose: bool,
) -> str:
    t = u["text"].strip()
    if u["role"] == "table":
        return "表格待逐格核验"
    if u["role"] == "normative_reference":
        if not allow_p1_prose:
            return "非完整陈述"
        if _has_illegal_text(t, allow_formatted=allow_formatted):
            return "异常文字"
        # Standard normative reference lines (e.g. "GB 50016 建筑设计防火规范") or lead-in sentence.
        if re.match(
            r"^(?:(?:GB|DB|JTG|TB|DL|SL|AQ|MT|NB|JT|CJJ|YS|SY|SH|HG|ISO|IEC)[\s/A-Z0-9\.\-—]+[\u4e00-\u9fff]|下列文件中的内容通过文中的规范性引用)",
            t,
        ):
            return ""
        return "非完整陈述"
    if u["role"] not in {"clause", "body", "term"} or not t.endswith(("。", ".")):
        return "非完整陈述"
    if _has_illegal_text(t, allow_formatted=allow_formatted):
        return "异常文字"
    if _has_context_dependency(
        t, allow_incidental_fig=allow_p1_prose, allow_self_list=allow_p1_prose
    ):
        return "引导或依赖上下文"
    if kind == "报告":
        if re.search(r"\d|[：:]", t):
            if not (
                allow_p1_prose
                and (
                    (
                        re.search(r"(?:隧道|掌子面)", t)
                        and re.search(r"[ZK]+\d+\+\d+", t)
                    )
                    or (len(t) >= 50 and re.search(r"济南绕城高速|济南隧道", t))
                    or (
                        t.startswith("技术要点主要包括") and re.search(r"隧道掌子面", t)
                    )
                )
            ):
                return "报告语境依赖"
        elif not re.search("地质|围岩|隧道|掌子面", t):
            return "报告语境依赖"
    if kind == "专利":
        if not re.search(
            "隧道|钻爆|通风|开挖|岩体|施工|掌子面|爆破|地质|本发明|本申请|本实用新型", t
        ):
            return "专利语境依赖"
        is_indep_claim = bool(
            allow_p1_prose
            and re.match(r"^1\s*\.\s*一种", t)
            and "根据权利要求" not in t
        )
        bad_pat = _PATENT_BAD_START_RE if allow_p1_prose else _PATENT_BAD_START_P0_RE
        if not is_indep_claim and (
            not re.match(r"^\[\d{4}\]\s*[\u4e00-\u9fff]{2}", t) or bad_pat.match(t)
        ):
            return "非独立条款或段落"
    elif not independent(t, False):
        if u["role"] == "term" and re.match(r"^\d+(?:\.\d+)+\s+\S+", t):
            return ""
        if (
            kind not in {"论文", "报告", "事故报告"}
            or u["role"] != "body"
            or not re.match(r"^[\u4e00-\u9fff]{3}", t)
            or len(t) < 25
            or _PAPER_BAD_START_RE.match(t)
        ):
            return "非独立条款或段落"
    return ""


def _valid_list_intro(u, kind: str) -> bool:
    t = u["text"].strip()
    if u["role"] not in {"body", "clause"} or len(t) < 8:
        return False
    if _LIST_FORBIDDEN_INTRO_RE.search(t):
        return False
    if _has_illegal_text(t, allow_formatted=True):
        return False
    if re.search(r"见[图表]|如[图表]|如说明书附图|前款|下文|下述", t):
        return False
    if kind == "专利":
        if re.match(r"^1\s*\.\s*一种", t) and t.endswith(("：", ":")):
            return True
        return bool(
            re.match(r"^\[\d{4}\]\s*[\u4e00-\u9fff]{2}", t)
            and not _PATENT_BAD_START_RE.match(t)
            and re.search(
                "隧道|钻爆|通风|开挖|岩体|施工|掌子面|爆破|地质|本发明|本申请|本实用新型",
                t,
            )
            and (t.endswith(("：", ":")) or _LIST_INTRO_CUE_RE.search(t))
        )
    if kind == "报告":
        if not re.search(r"隧道|掌子面|地质|预报|施工", t):
            return False
        return t.endswith(("：", ":")) or bool(_LIST_INTRO_CUE_RE.search(t))
    if kind == "标准":
        return bool(independent(t, False)) and (
            t.endswith(("：", ":")) or bool(_LIST_INTRO_CUE_RE.search(t))
        )
    if kind in {"论文", "事故报告"}:
        if (
            not re.match(r"^[\u4e00-\u9fff]{3}", t)
            or len(t) < 15
            or _PAPER_BAD_START_RE.match(t)
            or re.search(r"上述|前述|所述", t)
        ):
            return False
        return t.endswith(("：", ":")) or bool(_LIST_INTRO_CUE_RE.search(t))
    return False


def _detect_list_groups(flow: list[dict], kind: str) -> list[list[int]]:
    """Find candidate contiguous same-section same-page list groups."""
    groups: list[list[int]] = []
    used: set[int] = set()
    i = 0
    n = len(flow)

    def _same_scope(a, b):
        if (
            b["role"] not in {"body", "clause"}
            or b["order"] != a["order"] + 1
            or b["section"] != a["section"]
            or b["section_path"] != a["section_path"]
        ):
            return False
        bpages = {s["physical_page"] for s in b["sources"]}
        return len(bpages) == 1 and (page(b) > 1 or kind == "论文")

    while i < n:
        if i in used:
            i += 1
            continue
        # Mode 1: Explicit lead-in intro + list items.
        if _valid_list_intro(flow[i], kind):
            intro = flow[i]
            intro_text = intro["text"].strip()
            colon_intro = intro_text.endswith(("：", ":"))
            intro_pages = {s["physical_page"] for s in intro["sources"]}
            if len(intro_pages) != 1 or (page(intro) == 1 and kind != "论文"):
                i += 1
                continue
            items = [i]
            j = i + 1
            expected_num = 1
            seen_numbered = False
            while j < n and _same_scope(flow[j - 1], flow[j]):
                curr = flow[j]
                prev = flow[j - 1]
                ct = curr["text"].strip()
                pt = prev["text"].strip()
                if kind == "标准" and independent(ct, False):
                    break
                if kind == "专利" and re.match(r"^[2-9]\s*\.\s*根据权利要求", ct):
                    break
                num = _item_number(ct)
                if _LIST_ITEM_RE.match(ct):
                    if num is not None:
                        if not seen_numbered and num != 1:
                            break
                        if seen_numbered and num != expected_num:
                            break
                        seen_numbered = True
                        expected_num = num + 1
                    items.append(j)
                    j += 1
                    if not seen_numbered and ct.endswith(("。", ".")):
                        break
                    continue
                # Allow a single unnumbered continuation paragraph inside a numbered list
                # ONLY when the very next unit continues the numbering (e.g. 2) -> cont -> 3)).
                if (
                    seen_numbered
                    and j + 1 < n
                    and _same_scope(curr, flow[j + 1])
                    and _item_number(flow[j + 1]["text"].strip()) == expected_num
                    and ct.endswith(("。", "."))
                    and len(ct) >= 20
                ):
                    items.append(j)
                    j += 1
                    continue
                if (
                    colon_intro
                    and not seen_numbered
                    and pt.endswith(("：", ":", "；", ";"))
                ):
                    if ct.endswith(("；", ";")):
                        items.append(j)
                        j += 1
                        continue
                    if ct.endswith(("。", ".")):
                        items.append(j)
                        j += 1
                        break
                break

            # Require >= 2 actual items (intro + >= 2 items) for numbered or semicolon-chained lists.
            # Never pair a colon intro with a single unnumbered period-ended paragraph (avoids partial multi-para lists).
            has_semicolon_chain = any(
                flow[idx]["text"].strip().endswith(("；", ";")) for idx in items[1:-1]
            )
            min_ok = (len(items) >= 3) and (seen_numbered or has_semicolon_chain)
            if (
                min_ok
                and flow[items[-1]]["text"].strip().endswith(("。", "."))
                and not _next_continues_list(flow, items, kind)
            ):
                all_text = "\n".join(flow[idx]["text"].strip() for idx in items)
                if not _LIST_FORBIDDEN_INTRO_RE.search(all_text):
                    items_ok = True
                    for idx in items[1:]:
                        it = flow[idx]["text"].strip()
                        if _has_illegal_text(it, allow_formatted=True):
                            items_ok = False
                            break
                        if _has_context_dependency(
                            it, allow_incidental_fig=True, allow_self_list=True
                        ) and not re.search(r"所述", it):
                            items_ok = False
                            break
                        if re.search(r"如说明书附图|前款|下文|下述", it):
                            items_ok = False
                            break
                    if items_ok:
                        groups.append(items)
                        used.update(items)
                        i = items[-1] + 1
                        continue

        # Mode 2: Section-initial numbered list (1) / (1) / S1、 directly under a section heading.
        u = flow[i]
        ut = u["text"].strip()
        is_section_first = i == 0 or flow[i - 1]["section"] != u["section"]
        upages = {s["physical_page"] for s in u["sources"]}
        if (
            is_section_first
            and u["role"] in {"body", "clause"}
            and len(upages) == 1
            and (page(u) > 1 or kind == "论文")
            and _item_number(ut) == 1
            and not _LIST_FORBIDDEN_INTRO_RE.search(ut)
            and not (kind == "专利" and re.match(r"^1\s*\.", ut))
        ):
            items = [i]
            expected_num = 2
            j = i + 1
            while j < n and _same_scope(flow[j - 1], flow[j]):
                ct = flow[j]["text"].strip()
                if _item_number(ct) == expected_num:
                    items.append(j)
                    expected_num += 1
                    j += 1
                else:
                    break
            if (
                len(items) >= 2
                and flow[items[-1]]["text"].strip().endswith(("。", "."))
                and not _next_continues_list(flow, items, kind)
            ):
                # Require substantial prose & no context-dependent figure/claim references.
                all_text = "\n".join(flow[idx]["text"].strip() for idx in items)
                if (
                    len(all_text) >= 40
                    and not _LIST_FORBIDDEN_INTRO_RE.search(all_text)
                    and not any(
                        _has_illegal_text(
                            flow[idx]["text"].strip(), allow_formatted=True
                        )
                        or re.search(
                            r"见[图表]|如[图表]|如说明书附图|前款|下文|下述",
                            flow[idx]["text"],
                        )
                        for idx in items
                    )
                    and (
                        kind != "报告"
                        or re.search(r"《[^》]+》|隧道|掌子面|地质|预报", all_text)
                    )
                ):
                    groups.append(items)
                    used.update(items)
                    i = items[-1] + 1
                    continue

        i += 1
    return groups


def _is_paper_body_on_p1(u, cover_heading_blocks: set[str]) -> bool:
    """True for page-1 prose paragraphs in academic papers under a body section heading."""
    if u["role"] != "body" or page(u) != 1 or not u["section_path"]:
        return False
    # Exclude paragraphs attached only to the paper title / cover metadata.
    return not set(u["section_path"]).issubset(cover_heading_blocks)


def assess_with_groups(filename, artifact, report, pdf_pages, stage="P1-B3"):
    """Evaluate offline RAG eligibility and return (fatal, info, reasons, atomic_groups)."""
    if stage not in STAGES:
        raise ValueError(f"invalid stage: {stage}")
    stage_idx = STAGES.index(stage)
    use_a1 = stage_idx >= 1  # canonical formula/escape/punctuation verify
    use_a2 = stage_idx >= 2  # patent cover section strip + safe doc-level refinements
    use_b1 = stage_idx >= 3  # atomic list intro + items grouping + multiline lists
    use_b2 = (
        stage_idx >= 4
    )  # legal Markdown pipe tables + HTML tables + appendix captions
    use_b3 = stage_idx >= 5  # digest benign upstream policy hints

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
    raw_canon = list(map(canonical_verify_text, pdf_pages))
    kind = genre(filename, us, allow_accident_report=use_a2)
    patent = kind == "专利"

    fatal, info = verify_doc(filename, us, raw, kind, allow_p1_doc=use_a2)
    fatal.update(
        safeguards(
            us,
            g["groups"],
            raw,
            kind,
            skip_patent_cover_unresolved=use_a2,
        )
    )
    if rag["decision"] != "review":
        fatal.add("原阻断" if rag["decision"] == "block" else "原通过另走严格路径")
    if not report["source_verified"]:
        fatal.add("来源未证实")
    if order_risk(
        [u for u in us if not patent or page(u) > 1],
        patent=patent,
        horizontal_bands=use_a2,
    ):
        fatal.add("阅读顺序或坐标待核")

    # Identify paper cover title headings on page 1 (to distinguish from page-1 Section 1 headings).
    cover_title_blocks = {
        s["block"]
        for u in us
        if page(u) == 1
        and u["role"] == "heading"
        and (
            fold(u["text"]) == info[2]
            or re.search(
                r"摘要|abstract|关键词|keywords", fold(u["text"]), re.IGNORECASE
            )
            or not re.match(
                r"^(?:\d|一、|引言|前言|绪论|概述|工程概况)", u["text"].strip()
            )
        )
        for s in u["sources"]
    }

    reasons = defaultdict(set)
    blocks = defaultdict(set)
    neighbor_blocks = set()
    structural = set()
    all_ids = {u["id"] for u in us}
    known = {s["block"] for u in us for s in u["sources"]}

    decimal_spacing_uids = set()
    for group in g["groups"]:
        f = group["family"]
        if group["risk"] == "low":
            if use_b3 and f in BENIGN_M7_LOW:
                continue
            for loc in group["locations"]:
                blocks[f"/pages/{loc['page_idx']}/blocks/{loc['block_idx']}"].add(
                    "低风险锚点"
                )
            continue
        if group["risk"] not in {"low", "medium"}:
            fatal.add("高风险")
        if (
            f not in p0.LOCAL
            or not group["locations"]
            or set(group["unit_ids"]) - all_ids
        ):
            fatal.add("无法界定:" + f)
        if use_b3 and f in POLICY_HINT_M7_MEDIUM:
            continue
        if use_b3 and f == "decimal_spacing":
            decimal_spacing_uids.update(group["unit_ids"])
            continue
        for uid in group["unit_ids"]:
            reasons[uid].add(f)
        for loc in group["locations"]:
            p_idx, b_idx = loc["page_idx"], loc["block_idx"]
            key = f"/pages/{p_idx}/blocks/{b_idx}"
            if key not in known:
                fatal.add("无法定位风险块")
            blocks[key].add(f)
            if f != "decimal_spacing":
                structural.add(key)
                for near in (b_idx - 1, b_idx + 1):
                    neighbor_blocks.add(f"/pages/{p_idx}/blocks/{near}")

    for u in us:
        rr = set(u["review_reasons"])
        undigested_rr = rr - POLICY_HINT_M6 if use_b3 else rr
        m6_review_issue = bool(undigested_rr) or (
            u["status"] == "review" and (not use_b3 or not rr or bool(undigested_rr))
        )
        if (
            m6_review_issue
            or reasons[u["id"]] - {"decimal_spacing"}
            or (
                u["role"] == "heading"
                and (not fold(u["text"]) or CONTROL.search(u["text"]))
            )
        ):
            structural.update(s["block"] for s in u["sources"])

    while True:
        size = len(structural)
        for u in us:
            eff = (
                [b for b in u["section_path"] if not b.startswith("/pages/0/")]
                if (use_a2 and patent and page(u) > 1)
                else u["section_path"]
            )
            if structural.intersection(eff):
                structural.update(s["block"] for s in u["sources"])
        if len(structural) == size:
            break

    list_groups = _detect_list_groups(flow, kind) if use_b1 else []
    idx_to_group: dict[int, list[int]] = {}
    for grp in list_groups:
        for idx in grp:
            idx_to_group[idx] = grp

    for i, u in enumerate(flow):
        uid = u["id"]
        why = reasons[uid]
        t = u["text"].strip()
        for s in u["sources"]:
            why.update(blocks[s["block"]])
            if s["block"] in neighbor_blocks:
                # In P1-B3, do not let neighbor-block contagion reject an independent numbered
                # standard clause or an independently captioned table that has zero direct M7 risk.
                exempt_neighbor = (
                    use_b3
                    and not blocks[s["block"]]
                    and not u["review_reasons"]
                    and (
                        (
                            kind == "标准"
                            and u["role"] == "clause"
                            and independent(t, False)
                        )
                        or (u["role"] == "table" and bool(_CAPTION_RE.search(t)))
                    )
                )
                if not exempt_neighbor:
                    why.add("邻块待核")

        multi_page = len({s["physical_page"] for s in u["sources"]}) != 1
        on_cover = page(u) == 1 and not (
            use_a2 and kind == "论文" and _is_paper_body_on_p1(u, cover_title_blocks)
        )
        if multi_page or on_cover:
            why.add("跨页或封面")

        rr = set(u["review_reasons"])
        if use_b3:
            if rr - POLICY_HINT_M6 or (
                u["status"] != "ready" and (not rr or bool(rr - POLICY_HINT_M6))
            ):
                why.add("M6未就绪")
        elif u["review_reasons"] or u["status"] != "ready":
            why.add("M6未就绪")

        if use_a2 and patent and page(u) > 1:
            if not u["section_path"]:
                why.add("章节缺失或源自封面")
            eff_path = [b for b in u["section_path"] if not b.startswith("/pages/0/")]
        else:
            if not u["section_path"] or (
                patent and any(b.startswith("/pages/0/") for b in u["section_path"])
            ):
                why.add("章节缺失或源自封面")
            eff_path = u["section_path"]

        if structural.intersection(eff_path) or set(u["section_path"]) - known:
            why.add("章节依赖隔离")

        pg = page(u) - 1
        page_verified = True
        if not fatal:
            original = raw[pg]
            original_canon = raw_canon[pg]
            if (
                kind in {"标准", "专利"}
                and info[1]
                and info[0] not in original
                or kind == "报告"
                and info[2] not in original
            ):
                why.add("原页编号不符")
            if u["role"] == "table":
                if not use_b2 and (
                    not t
                    or (
                        not verify_on_page(t, original_canon)
                        if use_a1
                        else fold(t) not in original
                    )
                ):
                    why.add("原页文本未互证")
                    page_verified = False
            else:
                if not t or (
                    not verify_on_page(t, original_canon)
                    if use_a1
                    else fold(t) not in original
                ):
                    why.add("原页文本未互证")
                    page_verified = False
        if use_b3 and uid in decimal_spacing_uids and not page_verified:
            why.add("decimal_spacing")

        if u["role"] == "table":
            if use_b2 and not fatal:
                tbl_err = verify_table_unit(u, raw_canon[pg], kind)
                if tbl_err:
                    why.add(tbl_err)
            else:
                why.add("表格待逐格核验")
        elif i in idx_to_group:
            pass
        else:
            reason = grade_unit(
                u,
                kind,
                allow_formatted=use_a1,
                allow_p1_prose=use_b1,
            )
            if reason:
                why.add(reason)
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
                    and not re.match(r"^\[\d{4}\]", t)
                ):
                    why.add("断句关联")

    admitted_groups: list[tuple[str, ...]] = []
    if use_b1:
        for grp in list_groups:
            uids = tuple(flow[idx]["id"] for idx in grp)
            if fatal or any(reasons[uid] for uid in uids):
                for uid in uids:
                    if not reasons[uid]:
                        reasons[uid].add("列表组内含隔离项")
            else:
                admitted_groups.append(uids)

    rejected = set()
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

    if use_b1:
        final_groups = []
        for uids in admitted_groups:
            if any(reasons[uid] for uid in uids):
                for uid in uids:
                    if not reasons[uid]:
                        reasons[uid].add("列表组内含隔离项")
            else:
                final_groups.append(uids)
        admitted_groups = final_groups

    return (
        sorted(fatal),
        info,
        {u["id"]: sorted(reasons[u["id"]] | fatal) for u in flow},
        admitted_groups,
    )


def assess(filename, artifact, report, pdf_pages, stage="P1-B3"):
    fatal, info, reasons, _ = assess_with_groups(
        filename, artifact, report, pdf_pages, stage=stage
    )
    return fatal, info, reasons
