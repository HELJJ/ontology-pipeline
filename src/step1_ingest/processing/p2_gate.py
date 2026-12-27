"""P2 offline RAG selection: English language branch + pure-scan dual-engine OCR.

Consumes no adjudications, defect lists, or document-ID allowlists.
Preserves 100% parity with P1 on all Chinese non-scan documents.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any

from . import p0_gate as p0
from . import p1_gate as p1
from . import p2_ocr
from .partial_gate import CONTROL, identity, page
from .quality_gate import fingerprint
from .semantic_units import READABLE

STAGES = ("P1", "P2-EN1", "P2-EN2", "P2-SCAN")

_LIGATURES = (
    ("\ufb00", "ff"),
    ("\ufb01", "fi"),
    ("\ufb02", "fl"),
    ("\ufb03", "ffi"),
    ("\ufb04", "ffl"),
    ("\ufb05", "st"),
    ("\ufb06", "st"),
)

_EN_BACKMATTER_RE = re.compile(
    r"^(?:references|acknowledg(?:e)?ments?|author\s+contributions?|"
    r"credit\s+authorship|funding|conflicts?\s+of\s+interest|"
    r"declaration\s+of\s+competing\s+interest|competing\s+interests?|"
    r"data\s+availability(?:\s+statement)?|institutional\s+review\s+board|"
    r"informed\s+consent|further\s+reading|additional\s+information|"
    r"abbreviations?|nomenclature|citation:?|article\s+info|"
    r"a\s+r\s+t\s+i\s+c\s+l\s+e\s+i\s+n\s+f\s+o)$",
    re.IGNORECASE,
)

_EN_CAPTION_RE = re.compile(
    r"(?:^|\n)\s*(?:\|\s*)?tab(?:le|\.)\s*[A-Za-z]?\d+(?:[\.\-]\d+)*\b",
    re.IGNORECASE,
)
_EN_CAPTION_NUM_RE = re.compile(
    r"(?:^|\n)\s*(?:\|\s*)?tab(?:le|\.)\s*([A-Za-z]?\d+(?:[\.\-]\d+)*)\b",
    re.IGNORECASE,
)
_EN_CONT_TABLE_RE = re.compile(r"\b(?:continued|cont\.)\b", re.IGNORECASE)

_EN_BAD_START_RE = re.compile(
    r"^(?:"
    r"(?:It|Its|They|Their|Them|He|She|We\s+also|However|Moreover|Furthermore|"
    r"Therefore|Thus|Hence|Meanwhile|Similarly|Likewise|Instead|Nevertheless|"
    r"Nonetheless|Additionally|In\s+addition|Consequently|As\s+a\s+result|"
    r"As\s+shown\s+in|As\s+seen\s+in|As\s+can\s+be\s+seen|As\s+depicted|"
    r"As\s+illustrated|As\s+listed|As\s+mentioned|As\s+described|As\s+discussed|"
    r"Where|Here|Above|Below|The\s+above|The\s+former|The\s+latter|"
    r"These\s+(?:results|values|data|figures|curves|points|parameters|errors)|"
    r"Those|Such\s+(?:a|an)?\s*(?:results|phenomena|behavior|changes)|"
    r"Then|Next|Finally|Secondly|Thirdly|Lastly|Subsequently)\b|"
    r"(?:Figs?\.|Figures?|Tables?|Tabs?\.|Equations?|Eqs?\.)\s*[A-Za-z]?\d+"
    r")"
)

_EN_HARD_DEP_RE = re.compile(
    r"\b(?:as\s+follows|the\s+following|listed\s+below|shown\s+below|"
    r"described\s+below|given\s+below|above-mentioned|aforementioned|"
    r"mentioned\s+above|described\s+above|discussed\s+above|previous\s+section|"
    r"next\s+section|following\s+section|preceding\s+section)\b",
    re.IGNORECASE,
)

_EN_FIG_REF_RE = re.compile(
    r"(?:\([^()]{0,40}\b(?:Figs?\.|Figures?|Tables?|Tabs?\.)\s*\d[^()]{0,25}\)|"
    r"\b(?:as\s+)?(?:shown|illustrated|depicted|presented|seen|listed)\s+in\s+"
    r"(?:Figs?\.|Figures?|Tables?|Tabs?\.)\s*[A-Za-z]?\d[\w\.\-\(\),\sand]*)",
    re.IGNORECASE,
)

_EN_LIST_INTRO_RE = re.compile(
    r"(?:as\s+follows|the\s+following[^.!?]{0,40}|follows|steps|aspects|factors|"
    r"conclusions|points|reasons|categories|types|principles|requirements|conditions)\s*:\s*$",
    re.IGNORECASE,
)
_EN_LIST_ITEM_RE = re.compile(
    r"^(?:\(\d+\)|\d+[\.\)]|\([a-z]\)|[a-z]\)|\([ivx]+\)|[-•●▪])\s+\S",
    re.IGNORECASE,
)
_EN_NUM_EXTRACT_RE = re.compile(r"^(?:\((\d+)\)|(\d+)[\.\)])\s+\S")


def en_canonical_verify_text(text: str, *, strip_soft_hyphen: bool = True) -> str:
    """Lossless English canonicalization for original-page cross-verification.

    Handles line-wrap hyphenation (`word-\\nnext` -> `wordnext`), PDF typographic
    ligatures (`fi/fl/ff/ffi/ffl`), optional invisible soft hyphens (`U+00AD`),
    and delegates inline LaTeX/HTML/punctuation normalization to P1 without
    dropping digits, letters, or punctuation tokens.
    """
    t = re.sub(r"([A-Za-z])-\s*\n\s*([A-Za-z])", r"\1\2", text)
    if strip_soft_hyphen:
        t = t.replace("\xad", "")
    for lig, rep in _LIGATURES:
        t = t.replace(lig, rep)
    return p1.canonical_verify_text(t)


def _en_verify_on_page(text: str, raw_page_canon: str) -> bool:
    ct = en_canonical_verify_text(text)
    return bool(ct and ct in raw_page_canon)


def word_boundaries_match(text: str, local: str) -> bool:
    """Check word segmentation separately because canonicalization erases spaces."""

    def tokens(value):
        value = unicodedata.normalize("NFKC", p1._INLINE_HTML_RE.sub("", value))
        value = re.sub(r"([A-Za-z])[-\xad]\s*\n\s*([A-Za-z])", r"\1\2", value)
        return " " + " ".join(re.findall(r"[A-Za-z]+", value)) + " "

    return tokens(text) in tokens(local)


def local_evidence(pdf, units):
    """Read text in physical source boxes, in source order, without column sorting."""
    import pymupdf

    result = {}
    for u in units:
        if u["role"] not in READABLE:
            continue
        fragments = []
        for src in u["sources"]:
            box = src["evidence"].get("bbox")
            if not box or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
                break
            p = pdf[src["physical_page"] - 1]
            clip = pymupdf.Rect(box) * pymupdf.Matrix(p.rect.width, p.rect.height)
            fragments.append(p.get_text(clip=clip + (-2, -2, 2, 2)))
        else:
            result[u["id"]] = "\n".join(fragments)
    return result


def _strip_md_link(text: str) -> str:
    return re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text)


def is_english_paper(filename: str, units: list[dict], pdf_pages: list[str]) -> bool:
    """Detect English academic papers by body language ratio and page-1 structure."""
    joined_pdf = "\n".join(pdf_pages)
    if len(joined_pdf.strip()) < 500:
        return False
    zh_chars = len(re.findall(r"[\u4e00-\u9fff]", joined_pdf))
    en_chars = len(re.findall(r"[A-Za-z]", joined_pdf))
    if en_chars < 1500 or en_chars / max(1, en_chars + zh_chars) < 0.80:
        return False
    p1_text = " ".join(u["text"] for u in units if page(u) == 1)
    headings = [u["text"].strip() for u in units if u["role"] == "heading"]
    has_p1_heading = any(
        page(u) == 1 and u["role"] == "heading" and len(u["text"].strip()) >= 20
        for u in units
    )
    has_academic_cue = bool(
        re.search(
            r"\b(?:abstract|introduction|keywords?|doi|received|accepted|references)\b",
            p1_text + " " + " ".join(headings),
            re.IGNORECASE,
        )
    )
    return has_p1_heading and has_academic_cue


def is_pure_scan(pdf_pages: list[str]) -> bool:
    return bool(pdf_pages) and sum(len(p.strip()) for p in pdf_pages) == 0


def verify_en_doc(
    units: list[dict], raw_en_canon: list[str]
) -> tuple[set[str], tuple[str, str, str]]:
    """Verify English academic paper identity against original PDF page 1."""
    errors: set[str] = set()
    front = raw_en_canon[0] if raw_en_canon else ""
    if not front:
        errors.add("原件封面文本未互证")
        return errors, ("", "", "")

    p1_headings = [u for u in units if page(u) == 1 and u["role"] == "heading"]
    matched_title = ""
    for h in p1_headings:
        cleaned = _strip_md_link(h["text"]).strip()
        if len(re.findall(r"[A-Za-z]{2,}", cleaned)) < 4:
            continue
        if CONTROL.search(cleaned):
            errors.add("封面乱码")
            continue
        if en_canonical_verify_text(cleaned) in front:
            matched_title = cleaned
            break

    if not matched_title:
        errors.add("英文论文题名未互证")

    all_headings = [u for u in units if u["role"] == "heading"]
    if len(all_headings) < 2:
        errors.add("英文论文结构不完整")

    return errors, ("", "", matched_title)


def en_order_risk(units: list[dict]) -> bool:
    """Academic English reading-order check.

    Pages > 1 use the exact strict P1 reading-order check (zero relaxation).
    Page 1 allows a standard narrow left metadata sidebar (`r <= 0.28`, such as
    MDPI/Frontiers/Elsevier Citation/Article-Info column) alongside the main
    column (`x >= 0.26`), while enforcing strict monotonic vertical order within
    both the sidebar and the main column independently.
    """
    p1_units = [u for u in units if page(u) == 1]
    later_units = [u for u in units if page(u) > 1]
    if p1.order_risk(later_units, patent=False, horizontal_bands=True):
        return True
    if not p1.order_risk(p1_units, patent=False, horizontal_bands=True):
        return False

    # Check whether page 1 fits the clean left-metadata-sidebar + main-column layout.
    sidebar: list[dict] = []
    main_col: list[dict] = []
    for u in p1_units:
        if u["role"] not in READABLE | {"heading"}:
            continue
        first_src = next((s for s in u["sources"] if s["physical_page"] == 1), None)
        if not first_src or not first_src["evidence"].get("bbox"):
            return True
        x, y, r, b = first_src["evidence"]["bbox"]
        if not (0 <= x < r <= 1 and 0 <= y < b <= 1):
            return True
        if r <= 0.28:
            # Sidebar must only hold short metadata/keywords/article-info/article badge.
            sidebar.append(u)
        else:
            main_col.append(u)

    if not sidebar or not main_col:
        return True

    # Verify strict vertical ordering within the left sidebar itself.
    last_y = -1.0
    for u in sidebar:
        for s in u["sources"]:
            if s["physical_page"] != 1:
                return True
            x, y, r, b = s["evidence"]["bbox"]
            if r > 0.28 or y < last_y - 0.015:
                return True
            last_y = max(last_y, b)

    # Verify strict P1 reading order within the main page-1 column (clipping any
    # multi-page continuation tail to page 1 only for the page-1 check).
    main_p1_only = []
    for u in main_col:
        p1_srcs = [s for s in u["sources"] if s["physical_page"] == 1]
        if p1_srcs:
            main_p1_only.append({**u, "sources": p1_srcs})
    return p1.order_risk(main_p1_only, patent=False, horizontal_bands=True)


def en_safeguards(
    units: list[dict], groups: list[dict], raw_en_strict: list[str]
) -> set[str]:
    """Doc-level safeguards for English papers preserving zero-leakage.

    Keeps soft hyphens (U+00AD) intact in doc-level `unresolved_boundary` checks
    so Elsevier-style cross-column boundary defects (e.g. broken continuations)
    are never silently masked.
    """
    errors = set()
    for g in groups:
        if g["risk"] != "low" and g["family"] in {
            "open_condition",
            "special_character",
        }:
            errors.add("未闭合条件或异常字符")
    previous_table = None
    for u in units:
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
            and en_canonical_verify_text(u["text"], strip_soft_hyphen=False)
            not in raw_en_strict[page(u) - 1]
        ):
            errors.add("未决断点正文失配")
    return errors


def _is_en_backmatter_heading(text: str) -> bool:
    clean = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", text.strip())
    clean = re.sub(r"[:：]+$", "", clean).strip()
    return bool(_EN_BACKMATTER_RE.match(clean))


def _is_en_heading_corrupt(u: dict, raw_en_canon: list[str]) -> bool:
    t = _strip_md_link(u["text"]).strip()
    if not t or CONTROL.search(t):
        return True
    # Reject headings that are actually mid-sentence prose fragments (start with digit+decimal or lowercase).
    if re.match(r"^(?:\d+\.\d+\s*[a-zA-Z%/]+|[a-z]|\.\s*\.)", t):
        return True
    # Reject headings whose text fails original-page corroboration (catches glued headings like "2. ...2.1. ...").
    pg = page(u) - 1
    return bool(
        0 <= pg < len(raw_en_canon) and not _en_verify_on_page(t, raw_en_canon[pg])
    )


def _has_en_illegal_text(t: str) -> bool:
    if re.search(r"&[A-Za-z]+(?![A-Za-z;])|\ufffd", t):
        return True
    if CONTROL.search(t) or not t:
        return True
    if "..." in t or "………" in t:
        return True
    if t.count("$") % 2 != 0:
        return True
    if "|" in t and not re.search(r"\\\|", t):
        return True
    stripped = p1._INLINE_HTML_RE.sub("", t)
    if p1._ANY_HTML_TAG_RE.search(stripped):
        return True
    no_math = re.sub(r"\$[^$]+\$", "", stripped)
    if re.search(r"[<>]", no_math):
        cleaned = re.sub(r"[<>]=?\s*[\d\-]", "", no_math)
        if re.search(r"[<>]", cleaned):
            return True
    return False


def _is_en_abstract(t: str) -> bool:
    return bool(
        re.match(r"^(?:\*\*)?Abstract\b(?:\*\*)?\s*[:.]?", t.strip(), re.IGNORECASE)
    )


def grade_english_unit(u: dict) -> str:
    """Strict quality gate for English academic paper body paragraphs."""
    t = u["text"].strip()
    if u["role"] == "table":
        return "表格待逐格核验"
    if u["role"] != "body":
        return "非英文正文"
    if _has_en_illegal_text(t):
        return "异常文字"
    if not t.endswith("."):
        return "非完整陈述"

    # Strip optional leading "**Abstract:**" marker for prose checks.
    body = re.sub(
        r"^(?:\*\*)?Abstract\b(?:\*\*)?\s*[:.]?\s*", "", t, flags=re.IGNORECASE
    )
    if not body or not re.match(r"^[A-Z]", body):
        return "非独立英文段落"

    # Require substantive prose (prevents metadata lines, author lists, captions, short fragments).
    words = re.findall(r"[A-Za-z]{2,}", body)
    if len(body) < 60 or len(words) < 10:
        return "英文段落过短"

    # Reject metadata / correspondence / copyright / citation / keywords blocks.
    if re.match(
        r"^(?:\*\*)?(?:Keywords?|Citation|Copyright|Received|Accepted|Published|"
        r"Academic\s+Editor|Edited\s+by|Reviewed\s+by|Correspondence|Specialty\s+section|"
        r"OPEN\s+ACCESS|Article\b|Manuscript\s+received|State\s+Key\s+Laboratory|"
        r"School\s+of\b|College\s+of\b|Department\s+of\b|Faculty\s+of\b)",
        t,
        re.IGNORECASE,
    ):
        return "英文元信息段落"

    # Reject context-dependent openers unless clearly self-contained ("This study/paper/work/article").
    if re.match(
        r"^(?:[A-Z][a-z]+\s+(?:(?:of|and|the)\s+)?){3,}[A-Z]|^(?:Firstly|Among them|In the formula|The (?:second|third) step|In contrast)\b",
        body,
    ):
        return "标题粘连或承接前文"
    if re.search(r"\b(?:the above|equations?|eqs?\.)\b", body, re.IGNORECASE):
        return "依赖公式或上文"
    if _EN_BAD_START_RE.match(body):
        return "英文语境依赖"
    if re.match(r"^This\s+", body) and not re.match(
        r"^This\s+(?:study|paper|work|article|research|review|investigation|method|model|approach)\b",
        body,
    ):
        return "英文语境依赖"

    if _EN_HARD_DEP_RE.search(body):
        return "引导或依赖上下文"

    # Reject figure/table-dependent prose if stripping incidental citations leaves < 110 chars.
    if re.search(r"\b(?:Figs?\.|Figures?|Tables?|Tabs?\.)\s*\d+", body, re.IGNORECASE):
        prose = _EN_FIG_REF_RE.sub("", body).strip()
        if len(prose) < 110:
            return "英文图表强依赖"

    return ""


def verify_en_table_unit(u: dict, raw_en_canon: str, local: str) -> str:
    """Validate legal English Markdown pipe tables and HTML tables cell-by-cell."""
    t = u["text"].strip()
    if CONTROL.search(t) or not t:
        return "异常文字"
    if _EN_CONT_TABLE_RE.search(t):
        return "续表未证实"
    if "..." in t or "………" in t:
        return "异常文字"

    caption_match = _EN_CAPTION_RE.search(t)
    if not caption_match:
        return "表题缺失"

    prefix_text = ""
    cell_tokens: list[str] = []
    if re.search(r"(?:col|row)span|<su[bp]>|\$|[⁰¹²³⁴⁵⁶⁷⁸⁹]", t, re.IGNORECASE):
        return "合并或上下标待核"
    if "<table" in t:
        parsed = p1._parse_html_table(t)
        if not parsed:
            return "表格结构待核"
        prefix_text, cells = parsed
        cell_tokens = [c for c in cells if c]
    else:
        lines = [ln for ln in t.splitlines() if ln.strip()]
        parsed = p1._parse_md_table(lines)
        if not parsed:
            return "表格结构待核"
        prefix_lines, rows = parsed
        prefix_text = "\n".join(prefix_lines)
        cell_tokens = [c for row in rows for c in row if c]

    # Reject multi-caption attachment.
    prefix_caps = {m.lower() for m in _EN_CAPTION_NUM_RE.findall(prefix_text)}
    if len(prefix_caps) > 1:
        return "多表题混挂"

    # Reject garbled or duplicated table captions (e.g. "ble 3...Table 3...").
    if prefix_text.strip() and not _en_verify_on_page(
        prefix_text.strip(), raw_en_canon
    ):
        return "表题或前文未互证"

    cells = [en_canonical_verify_text(c) for c in cell_tokens]
    if len(cells) < 4 or not all(cells) or len(prefix_caps) != 1:
        return "表格内容不足"
    if re.search(r"[a-zA-Z][23]\b|\\\\", t):
        return "表格上下标或转义待核"
    if "".join(cells) != en_canonical_verify_text(local):
        return "表格行序或单元格未互证"
    return ""


def _en_item_num(text: str) -> int | None:
    m = _EN_NUM_EXTRACT_RE.match(text.strip())
    if not m:
        return None
    val = m.group(1) or m.group(2)
    return int(val) if val and val.isdigit() else None


def _detect_en_list_groups(flow: list[dict]) -> list[list[int]]:
    """Detect contiguous same-section same-page English lead-in + list item groups."""
    groups: list[list[int]] = []
    used: set[int] = set()
    n = len(flow)
    i = 0

    def _same_scope(a: dict, b: dict) -> bool:
        if (
            b["role"] != "body"
            or b["order"] != a["order"] + 1
            or b["section"] != a["section"]
            or b["section_path"] != a["section_path"]
        ):
            return False
        bpages = {s["physical_page"] for s in b["sources"]}
        return len(bpages) == 1 and page(b) == page(a) > 1

    while i < n:
        if i in used:
            i += 1
            continue
        u = flow[i]
        ut = u["text"].strip()
        upages = {s["physical_page"] for s in u["sources"]}
        if (
            u["role"] == "body"
            and len(upages) == 1
            and page(u) > 1
            and ut.endswith(":")
            and len(ut) >= 25
            and re.match(r"^[A-Z]", ut)
            and not _has_en_illegal_text(ut)
            and not _EN_BAD_START_RE.match(ut)
            and bool(
                _EN_LIST_INTRO_RE.search(ut)
                or len(re.findall(r"[A-Za-z]{2,}", ut)) >= 6
            )
        ):
            items = [i]
            j = i + 1
            expected = 1
            seen_num = False
            while j < n and _same_scope(flow[j - 1], flow[j]):
                ct = flow[j]["text"].strip()
                if not _EN_LIST_ITEM_RE.match(ct):
                    break
                num = _en_item_num(ct)
                if num is not None:
                    if not seen_num and num != 1:
                        break
                    if seen_num and num != expected:
                        break
                    seen_num = True
                    expected = num + 1
                items.append(j)
                j += 1
            # Ensure no dropped continuation item immediately follows in same section.
            dropped_next = False
            if len(items) >= 3 and items[-1] + 1 < n:
                nxt = flow[items[-1] + 1]
                if nxt["section"] == u["section"]:
                    nt = nxt["text"].strip()
                    if _EN_LIST_ITEM_RE.match(nt):
                        dropped_next = True
            if (
                len(items) >= 3
                and not dropped_next
                and flow[items[-1]]["text"].strip().endswith(".")
                and all(
                    not _has_en_illegal_text(flow[idx]["text"].strip())
                    for idx in items[1:]
                )
            ):
                groups.append(items)
                used.update(items)
                i = items[-1] + 1
                continue
        i += 1
    return groups


def _assess_english(
    filename: str,
    artifact: dict,
    report: dict,
    pdf_pages: list[str],
    *,
    allow_en_struct: bool,
    evidence: dict,
) -> tuple[
    list[str], tuple[str, str, str], dict[str, list[str]], list[tuple[str, ...]]
]:
    g = report["gate"]
    rag = g["purposes"]["rag"]
    us = artifact["units"]
    flow = [u for u in us if u["role"] in READABLE]

    raw_en = [en_canonical_verify_text(p, strip_soft_hyphen=True) for p in pdf_pages]
    raw_en_strict = [
        en_canonical_verify_text(p, strip_soft_hyphen=False) for p in pdf_pages
    ]
    fatal, info = verify_en_doc(us, raw_en)
    fatal.update(en_safeguards(us, g["groups"], raw_en_strict))
    if rag["decision"] != "review":
        fatal.add("原阻断" if rag["decision"] == "block" else "原通过另走严格路径")
    if not report["source_verified"]:
        fatal.add("来源未证实")
    if en_order_risk(us):
        fatal.add("阅读顺序或坐标待核")

    # Classify page-1 cover-title/metadata headings vs real body headings (Abstract / Introduction).
    cover_title_blocks = {
        s["block"]
        for u in us
        if page(u) == 1
        and u["role"] == "heading"
        and not re.match(
            r"^(?:1\.?\s*introduction|introduction|abstract|a\s+b\s+s\s+t\s+r\s+a\s+c\s+t)$",
            u["text"].strip(),
            re.IGNORECASE,
        )
        for s in u["sources"]
    }
    backmatter_blocks = {
        s["block"]
        for u in us
        if u["role"] == "heading" and _is_en_backmatter_heading(u["text"])
        for s in u["sources"]
    }

    reasons: dict[str, set[str]] = defaultdict(set)
    blocks: dict[str, set[str]] = defaultdict(set)
    neighbor_blocks: set[str] = set()
    structural: set[str] = set()
    all_ids = {u["id"] for u in us}
    known = {s["block"] for u in us for s in u["sources"]}

    decimal_spacing_uids: set[str] = set()
    for group in g["groups"]:
        f = group["family"]
        if group["risk"] == "low":
            if f in p1.BENIGN_M7_LOW:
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
        if f in p1.POLICY_HINT_M7_MEDIUM:
            continue
        if f == "decimal_spacing":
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
            structural.add(key)
            for near in (b_idx - 1, b_idx + 1):
                neighbor_blocks.add(f"/pages/{p_idx}/blocks/{near}")

    for u in us:
        rr = set(u["review_reasons"])
        undigested_rr = rr - p1.POLICY_HINT_M6
        m6_review_issue = bool(undigested_rr) or (
            u["status"] == "review" and (not rr or bool(undigested_rr))
        )
        corrupt_heading = u["role"] == "heading" and _is_en_heading_corrupt(u, raw_en)
        if m6_review_issue or reasons[u["id"]] or corrupt_heading:
            structural.update(s["block"] for s in u["sources"])

    while True:
        size = len(structural)
        for u in us:
            if structural.intersection(u["section_path"]):
                structural.update(s["block"] for s in u["sources"])
        if len(structural) == size:
            break

    list_groups = _detect_en_list_groups(flow) if allow_en_struct else []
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
                exempt_neighbor = (
                    not blocks[s["block"]]
                    and not u["review_reasons"]
                    and allow_en_struct
                    and u["role"] == "table"
                    and bool(_EN_CAPTION_RE.search(t))
                )
                if not exempt_neighbor:
                    why.add("邻块待核")

        multi_page = len({s["physical_page"] for s in u["sources"]}) != 1
        on_cover = page(u) == 1 and not (
            u["role"] == "body"
            and (
                _is_en_abstract(t)
                or (
                    u["section_path"]
                    and not set(u["section_path"]).issubset(cover_title_blocks)
                )
            )
        )
        if multi_page or on_cover:
            why.add("跨页或封面")

        rr = set(u["review_reasons"])
        if rr - p1.POLICY_HINT_M6 or (
            u["status"] != "ready" and (not rr or bool(rr - p1.POLICY_HINT_M6))
        ):
            why.add("M6未就绪")

        if not u["section_path"]:
            why.add("章节缺失或源自封面")
        if backmatter_blocks.intersection(u["section_path"]):
            why.add("文末非正文区块")
        if structural.intersection(u["section_path"]) or set(u["section_path"]) - known:
            why.add("章节依赖隔离")

        pg = page(u) - 1
        local = evidence.get(uid, "")
        if re.match(
            r"^(?:[•●▪]\s+[A-Z][a-z]+\s+(?:[a-z]+\s+){0,2}[A-Z]|[A-Z][a-z]+\s+of\s+[A-Z][a-z]+\s+[A-Z])",
            t,
        ):
            why.add("行内标题疑似粘连")
        if "$" in t or any(s.get("formulas") for s in u["sources"]):
            why.add("公式结构待核")
        if re.search(r"&[A-Za-z]+(?![A-Za-z;])|\ufffd", t):
            why.add("异常字形")
        if u["role"] == "body" and not word_boundaries_match(t, local):
            why.add("英文词界未互证")
        if re.search(r",(?=[a-z])", t) and u["role"] == "body":
            why.add("英文标点粘连")
        if u["role"] != "table" and not _en_verify_on_page(
            t, en_canonical_verify_text(local)
        ):
            why.add("原图坐标区文本未互证")
        if page(u) == 1 and any(s["evidence"]["bbox"][2] <= 0.28 for s in u["sources"]):
            why.add("首页侧栏")
        page_verified = True
        if not fatal:
            if u["role"] == "table":
                if not allow_en_struct:
                    page_verified = False
            else:
                if not t or not _en_verify_on_page(t, raw_en[pg]):
                    why.add("原页文本未互证")
                    page_verified = False
        if uid in decimal_spacing_uids and not page_verified:
            why.add("decimal_spacing")

        if u["role"] == "table":
            if allow_en_struct and not fatal:
                tbl_err = verify_en_table_unit(u, raw_en[pg], local)
                if tbl_err:
                    why.add(tbl_err)
            else:
                why.add("表格待逐格核验")
        elif i in idx_to_group:
            pass
        else:
            reason = grade_english_unit(u)
            if reason:
                why.add(reason)
            if i:
                prev = flow[i - 1]
                if (
                    prev["role"] == "body"
                    and prev["section"] == u["section"]
                    and not prev["text"].rstrip().endswith((".", "!", "?"))
                    and not _is_en_abstract(t)
                ):
                    why.add("断句关联")

    admitted_groups: list[tuple[str, ...]] = []
    if allow_en_struct:
        for grp in list_groups:
            uids = tuple(flow[idx]["id"] for idx in grp)
            if fatal or any(reasons[uid] for uid in uids):
                for uid in uids:
                    if not reasons[uid]:
                        reasons[uid].add("列表组内含隔离项")
            else:
                admitted_groups.append(uids)

    # Reject blocks and list groups to a joint fixed point.
    rejected: set[str] = set()
    while True:
        changed = False
        for u in flow:
            keys = {s["block"] for s in u["sources"]}
            if keys & rejected and not reasons[u["id"]]:
                reasons[u["id"]].add("同块隔离")
                changed = True
            if reasons[u["id"]] and keys - rejected:
                rejected.update(keys)
                changed = True
        for grp in admitted_groups:
            if any(reasons[uid] for uid in grp):
                for uid in grp:
                    if not reasons[uid]:
                        reasons[uid].add("列表组内含隔离项")
                        changed = True
        if not changed:
            break
    admitted_groups = [
        grp for grp in admitted_groups if not any(reasons[uid] for uid in grp)
    ]

    return (
        sorted(fatal),
        info,
        {u["id"]: sorted(reasons[u["id"]] | fatal) for u in flow},
        admitted_groups,
    )


def _assess_pure_scan(
    filename: str,
    artifact: dict,
    report: dict,
    pdf_pages: list[str],
    ocr_doc: dict[str, Any] | None,
) -> tuple[
    list[str], tuple[str, str, str], dict[str, list[str]], list[tuple[str, ...]]
]:
    """Pure-scan assessment backed by independent dual-engine OCR + bbox corroboration."""
    g = report["gate"]
    rag = g["purposes"]["rag"]
    us = artifact["units"]
    flow = [u for u in us if u["role"] in READABLE]
    kind = p1.genre(filename, us, allow_accident_report=True)

    if ocr_doc and (
        ocr_doc.get("engines") != ["rapidocr_onnxruntime", "winrt_zh_Hans_CN"]
        or len(ocr_doc.get("pages", [])) != len(pdf_pages)
        or any(
            pg.get("page") != idx
            or not all(
                pg.get(key, {}).get("lines") is not None
                for key in ("rapidocr", "winrt")
            )
            for idx, pg in enumerate(ocr_doc["pages"], 1)
        )
    ):
        ocr_doc = None
    # First run all MinerU-side identity, cover, safeguard, and reading-order checks.
    errors, info = identity(filename, us)
    if kind != "标准":
        errors.add("纯扫描件非标准体裁待核")
    if rag["decision"] != "review":
        errors.add("原阻断" if rag["decision"] == "block" else "原通过另走严格路径")
    if not report["source_verified"]:
        errors.add("来源未证实")
    if p1.order_risk(us, patent=False, horizontal_bands=True):
        errors.add("阅读顺序或坐标待核")

    for group in g["groups"]:
        if group["risk"] != "low" and group["family"] in {
            "open_condition",
            "special_character",
        }:
            errors.add("未闭合条件或异常字符")

    # Verify cover with independent dual-engine OCR (RapidOCR + WinRT).
    cover_units = [u for u in us if page(u) == 1]
    cover_ok, cover_note = p2_ocr.verify_scan_cover(
        info, cover_units, ocr_doc, artifact["document_sha256"]
    )
    if not cover_ok:
        errors.add(cover_note)

    # Check unresolved_boundary against BOTH OCR engines when present.
    ocr_pages = (ocr_doc or {}).get("pages") or []
    for u in us:
        if "unresolved_boundary" in u["review_reasons"] and u["role"] in {
            "body",
            "clause",
            "term",
        }:
            pg_idx = page(u) - 1
            if not (0 <= pg_idx < len(ocr_pages)):
                errors.add("未决断点正文失配")
            else:
                r_txt = p2_ocr.ocr_canonical_text(ocr_pages[pg_idx]["rapidocr"]["text"])
                w_txt = p2_ocr.ocr_canonical_text(ocr_pages[pg_idx]["winrt"]["text"])
                ct = p2_ocr.ocr_canonical_text(u["text"])
                if not ct or ct not in r_txt or ct not in w_txt:
                    errors.add("未决断点正文失配")

    reasons: dict[str, set[str]] = defaultdict(set)
    blocks: dict[str, set[str]] = defaultdict(set)
    neighbor_blocks: set[str] = set()
    structural: set[str] = set()
    all_ids = {u["id"] for u in us}
    known = {s["block"] for u in us for s in u["sources"]}

    for group in g["groups"]:
        f = group["family"]
        if group["risk"] == "low":
            if f in p1.BENIGN_M7_LOW:
                continue
            for loc in group["locations"]:
                blocks[f"/pages/{loc['page_idx']}/blocks/{loc['block_idx']}"].add(
                    "低风险锚点"
                )
            continue
        if group["risk"] not in {"low", "medium"}:
            errors.add("高风险")
        if (
            f not in p0.LOCAL
            or not group["locations"]
            or set(group["unit_ids"]) - all_ids
        ):
            errors.add("无法界定:" + f)
        if f in p1.POLICY_HINT_M7_MEDIUM:
            continue
        for uid in group["unit_ids"]:
            reasons[uid].add(f)
        for loc in group["locations"]:
            p_idx, b_idx = loc["page_idx"], loc["block_idx"]
            key = f"/pages/{p_idx}/blocks/{b_idx}"
            if key not in known:
                errors.add("无法定位风险块")
            blocks[key].add(f)
            structural.add(key)
            for near in (b_idx - 1, b_idx + 1):
                neighbor_blocks.add(f"/pages/{p_idx}/blocks/{near}")

    for u in us:
        rr = set(u["review_reasons"])
        undigested_rr = rr - p1.POLICY_HINT_M6
        if (
            undigested_rr
            or (u["status"] == "review" and (not rr or bool(undigested_rr)))
            or reasons[u["id"]]
        ):
            structural.update(s["block"] for s in u["sources"])

    while True:
        size = len(structural)
        for u in us:
            if structural.intersection(u["section_path"]):
                structural.update(s["block"] for s in u["sources"])
        if len(structural) == size:
            break

    for i, u in enumerate(flow):
        uid = u["id"]
        why = reasons[uid]
        t = u["text"].strip()
        for s in u["sources"]:
            why.update(blocks[s["block"]])
            if s["block"] in neighbor_blocks:
                why.add("邻块待核")

        if len({s["physical_page"] for s in u["sources"]}) != 1 or page(u) == 1:
            why.add("跨页或封面")

        rr = set(u["review_reasons"])
        if rr - p1.POLICY_HINT_M6 or (
            u["status"] != "ready" and (not rr or bool(rr - p1.POLICY_HINT_M6))
        ):
            why.add("M6未就绪")

        if not u["section_path"]:
            why.add("章节缺失或源自封面")
        if structural.intersection(u["section_path"]) or set(u["section_path"]) - known:
            why.add("章节依赖隔离")

        # Pure scans never admit tables without manual/grid verification; only prose/clauses/terms.
        if u["role"] == "table":
            why.add("纯扫描件表格保守隔离")
        else:
            g_err = p1.grade_unit(u, kind, allow_formatted=True, allow_p1_prose=True)
            if g_err:
                why.add(g_err)
            if i:
                prev = flow[i - 1]
                if (
                    prev["role"] in {"body", "clause"}
                    and prev["section"] == u["section"]
                    and not prev["text"].rstrip().endswith(("。", "."))
                    and not p1.independent(t, False)
                ):
                    why.add("断句关联")

        if not errors and ocr_doc:
            ok, ocr_err, _ = p2_ocr.verify_scan_unit_bbox(u, ocr_doc, info)
            if not ok:
                why.add(ocr_err)

    rejected: set[str] = set()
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
        sorted(errors),
        info,
        {u["id"]: sorted(reasons[u["id"]] | errors) for u in flow},
        [],
    )


def genre_p2(filename: str, units: list[dict], pdf_pages: list[str]) -> str:
    if is_pure_scan(pdf_pages):
        base = p1.genre(filename, units, allow_accident_report=True)
        return f"纯扫描件({base})"
    if is_english_paper(filename, units, pdf_pages):
        return "英文论文"
    return p1.genre(filename, units, allow_accident_report=True)


def assess_with_groups(
    filename: str,
    artifact: dict,
    report: dict,
    pdf_pages: list[str],
    *,
    stage: str = "P2-SCAN",
    evidence: dict | None = None,
    ocr_doc: dict[str, Any] | None = None,
):
    """Evaluate P2 offline RAG eligibility. Preserves 100% parity with P1 on non-P2 docs."""
    if stage not in STAGES:
        raise ValueError(f"invalid stage: {stage}")
    stage_idx = STAGES.index(stage)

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

    if stage_idx == 0:
        return p1.assess_with_groups(
            filename, artifact, report, pdf_pages, stage="P1-B3"
        )

    if is_english_paper(filename, us, pdf_pages):
        return _assess_english(
            filename,
            artifact,
            report,
            pdf_pages,
            allow_en_struct=(stage_idx >= 2),
            evidence=evidence or {},
        )

    if stage_idx >= 3 and is_pure_scan(pdf_pages):
        return _assess_pure_scan(filename, artifact, report, pdf_pages, ocr_doc)

    # All Chinese text-layer documents stay 100% identical to P1-B3.
    return p1.assess_with_groups(filename, artifact, report, pdf_pages, stage="P1-B3")


def assess(
    filename: str,
    artifact: dict,
    report: dict,
    pdf_pages: list[str],
    *,
    stage: str = "P2-SCAN",
    evidence: dict | None = None,
    ocr_doc: dict[str, Any] | None = None,
):
    fatal, info, reasons, _ = assess_with_groups(
        filename,
        artifact,
        report,
        pdf_pages,
        stage=stage,
        evidence=evidence,
        ocr_doc=ocr_doc,
    )
    return fatal, info, reasons
