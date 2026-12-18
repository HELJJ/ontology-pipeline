"""Read-only corpus inventory and profiling for E:\\ontology\\知识库文档."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf
from docx import Document
from openpyxl import load_workbook

DEEPDOC_LIMIT_BYTES = 32 * 1024 * 1024
CLAUSE_RE = re.compile(r"^\s*\d+(?:\.\d+){1,3}\s+\S", re.MULTILINE)
PUA_RE = re.compile(r"[\ue000-\uf8ff]")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _detect_multicolumn_page(page: pymupdf.Page) -> bool:
    width = page.rect.width
    height = page.rect.height
    if width <= 0 or height <= 0:
        return False
    blocks = page.get_text("blocks")
    left_blocks = []
    right_blocks = []
    for b in blocks:
        if len(b) < 7 or b[6] != 0:
            continue
        x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], b[4].strip()
        if len(text) < 25:
            continue
        # Ignore header/footer bands
        if y1 < height * 0.08 or y0 > height * 0.92:
            continue
        bw = x1 - x0
        if bw > width * 0.56:
            continue
        if x1 <= width * 0.53 and x0 < width * 0.45:
            left_blocks.append((y0, y1, len(text)))
        elif x0 >= width * 0.47 and x1 > width * 0.55:
            right_blocks.append((y0, y1, len(text)))
    if not left_blocks or not right_blocks:
        return False
    left_chars = sum(c for _, _, c in left_blocks)
    right_chars = sum(c for _, _, c in right_blocks)
    if left_chars < 120 or right_chars < 120:
        return False
    # Check vertical overlap between left and right column spans
    overlaps = 0
    for ly0, ly1, _ in left_blocks:
        for ry0, ry1, _ in right_blocks:
            if min(ly1, ry1) - max(ly0, ry0) > 10:
                overlaps += 1
                break
    return overlaps >= 1


def inspect_pdf(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "open_ok": False,
        "error": None,
        "needs_pass": False,
        "is_encrypted": False,
        "can_copy": True,
        "permissions": None,
        "mupdf_warnings": "",
        "page_count": 0,
        "toc_entries": 0,
        "total_text_chars": 0,
        "median_chars_per_page": 0.0,
        "zero_text_pages": 0,
        "low_text_pages": 0,
        "text_layer_type": "unknown",
        "multicolumn_pages": 0,
        "likely_multicolumn": False,
        "image_count": 0,
        "pages_with_images": 0,
        "clause_line_hits": 0,
        "pua_char_count": 0,
        "first_page_snippet": "",
        "exceeds_32mib": path.stat().st_size > DEEPDOC_LIMIT_BYTES,
    }
    pymupdf.TOOLS.mupdf_warnings(reset=True)
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:  # noqa: BLE001 - persist per-file errors
        info["error"] = f"{type(exc).__name__}: {exc}"
        return info

    try:
        info["open_ok"] = True
        info["needs_pass"] = bool(doc.needs_pass)
        info["is_encrypted"] = bool(doc.is_encrypted)
        info["permissions"] = int(doc.permissions)
        info["can_copy"] = bool(doc.permissions & pymupdf.PDF_PERM_COPY)
        info["mupdf_warnings"] = pymupdf.TOOLS.mupdf_warnings().strip()

        if doc.needs_pass:
            info["text_layer_type"] = "password_protected"
            return info

        page_count = len(doc)
        info["page_count"] = page_count
        try:
            info["toc_entries"] = len(doc.get_toc())
        except (RuntimeError, ValueError):
            info["toc_entries"] = 0

        char_counts: list[int] = []
        zero_pages = 0
        low_pages = 0
        mc_pages = 0
        total_images = 0
        pages_with_images = 0
        clause_hits = 0
        pua_count = 0
        snippet = ""

        # Sample pages for multicolumn if huge PDF, else inspect every page
        sample_step = 1 if page_count <= 40 else max(1, page_count // 30)
        mc_checked = 0

        for idx in range(page_count):
            page = doc[idx]
            text = page.get_text("text") or ""
            non_ws = len("".join(text.split()))
            char_counts.append(non_ws)
            if non_ws == 0:
                zero_pages += 1
            if non_ws < 30:
                low_pages += 1
            if idx == 0:
                snippet = " ".join(text.split())[:220]
            clause_hits += len(CLAUSE_RE.findall(text))
            pua_count += len(PUA_RE.findall(text))

            imgs = page.get_images(full=False)
            if imgs:
                total_images += len(imgs)
                pages_with_images += 1

            if idx % sample_step == 0:
                mc_checked += 1
                if _detect_multicolumn_page(page):
                    mc_pages += 1

        info["total_text_chars"] = sum(char_counts)
        info["median_chars_per_page"] = (
            float(statistics.median(char_counts)) if char_counts else 0.0
        )
        info["zero_text_pages"] = zero_pages
        info["low_text_pages"] = low_pages
        info["multicolumn_pages"] = mc_pages
        info["multicolumn_checked_pages"] = mc_checked
        info["likely_multicolumn"] = mc_pages >= 2 or (
            page_count <= 6 and mc_pages >= 1 and mc_pages / max(1, mc_checked) >= 0.3
        )
        info["image_count"] = total_images
        info["pages_with_images"] = pages_with_images
        info["clause_line_hits"] = clause_hits
        info["pua_char_count"] = pua_count
        info["first_page_snippet"] = snippet

        if page_count == 0:
            info["text_layer_type"] = "empty"
        elif low_pages == page_count:
            info["text_layer_type"] = "scanned_or_no_text"
        elif low_pages == 0:
            info["text_layer_type"] = "digital_text"
        elif low_pages / page_count >= 0.5:
            info["text_layer_type"] = "mostly_scanned"
        else:
            info["text_layer_type"] = "mixed_text_and_scan"

        extra_warn = pymupdf.TOOLS.mupdf_warnings().strip()
        if extra_warn and extra_warn not in info["mupdf_warnings"]:
            info["mupdf_warnings"] = f"{info['mupdf_warnings']}\n{extra_warn}".strip()
    finally:
        doc.close()

    return info


def inspect_docx(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "open_ok": False,
        "error": None,
        "paragraph_count": 0,
        "non_empty_paragraphs": 0,
        "heading_count": 0,
        "heading_levels": {},
        "table_count": 0,
        "total_table_rows": 0,
        "has_merged_cells": False,
        "char_count": 0,
        "protected": False,
        "snippet": "",
    }
    try:
        doc = Document(str(path))
        info["open_ok"] = True
        info["protected"] = bool(doc.settings.element.xpath("//w:documentProtection"))

        non_empty = 0
        heading_levels: Counter[str] = Counter()
        total_chars = 0
        snippet_parts: list[str] = []

        for p in doc.paragraphs:
            txt = p.text.strip()
            if txt:
                non_empty += 1
                total_chars += len(txt)
                if len(" ".join(snippet_parts)) < 220:
                    snippet_parts.append(txt)
            style_name = p.style.name if p.style else ""
            if style_name.lower().startswith("heading") or "标题" in style_name:
                if txt:
                    heading_levels[style_name] += 1
            else:
                pPr = p._p.pPr
                if pPr is not None:
                    outline = pPr.find(
                        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}outlineLvl"
                    )
                    if outline is not None and txt:
                        lvl = outline.get(
                            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val"
                        )
                        heading_levels[f"outlineLvl_{lvl}"] += 1

        total_rows = 0
        merged = False
        for tbl in doc.tables:
            total_rows += len(tbl.rows)
            for row in tbl.rows:
                seen_tcs = set()
                for cell in row.cells:
                    tc_id = id(cell._tc)
                    if tc_id in seen_tcs:
                        merged = True
                    seen_tcs.add(tc_id)
                    total_chars += len(cell.text.strip())
                # Also check vMerge / gridSpan in XML
                if row._tr.xpath(".//w:vMerge | .//w:gridSpan"):
                    merged = True

        info["paragraph_count"] = len(doc.paragraphs)
        info["non_empty_paragraphs"] = non_empty
        info["heading_count"] = sum(heading_levels.values())
        info["heading_levels"] = dict(heading_levels)
        info["table_count"] = len(doc.tables)
        info["total_table_rows"] = total_rows
        info["has_merged_cells"] = merged
        info["char_count"] = total_chars
        info["snippet"] = " | ".join(snippet_parts)[:220]
    except Exception as exc:  # noqa: BLE001 - persist per-file errors
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def inspect_xlsx(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "open_ok": False,
        "error": None,
        "sheet_count": 0,
        "sheet_names": [],
        "total_rows": 0,
        "non_empty_cells": 0,
        "merged_ranges": 0,
    }
    try:
        wb = load_workbook(str(path), read_only=False, data_only=True)
        info["open_ok"] = True
        info["sheet_names"] = list(wb.sheetnames)
        info["sheet_count"] = len(wb.sheetnames)
        rows = 0
        non_empty = 0
        merged = 0
        for name in wb.sheetnames:
            ws = wb[name]
            rows += ws.max_row or 0
            merged += len(ws.merged_cells.ranges)
            for row in ws.iter_rows(values_only=True):
                non_empty += sum(
                    1 for v in row if v is not None and str(v).strip() != ""
                )
        info["total_rows"] = rows
        info["non_empty_cells"] = non_empty
        info["merged_ranges"] = merged
        wb.close()
    except Exception as exc:  # noqa: BLE001 - persist per-file errors
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def inspect_other(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            head = f.read(16)
        magic = head.hex()
    except Exception as exc:  # noqa: BLE001 - persist per-file errors
        return {"open_ok": False, "error": str(exc)}
    return {
        "open_ok": True,
        "magic_hex": magic,
        "is_ole2": head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
        "is_zip": head.startswith(b"PK\x03\x04"),
    }


def classify_doc_genre(name: str, ext: str, details: dict[str, Any]) -> str:
    upper = name.upper()
    if ext != ".pdf":
        return f"office_{ext.lstrip('.')}"
    if (
        re.search(
            r"(^|[\s_\-+])(GB|GBT|GB_T|GB\+T|TB|DL|SL|JTG|JT|JTJ|MT|AQ|NB|HG|SY|YD|DB|CJJ|JGJ|Q_CR|QCR|DZ|CECS|T_)",
            upper,
        )
        or "规范" in name
        or "标准" in name
        or "规程" in name
        or "铁路隧道防排水材料" in name
    ):
        return "standard_spec"
    if details.get("likely_multicolumn") or re.search(r"_[一-龥]{2,4}\.pdf$", name):
        return "academic_paper"
    if any(
        k in name
        for k in (
            "方案",
            "施工",
            "工艺",
            "指南",
            "手册",
            "报告",
            "设计",
            "技术",
            "教材",
            "讲义",
        )
    ):
        return "tech_manual_or_plan"
    return "other_pdf"


def scan_corpus(root: Path) -> dict[str, Any]:
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Corpus directory not found: {root}")

    files = sorted(p for p in root.rglob("*") if p.is_file())
    records: list[dict[str, Any]] = []
    ext_counter: Counter[str] = Counter()
    subdir_counter: Counter[str] = Counter()
    genre_counter: Counter[str] = Counter()
    text_layer_counter: Counter[str] = Counter()

    total_size = 0
    total_pdf_pages = 0
    pdf_encrypted = 0
    pdf_restricted_copy = 0
    pdf_gt_32m = 0
    pdf_multicolumn = 0

    for path in files:
        rel = path.relative_to(root)
        subdir = str(rel.parent) if str(rel.parent) != "." else "(root)"
        ext = path.suffix.lower() or "(none)"
        size = path.stat().st_size
        digest = sha256_file(path)

        ext_counter[ext] += 1
        subdir_counter[subdir] += 1
        total_size += size

        if ext == ".pdf":
            details = inspect_pdf(path)
            total_pdf_pages += details.get("page_count", 0)
            if details.get("needs_pass") or details.get("is_encrypted"):
                pdf_encrypted += 1
            if not details.get("can_copy", True):
                pdf_restricted_copy += 1
            if details.get("exceeds_32mib"):
                pdf_gt_32m += 1
            if details.get("likely_multicolumn"):
                pdf_multicolumn += 1
            text_layer_counter[details.get("text_layer_type", "unknown")] += 1
        elif ext == ".docx":
            details = inspect_docx(path)
        elif ext == ".xlsx":
            details = inspect_xlsx(path)
        else:
            details = inspect_other(path)

        genre = classify_doc_genre(path.name, ext, details)
        genre_counter[genre] += 1

        records.append(
            {
                "name": path.name,
                "rel_path": str(rel),
                "subdir": subdir,
                "ext": ext,
                "size_bytes": size,
                "size_mb": round(size / (1024 * 1024), 3),
                "sha256": digest,
                "genre": genre,
                "details": details,
            }
        )

    sizes = [r["size_bytes"] for r in records]
    summary = {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "corpus_root": str(root),
        "total_files": len(records),
        "total_size_bytes": total_size,
        "total_size_mb": round(total_size / (1024 * 1024), 2),
        "size_buckets": {
            "<1MB": sum(1 for s in sizes if s < 1024**2),
            "1-5MB": sum(1 for s in sizes if 1024**2 <= s < 5 * 1024**2),
            "5-15MB": sum(1 for s in sizes if 5 * 1024**2 <= s < 15 * 1024**2),
            "15-32MB": sum(1 for s in sizes if 15 * 1024**2 <= s <= 32 * 1024**2),
            ">32MB": sum(1 for s in sizes if s > 32 * 1024**2),
        },
        "by_extension": dict(ext_counter.most_common()),
        "by_subdir": dict(subdir_counter.most_common()),
        "by_genre": dict(genre_counter.most_common()),
        "pdf_stats": {
            "count": ext_counter.get(".pdf", 0),
            "total_pages": total_pdf_pages,
            "by_text_layer": dict(text_layer_counter.most_common()),
            "likely_multicolumn": pdf_multicolumn,
            "encrypted_or_password": pdf_encrypted,
            "copy_restricted": pdf_restricted_copy,
            "exceeds_32mib": pdf_gt_32m,
        },
    }
    return {"summary": summary, "files": records}


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only corpus inventory profiler")
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path(r"E:\ontology\知识库文档"),
        help="Read-only corpus directory",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/benchmark/inventory.json"),
        help="Output JSON path",
    )
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.corpus.resolve()):
        parser.error("Output must be outside corpus")
    result = scan_corpus(args.corpus)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
