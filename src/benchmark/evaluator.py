"""Automated ground-truth comparison and quality metric extractor for parser benchmark."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf
from docx import Document
from openpyxl import load_workbook

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
PUA_OR_REPLACEMENT_RE = re.compile(r"[\ue000-\uf8ff\ufffd]")
CLAUSE_NUM_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,6}\s*)?(\d+(?:\.\d+){1,3})(?=\s|[\u4e00-\u9fff])"
)
MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
DEEPDOC_TAG_RE = re.compile(r"@@\d+\t[\d.\t]+##")
HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>|<!--.*?-->")


def _normalize_for_overlap(text: str) -> str:
    cleaned = DEEPDOC_TAG_RE.sub("", text)
    cleaned = HTML_TAG_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[#*`|_~\[\]()>\-]", " ", cleaned)
    return "".join(cleaned.split())


def _char_bigram_recall(ref_norm: str, hyp_norm: str) -> float | None:
    if len(ref_norm) < 20:
        return None
    ref_bg = Counter(ref_norm[i : i + 2] for i in range(len(ref_norm) - 1))
    hyp_bg = Counter(hyp_norm[i : i + 2] for i in range(len(hyp_norm) - 1))
    total = sum(ref_bg.values())
    if total == 0:
        return None
    hit = sum(min(cnt, hyp_bg.get(bg, 0)) for bg, cnt in ref_bg.items())
    return round(hit / total, 4)


def _char_bigram_precision(ref_norm: str, hyp_norm: str) -> float | None:
    if len(hyp_norm) < 20 or len(ref_norm) < 20:
        return None
    ref_bg = Counter(ref_norm[i : i + 2] for i in range(len(ref_norm) - 1))
    hyp_bg = Counter(hyp_norm[i : i + 2] for i in range(len(hyp_norm) - 1))
    total = sum(hyp_bg.values())
    if total == 0:
        return None
    hit = sum(min(cnt, ref_bg.get(bg, 0)) for bg, cnt in hyp_bg.items())
    return round(hit / total, 4)


def extract_ground_truth(file_path: Path) -> dict[str, Any]:
    """Extract baseline reference stats and text from the original document."""
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        doc = pymupdf.open(str(file_path))
        try:
            pages_text = [pg.get_text("text") or "" for pg in doc]
            full_text = "\n\n".join(pages_text)
            norm = _normalize_for_overlap(full_text)
            clauses = sorted(set(CLAUSE_NUM_RE.findall(full_text)))
            return {
                "ext": ext,
                "page_count": len(doc),
                "text": full_text,
                "non_ws_chars": len(norm),
                "cjk_chars": len(CJK_RE.findall(full_text)),
                "pua_or_bad_chars": len(PUA_OR_REPLACEMENT_RE.findall(full_text)),
                "unique_clauses": clauses,
                "clause_count": len(clauses),
                "is_scanned": len(norm) < 100,
            }
        finally:
            doc.close()
    if ext == ".docx":
        doc = Document(str(file_path))
        parts: list[str] = []
        for p in doc.paragraphs:
            if p.text.strip():
                parts.append(p.text.strip())
        for t in doc.tables:
            for row in t.rows:
                parts.append(" ".join(c.text.strip() for c in row.cells))
        full_text = "\n".join(parts)
        norm = _normalize_for_overlap(full_text)
        clauses = sorted(set(CLAUSE_NUM_RE.findall(full_text)))
        return {
            "ext": ext,
            "page_count": None,
            "paragraph_count": sum(1 for p in doc.paragraphs if p.text.strip()),
            "table_count": len(doc.tables),
            "text": full_text,
            "non_ws_chars": len(norm),
            "cjk_chars": len(CJK_RE.findall(full_text)),
            "pua_or_bad_chars": len(PUA_OR_REPLACEMENT_RE.findall(full_text)),
            "unique_clauses": clauses,
            "clause_count": len(clauses),
            "is_scanned": False,
        }
    if ext == ".xlsx":
        wb = load_workbook(str(file_path), read_only=True, data_only=True)
        try:
            sheets = list(wb.sheetnames)
            rows = 0
            headers: list[str] = []
            values = []
            for s in sheets:
                ws = wb[s]
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    values.extend(str(v) for v in row if v is not None)
                    rows += 1
                    if idx == 0:
                        headers.extend(str(v) for v in row if v is not None)
            return {
                "ext": ext,
                "sheet_count": len(sheets),
                "sheet_names": sheets,
                "total_rows": rows,
                "headers": headers,
                "text": " ".join(values),
                "non_ws_chars": len("".join(values)),
                "cjk_chars": len(CJK_RE.findall(" ".join(values))),
                "pua_or_bad_chars": 0,
                "unique_clauses": [],
                "clause_count": 0,
                "is_scanned": False,
            }
        finally:
            wb.close()
    return {"ext": ext, "text": "", "non_ws_chars": 0, "is_scanned": False}


def load_engine_text(meta: dict[str, Any]) -> str:
    artifacts = meta.get("artifacts") or {}
    for key in ("markdown.md", "output.md", "output.txt"):
        p_str = artifacts.get(key)
        if p_str and Path(p_str).exists():
            return Path(p_str).read_text(encoding="utf-8", errors="replace")
    return ""


def evaluate_engine_output(gt: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """Compare a single engine's output against ground truth."""
    status = meta.get("status")
    base: dict[str, Any] = {
        "status": status,
        "elapsed_seconds": meta.get("elapsed_seconds"),
        "server_duration_seconds": meta.get("server_duration_seconds"),
        "reused_cache": meta.get("reused_cache", False),
        "error": meta.get("error"),
        "has_page_provenance": meta.get("has_page_provenance", False),
        "has_bbox_provenance": meta.get("has_bbox_provenance", False),
        "table_count": meta.get("table_count", 0),
        "heading_count": meta.get("heading_count", 0),
    }
    if status != "success":
        return base

    hyp_text = load_engine_text(meta)
    hyp_norm = _normalize_for_overlap(hyp_text)
    ref_norm = _normalize_for_overlap(gt.get("text", ""))

    hyp_clauses = set(CLAUSE_NUM_RE.findall(hyp_text))
    ref_clauses = set(gt.get("unique_clauses") or [])
    clause_recall = (
        round(len(ref_clauses & hyp_clauses) / len(ref_clauses), 4)
        if ref_clauses
        else None
    )

    char_ratio = (
        round(len(hyp_norm) / len(ref_norm), 4) if len(ref_norm) >= 50 else None
    )

    md_headings = MD_HEADING_RE.findall(hyp_text)
    heading_levels = Counter(len(h[0]) for h in md_headings)

    base.update(
        {
            "output_non_ws_chars": len(hyp_norm),
            "output_cjk_chars": len(CJK_RE.findall(hyp_text)),
            "pua_or_bad_chars": len(PUA_OR_REPLACEMENT_RE.findall(hyp_text)),
            "char_ratio_vs_gt": char_ratio,
            "bigram_recall_vs_gt": None
            if gt.get("is_scanned")
            else _char_bigram_recall(ref_norm, hyp_norm),
            "bigram_precision_vs_gt": None
            if gt.get("is_scanned")
            else _char_bigram_precision(ref_norm, hyp_norm),
            "clause_hits": len(hyp_clauses),
            "clause_recall_vs_gt": clause_recall,
            "md_heading_levels": dict(sorted(heading_levels.items())),
            "has_html_table": "<table" in hyp_text.lower(),
            "has_md_table": bool(
                re.search(r"^\|.+\|$\n^\|[\s:\-|]+\|$", hyp_text, re.MULTILINE)
            ),
            "has_latex_formula": "$" in hyp_text,
            "deepdoc_pos_tags": len(DEEPDOC_TAG_RE.findall(hyp_text)),
        }
    )
    return base


def evaluate_benchmark_run(
    samples: list[dict[str, Any]],
    corpus_root: Path,
    runs_dir: Path,
) -> dict[str, Any]:
    report: dict[str, Any] = {"samples": {}}
    for sample in samples:
        sid = sample["id"]
        fpath = corpus_root / sample["file_name"]
        gt = extract_ground_truth(fpath)
        gt_summary = {
            k: v for k, v in gt.items() if k != "text" and k != "unique_clauses"
        }
        sample_entry: dict[str, Any] = {
            "file_name": sample["file_name"],
            "category": sample["category"],
            "rationale": sample["rationale"],
            "ground_truth": gt_summary,
            "engines": {},
        }
        sample_dir = runs_dir / sid
        if sample_dir.exists():
            for eng_dir in sorted(sample_dir.iterdir()):
                meta_path = eng_dir / "meta.json"
                if meta_path.exists():
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    sample_entry["engines"][eng_dir.name] = evaluate_engine_output(
                        gt, meta
                    )
        report["samples"][sid] = sample_entry
    return report


DIMENSIONS = ("文本", "顺序", "层级", "表格", "语义", "溯源", "性能", "集成")
WEIGHTS = (20, 15, 15, 15, 15, 10, 5, 5)


def score_review(
    runs: list[dict[str, Any]], ratings: dict[str, list[int]]
) -> dict[str, Any]:
    """Aggregate manual 0..4 anchors only on successful runs within each format.

    Ratings use the seven non-performance dimensions in DIMENSIONS order.
    Each key is the full sample id + "/" + engine. Failures affect availability.
    """
    groups = {}
    for run in runs:
        if run["status"] == "unsupported":
            continue
        group = run["engine"] + Path(run["file_name"]).suffix.lower()
        groups.setdefault(group, []).append(run)
    result = {}
    for group, attempts in groups.items():
        good = [run for run in attempts if run["status"] == "success"]
        entry = {"success": len(good), "attempted": len(attempts)}
        result[group] = entry
        if not good:
            continue
        values = []
        for run in good:
            key = run["sample_id"] + "/" + run["engine"]
            manual = ratings[key]
            if len(manual) != 7 or any(v not in range(5) for v in manual):
                raise ValueError(key)
            seconds = run.get("seconds_per_page") or run["elapsed_seconds"]
            if run["reused_cache"] and not run["server_duration_seconds"]:
                raise ValueError("Unknown historical timing: " + key)
            speed = sum(seconds <= cutoff for cutoff in (0.5, 2, 5, 15))
            values.append([*manual[:6], speed * len(good) / len(attempts), manual[-1]])
        means = [sum(col) / len(good) for col in zip(*values)]
        entry["dimensions"] = dict(zip(DIMENSIONS, [round(x * 25, 2) for x in means]))
        entry["weighted"] = round(sum(w * x / 4 for w, x in zip(WEIGHTS, means)), 2)
    return result
