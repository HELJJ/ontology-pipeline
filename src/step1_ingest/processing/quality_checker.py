"""Read-only Document 1.0 quality checks and offline evidence verification."""

import argparse
import hashlib
import itertools
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from pydantic import ValidationError

from src.common.schemas import Document
from src.step1_ingest.parsers.pdf.normalizer import normalize

MARGINS = {"page_number", "header", "footer", "page_footnote"}
MARKER = re.compile(r"(上接|下转)\s*第\s*(\d+)\s*页")
BLANK_NOTICE = re.compile(
    r"^(?:此页空白|本页空白|空白页|以下空白|故意留白|此页故意留白"
    r"|intentionally\s+left\s+blank"
    r"|this\s+page\s+(?:is\s+)?intentionally\s+(?:left\s+)?blank"
    r"|blank\s+page)[。.\s\-—]*$",
    re.IGNORECASE,
)


def _report(doc, issues, verified=False):
    counts = Counter(i["severity"] for i in issues)
    return {
        "document_sha256": doc.document_sha256 if doc else None,
        "result_sha256": doc.result_sha256 if doc else None,
        "pages": len(doc.pages) if doc else 0,
        "blocks": sum(len(p.blocks) for p in doc.pages) if doc else 0,
        "source_verified": verified,
        "status": "FAILED" if counts["FAILED"] else "WARNING" if issues else "PASS",
        "counts": dict(counts),
        "issues": issues,
    }


def _source(doc, root, fail):
    try:
        original = normalize(root)
    except (
        OSError,
        ValueError,
        BadZipFile,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        RuntimeError,
    ) as exc:
        fail("source_unreadable", str(exc))
        return False
    valid = True
    if (original.document_sha256, original.result_sha256, original.page_count) != (
        doc.document_sha256,
        doc.result_sha256,
        doc.page_count,
    ):
        fail("source_identity", "原件、结果摘要或页数不符")
        return False
    for field in ("producer_version", "parse_mode", "preflight_level"):
        if getattr(doc, field) != getattr(original, field):
            fail("source_metadata", f"{field} 与原始记录不符")
            valid = False
    if doc.continuations != original.continuations:
        fail("source_links", "接续证据与原始声明不一致")
        valid = False
    for page, raw in zip(doc.pages, original.pages):
        if [f for f in page.quality_flags if f.startswith("image_rotation:")] != [
            f for f in raw.quality_flags if f.startswith("image_rotation:")
        ]:
            fail("source_rotation", f"P{page.physical_page} 旋转标记与原始证据不符")
            valid = False
        if page.printed_candidates != raw.printed_candidates:
            fail(
                "source_printed",
                f"P{page.physical_page} 印刷页码候选与原始证据不符",
                *(c.evidence for c in raw.printed_candidates),
            )
            valid = False
        if (page.width_pt, page.height_pt, len(page.blocks)) != (
            raw.width_pt,
            raw.height_pt,
            len(raw.blocks),
        ):
            fail("page_layout", f"P{page.physical_page} 尺寸或块数与原始证据不符")
            valid = False
        for b, ref in zip(page.blocks, raw.blocks):
            fields = [
                key
                for key in (
                    "type",
                    "continues_prev",
                    "evidence",
                    "fragments",
                    "formulas",
                    "image_source",
                    "captions",
                    "footnotes",
                )
                if getattr(b, key) != getattr(ref, key)
            ]
            if fields:
                fail("source_mismatch", ", ".join(fields), b.evidence)
                valid = False
    return valid


def _fragments(items, parent, fail):
    for n, f in enumerate(items):
        expected = parent.model_copy(
            update={
                "subpath": f"{parent.subpath}/content/{n}",
                "bbox": f.evidence.bbox,
                "index": f.evidence.index,
            }
        )
        if f.evidence != expected:
            fail("fragment_evidence", "片段路径或摘要不符", expected)
        yield f
        yield from _fragments(f.children, expected, fail)


def _block(b, root, warn, fail):
    e = b.evidence
    fragments = list(_fragments(b.fragments, e, fail))
    by_path = {f.evidence.subpath: f for f in fragments}
    display = (
        b.type == "equation"
        and not fragments
        and len(b.formulas) == 1
        and b.formulas[0].kind == "display"
        and b.formulas[0].evidence == e
        and b.formulas[0].content == b.content
        and b.content.strip()
        and b.image_source
    )
    if not fragments and not display:
        fail("empty_fragments", "缺少原始片段", e)
    for formula in b.formulas:
        if display:
            continue
        f = by_path.get(formula.evidence.subpath)
        if not f or formula.evidence != f.evidence or f.content is None:
            fail("formula_evidence", "公式无法定位", e)
        elif formula.kind == "table":
            if (
                not formula.span
                or not (0 <= formula.span[0] < formula.span[1] <= len(f.content))
                or f.content[slice(*formula.span)] != formula.content
            ):
                fail("formula_span", "表内公式区间不符", f.evidence)
        elif formula.content != f.content:
            fail("formula_content", "公式与片段不符", f.evidence)

    texts = [
        b.content,
        *(f.content or "" for f in fragments),
        *(a.content for a in b.captions + b.footnotes),
    ]
    odd = sorted(
        {
            f"U+{ord(c):04X}"
            for text in texts
            for c in text
            if c == "\ufffd"
            or (
                c not in "\r\n\t"
                and unicodedata.category(c) in {"Co", "Cc", "Cf", "Cs"}
            )
        }
    )
    if odd:
        warn("special_character", ", ".join(odd), e)
    if re.search(r"\d\.\s+\d", b.content) and b.type == "text":
        warn("decimal_spacing", "数字间点号后有空格，复核数值、型号或编号", e)

    paths = {f.image_path for f in fragments if f.image_path is not None}
    if b.type in {"image", "table", "chart"}:
        if not b.image_source:
            warn("missing_crop", "缺少裁片引用", e)
        if paths != ({b.image_source} if b.image_source is not None else set()):
            fail("crop_mismatch", "块与片段路径不一致", e)
    if b.image_source is not None:
        paths.add(b.image_source)
    for name in sorted(paths):
        if not re.fullmatch(r"images/[A-Za-z0-9_-]+\.[A-Za-z0-9]+", name):
            fail("unsafe_path", name, e)
        elif root:
            path = root / "raw" / name
            try:
                if (
                    not path.resolve().is_relative_to(
                        (root / "raw" / "images").absolute()
                    )
                    or not path.is_file()
                    or not path.stat().st_size
                ):
                    fail("missing_or_external_crop", name, e)
            except (OSError, RuntimeError):
                fail("unreadable_crop", name, e)

    if b.type == "table":
        bodies = [f for f in fragments if f.type == "table_body"]
        if len(bodies) != 1 or not b.content.strip():
            fail("table_body", "表体数量或渲染内容异常", e)
            return
        html = bodies[0].content or ""
        rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", html, re.IGNORECASE | re.DOTALL)
        if (
            not rows
            or not re.search(r"<t[dh]\b", rows[0], re.IGNORECASE)
            or html.count("<eq>") != html.count("</eq>")
        ):
            fail("table_markup", "缺少表行、首行单元格或公式标签不配对", e)
        elif re.search(r"[(（]\s*</t[dh]>\s*<t[dh]\b", rows[0], re.IGNORECASE):
            warn(
                "split_header",
                "首行左括号位于单元格末端，核查跨列及单位",
                bodies[0].evidence,
            )
        if b.continues_prev or any("续" in c.content for c in b.captions):
            warn("continued_table", "复核表号、重复表头和跨页行号", e)


def _is_strict_blank(page):
    return (
        bool(
            re.fullmatch(
                rb"\s*(?:q(?:\s+-?\d+(?:\.\d+)?){6}\s+cm\s+Q\s*)?",
                page.read_contents(),
            )
        )
        and not page.annot_xrefs()
        and not page.get_images()
        and not page.get_text()
        and not page.get_drawings()
    )


def _in_body_rect(rect, width, height):
    x0, y0, x1, y1 = rect
    return (
        x1 > width * 0.06
        and x0 < width * 0.94
        and y1 > height * 0.12
        and y0 < height * 0.88
    )


def _classify_empty_page(page, page_idx, page_count):
    """Classify a zero-block page from verified PDF bytes without hiding missed body content."""
    if _is_strict_blank(page):
        return ("verified_blank_page", "空白页无绘制指令或批注")

    width, height = float(page.rect.width), float(page.rect.height)
    if width <= 0 or height <= 0:
        return None

    # Visible non-link annotations inside the body area disqualify blank classification.
    for annot in page.annots() or ():
        kind = annot.type[1] if annot.type else ""
        if kind != "Link" and _in_body_rect(annot.rect, width, height):
            return None

    # Digital text inside the body area must be absent or an explicit blank-page notice.
    body_words = [
        w[4].strip()
        for w in page.get_text("words")
        if w[4].strip() and _in_body_rect(w[:4], width, height)
    ]
    body_text = " ".join(body_words)
    is_notice = bool(body_text) and bool(BLANK_NOTICE.fullmatch(body_text))
    if body_text and not is_notice:
        return None

    # Multiple non-background vector strokes/rects in the body indicate tables or diagrams.
    body_drawings = 0
    white_rectangles = 0
    for drawing in page.get_drawings():
        r = drawing.get("rect")
        if not r:
            continue
        rw, rh = r.width, r.height
        if rw >= width * 0.85 and rh >= height * 0.85:
            continue
        if _in_body_rect((r.x0, r.y0, r.x1, r.y1), width, height):
            if (
                drawing.get("type") == "f"
                and drawing.get("fill") == (1.0, 1.0, 1.0)
                and drawing.get("fill_opacity") == 1.0
                and drawing.get("color") is None
                and len(drawing["items"]) == 1
                and drawing["items"][0][0] == "re"
            ):
                white_rectangles += 1
            else:
                body_drawings += 1
    if body_drawings + white_rectangles >= 6:
        # Permit only pure white background strips on otherwise empty pages.
        if (
            not body_drawings
            and not body_text
            and not page.get_images()
            and not page.annot_xrefs()
        ):
            import pymupdf

            raster = page.get_pixmap(dpi=144, colorspace=pymupdf.csGRAY, alpha=False)
            if min(raster.samples, default=0) >= 250:
                return ("verified_blank_page", "纯白填充矩形，全页渲染未见正文")

        return None

    if is_notice and not page.get_images() and body_drawings + white_rectangles <= 2:
        return ("verified_blank_page", "仅含空白页提示文字，无正文或表格")

    import pymupdf

    pix = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY, alpha=False)
    w, h = pix.width, pix.height
    if w < 8 or h < 8:
        return None

    top, bot = int(h * 0.12), max(int(h * 0.12) + 1, int(h * 0.88))
    left, right = int(w * 0.06), max(int(w * 0.06) + 1, int(w * 0.94))
    body_w = right - left
    body_h = bot - top
    body_pixels = body_w * body_h
    samples = pix.samples

    hist = [0] * 256
    for y in range(top, bot):
        row = samples[y * w + left : y * w + right]
        for v in row:
            hist[v] += 1

    # Estimate paper/background luminance from the 75th percentile (top 25% brightest pixels).
    acc = 0
    bg = 255
    threshold = body_pixels * 0.25
    for v in range(255, -1, -1):
        acc += hist[v]
        if acc >= threshold:
            bg = v
            break

    ink_cutoff = min(185, max(0, bg - 65))
    dark_pixels = 0
    active_rows = 0
    max_row_dark = 0
    edge_transitions = 0
    edge_rows = 0
    for y in range(top, bot):
        row = samples[y * w + left : y * w + right]
        row_dark = 0
        row_edges = 0
        prev = row[0]
        if prev < ink_cutoff:
            row_dark = 1
        for v in row[1:]:
            if v < ink_cutoff:
                row_dark += 1
            if abs(v - prev) >= 55:
                row_edges += 1
            prev = v
        dark_pixels += row_dark
        if row_dark >= 4:
            active_rows += 1
        max_row_dark = max(max_row_dark, row_dark)
        edge_transitions += row_edges
        if row_edges >= 8:
            edge_rows += 1

    dark_ratio = dark_pixels / body_pixels
    if (
        bg >= 170
        and dark_ratio <= 0.0005
        and active_rows <= 4
        and max_row_dark <= max(12, int(body_w * 0.04))
    ):
        return (
            "verified_blank_page",
            "扫描空白页或仅含页眉页脚/浅色水印，无正文或表格",
        )

    # Pure solid/smooth-gradient cover, back cover, or colored divider insert without text/tables.
    edge_ratio = edge_transitions / body_pixels
    if (
        (bg < 170 or (page_count >= 2 and page_idx in (0, page_count - 1)))
        and edge_ratio <= 0.001
        and edge_rows <= 4
    ):
        return (
            "verified_non_body_page",
            "纯封面/封底或无正文插页，无正文或表格",
        )

    return None


def _blank_pages(doc, root, candidates=None):
    """Verify zero-block pages against original PDF bytes and return verified classifications."""
    if candidates is None:
        candidates = [p.page_idx for p in doc.pages if not p.blocks]
    if not candidates or root is None:
        return {}
    path = root / "original.pdf"
    if not path.is_file() or path.is_symlink():
        return {}
    import pymupdf

    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != doc.document_sha256:
        raise ValueError("PDF digest mismatch")
    blank = {}
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if pdf.page_count != doc.page_count or pdf.is_repaired:
            raise ValueError("PDF page count or integrity mismatch")
        for i in candidates:
            classified = _classify_empty_page(pdf[i], i, pdf.page_count)
            if classified is not None:
                blank[i] = classified
    return blank


def _page(page, previous, warn, fail, blank):
    blocks = page.blocks
    if not blocks:
        if page.page_idx in blank:
            code, detail = blank[page.page_idx]
            warn(code, f"P{page.physical_page} 原件摘要一致，{detail}")
        else:
            fail("empty_page", f"P{page.physical_page} 无块")
        return []
    candidates = page.printed_candidates
    neighbors = [b.evidence for b in blocks if "possible_neighbor" in b.quality_flags]
    if neighbors:
        warn("possible_neighbor", "上游标记疑似邻文，需核实归属与边界", *neighbors)
    if [(c.text, c.evidence) for c in candidates] != [
        (b.content, b.evidence) for b in blocks if b.type == "page_number"
    ]:
        fail("printed_evidence", "页码与块不一致", blocks[0].evidence)
    if len(candidates) > 1:
        warn(
            "multiple_printed",
            "同页多个印刷页码候选",
            *(c.evidence for c in candidates),
        )
    if previous:
        for old in previous.printed_candidates:
            for c in candidates:
                if (
                    all(re.fullmatch(r"\d{1,9}", v.text.strip()) for v in (old, c))
                    and int(c.text) != int(old.text) + 1
                ):
                    warn(
                        "printed_jump",
                        f"{old.text} → {c.text}，可能跳页或误识",
                        old.evidence,
                        c.evidence,
                    )
    body = [b for b in blocks if b.type not in MARGINS]
    last = None
    for b in blocks:
        e = b.evidence
        if e.index is not None:
            if last and e.index <= last.index:
                warn("index_order", "顶层 index 非递增", last, e)
            last = e
        if (
            b.type == "page_number"
            and body
            and body[0].evidence.block_idx < e.block_idx < body[-1].evidence.block_idx
        ):
            warn("interleaved_page_number", "页码插入正文", e)
        match = MARKER.search(b.content)
        if match and match[1] == "上接":
            above = [
                a.evidence
                for a in body
                if a.evidence.block_idx > e.block_idx and a.evidence.bbox[3] < e.bbox[1]
            ]
            if above:
                warn(
                    "order_crosses_marker",
                    "上接标记后又返回标记上方，核查分栏与邻文",
                    e,
                    *above,
                )
    return body


def _boundary(a, b, warn):
    if b.continues_prev or a.type not in {"text", "ref_text"} or b.type != a.type:
        return
    end, start = a.content.strip(), b.content.strip()
    if not end or not start:
        return
    if re.search(r"\d\s*[~～–—-]$", end) and start[0].isdigit():
        code = "split_range"
    elif re.search(r"[A-Za-z]{2,}\.\s*\d+\.$", end) and re.match(r"\d+\.\s*\d", start):
        code = "split_model"
    elif a.evidence.page_idx == b.evidence.page_idx:
        return
    elif end.endswith((";", "；")) and start.startswith(("—", "-")):
        code = "continued_list"
    elif end[-1] not in "。！？；;.!?":
        code = (
            "split_constraint"
            if re.search("应|不得|必须|允许|禁止|不小于|不大于", end + start[:20])
            else "open_boundary"
        )
    else:
        return
    warn(code, f"{end[-24:]} │ {start[:24]}", a.evidence, b.evidence)


def check_quality(doc: Document, doc_dir: Path | None = None) -> dict:
    """Check without mutation. Supply the SHA directory for byte-level verification."""
    issues = []

    def add(severity, code, message, *refs):
        issues.append(
            {
                "severity": severity,
                "code": code,
                "message": message,
                "evidence": [r.model_dump(mode="json") for r in refs],
            }
        )

    def warn(*args):
        add("WARNING", *args)

    def fail(*args):
        add("FAILED", *args)

    try:
        Document.model_validate(doc.model_dump())
    except ValidationError as exc:
        fail("document_schema", str(exc))
        return _report(doc, issues)
    root = Path(doc_dir).resolve() if doc_dir else None
    verified = _source(doc, root, fail) if root else False
    if not root:
        warn("source_unchecked", "未指定原始目录，未核验原始文件和裁片")
    if doc.preflight_level != "PASS":
        (fail if doc.preflight_level == "FAILED" else warn)(
            "preflight", doc.preflight_level
        )
    if doc.parse_mode == "ooxml_docx":
        if root:
            docx_file = root / "original.docx"
            if (
                not docx_file.is_file()
                or docx_file.is_symlink()
                or hashlib.sha256(docx_file.read_bytes()).hexdigest()
                != doc.document_sha256
            ):
                fail("source_identity", "DOCX 原件缺失或摘要不符")
                verified = False
        warn(
            "docx_unpaginated",
            "DOCX 流式文档无物理页码，仅限离线 RAG 局部试切，不作正式本体准入",
        )
    refs = {(p.page_idx, b.evidence.block_idx): b for p in doc.pages for b in p.blocks}

    def lookup(e):
        block = refs.get((e.page_idx, e.block_idx))
        if not block or block.evidence != e:
            fail("dangling_reference", "无法定位引用", e)
            return None
        return block

    for section in doc.sections:
        lookup(section.evidence)
    linked = set()
    for link in doc.continuations:
        current = lookup(link.current)
        related = [*([link.previous] if link.previous else []), *link.markers]
        for ev in related:
            lookup(ev)
        key = (link.current.page_idx, link.current.block_idx)
        if key in linked or not current or not current.continues_prev:
            fail("continuation_evidence", "重复接续或缺少对应声明", link.current)
        linked.add(key)
        conflict = link.status == "conflict" or any(
            m.block_idx > link.current.block_idx for m in link.markers
        )
        warn(
            "continuation_conflict" if conflict else "continuation_unverified",
            "接续与后方标记冲突" if conflict else "接续待核",
            link.current,
            *related,
        )

    try:
        blank = _blank_pages(doc, root) if verified else {}
    except (ValueError, RuntimeError, OSError) as exc:
        fail("blank_page_source", str(exc))
        blank = {}
        verified = False
    previous = None
    tail = None
    for page in doc.pages:
        body = _page(page, previous, warn, fail, blank)
        if tail and body:
            _boundary(tail, body[0], warn)
        for left, right in itertools.pairwise(body):
            _boundary(left, right, warn)
        tail = body[-1] if body else None
        previous = page
        for b in page.blocks:
            _block(b, root, warn, fail)
            if b.continues_prev and (page.page_idx, b.evidence.block_idx) not in linked:
                fail("missing_link", "接续声明缺少证据链", b.evidence)
    return _report(doc, issues, verified)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--doc-dir", type=Path)
    parser.add_argument("--cleaner-mode", choices=("legacy", "v2"))
    parser.add_argument("--semantic-units", type=Path)
    parser.add_argument(
        "--purpose",
        choices=("terms", "rag", "cq"),
        help="Exit 0 for pass, 1 for block, 2 for review",
    )
    args = parser.parse_args()
    root = args.doc_dir
    if not root and args.document.parent.name == "normalized":
        root = args.document.parent.parent
    try:
        doc = Document.model_validate_json(args.document.read_bytes())
    except (ValidationError, OSError) as exc:
        report = _report(
            None,
            [
                {
                    "severity": "FAILED",
                    "code": "document_input",
                    "message": str(exc),
                    "evidence": [],
                }
            ],
        )
    else:
        if (
            args.purpose
            or args.semantic_units
            or args.cleaner_mode
            or args.document.name == "structured.json"
        ):
            from src.step1_ingest.processing.quality_gate import check_gate

            path = args.semantic_units or args.document.with_name("semantic_units.json")
            try:
                artifact = json.loads(path.read_bytes())
            except (ValueError, OSError):
                artifact = None
            report = check_gate(doc, root, artifact, args.cleaner_mode)
        else:
            report = check_quality(doc, root)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    path = args.output_dir / "quality_report.json"
    with NamedTemporaryFile(
        "w", encoding="utf-8", dir=args.output_dir, delete=False
    ) as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    Path(f.name).replace(path)
    print(report["status"], report["counts"], path)
    if "gate" in report:
        gate = report["gate"]
        print(
            gate["raw_count"],
            gate["group_count"],
            {p: v["decision"] for p, v in gate["purposes"].items()},
        )
        if args.purpose:
            return {"pass": 0, "block": 1, "review": 2}[
                gate["purposes"][args.purpose]["decision"]
            ]
        if any(g["risk"] == "high" for g in gate["groups"]):
            return 1
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
