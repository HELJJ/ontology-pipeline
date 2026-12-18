"""Local native Office parser adapter (python-docx for .docx, openpyxl for .xlsx)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook

from .base import ParseResult, compute_sha256

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _iter_docx_blocks(doc: Document):
    """Yield Paragraph and Table objects in exact document body order."""
    parent_elm = doc.element.body
    for child in parent_elm.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield Table(child, doc)


def _detect_heading_level(p: Paragraph) -> int | None:
    style_name = (p.style.name if p.style else "").strip()
    m = re.match(r"^(?:Heading|标题)\s*(\d+)", style_name, re.IGNORECASE)
    if m:
        return min(6, max(1, int(m.group(1))))
    if style_name.lower() in ("title", "标题"):
        return 1
    pPr = p._p.pPr
    if pPr is not None:
        outline = pPr.find(f"{W_NS}outlineLvl")
        if outline is not None:
            val = outline.get(f"{W_NS}val")
            if val is not None and val.isdigit():
                return min(6, int(val) + 1)
    return None


def _table_to_markdown(tbl: Table) -> tuple[str, list[list[str]]]:
    rows_data: list[list[str]] = []
    for row in tbl.rows:
        cells = [" ".join(c.text.split()) for c in row.cells]
        rows_data.append(cells)
    if not rows_data:
        return "", []
    col_count = max(len(r) for r in rows_data)
    norm_rows = [r + [""] * (col_count - len(r)) for r in rows_data]
    esc = lambda s: s.replace("|", "\\|")
    lines = [
        "| " + " | ".join(esc(c) for c in norm_rows[0]) + " |",
        "| " + " | ".join("---" for _ in range(col_count)) + " |",
    ]
    for r in norm_rows[1:]:
        lines.append("| " + " | ".join(esc(c) for c in r) + " |")
    return "\n".join(lines), norm_rows


class NativeOfficeAdapter:
    name = "native_office"

    def parse(self, sample_id: str, file_path: Path, out_dir: Path) -> ParseResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        sha256 = compute_sha256(file_path)
        ext = file_path.suffix.lower()

        if ext == ".docx":
            return self._parse_docx(sample_id, file_path, out_dir, sha256)
        if ext == ".xlsx":
            return self._parse_xlsx(sample_id, file_path, out_dir, sha256)

        reason = (
            "Legacy .doc binary format is not supported by python-docx (requires LibreOffice/antiword conversion)"
            if ext == ".doc"
            else f"NativeOfficeAdapter only handles .docx/.xlsx (got {ext})"
        )
        res = ParseResult(
            sample_id=sample_id,
            file_name=file_path.name,
            engine=self.name,
            status="unsupported",
            elapsed_seconds=0.0,
            error=reason,
            output_dir=str(out_dir),
            extra={"sha256": sha256, "ext": ext},
        )
        res.save_meta(out_dir / "meta.json")
        return res

    def _parse_docx(
        self, sample_id: str, file_path: Path, out_dir: Path, sha256: str
    ) -> ParseResult:
        t0 = time.perf_counter()
        try:
            doc = Document(str(file_path))
            md_blocks: list[str] = []
            structured: list[dict[str, Any]] = []
            heading_count = 0
            table_count = 0
            block_idx = 0

            for body_index, blk in enumerate(_iter_docx_blocks(doc)):
                if isinstance(blk, Paragraph):
                    txt = blk.text.strip()
                    if not txt:
                        continue
                    lvl = _detect_heading_level(blk)
                    style_name = blk.style.name if blk.style else ""
                    if lvl is not None:
                        heading_count += 1
                        md_blocks.append(f"{'#' * lvl} {txt}")
                        structured.append(
                            {
                                "block_idx": block_idx,
                                "body_index": body_index,
                                "type": "heading",
                                "level": lvl,
                                "style": style_name,
                                "text": txt,
                            }
                        )
                    else:
                        md_blocks.append(txt)
                        structured.append(
                            {
                                "block_idx": block_idx,
                                "body_index": body_index,
                                "type": "paragraph",
                                "style": style_name,
                                "text": txt,
                            }
                        )
                    block_idx += 1
                elif isinstance(blk, Table):
                    md_tbl, rows = _table_to_markdown(blk)
                    table_count += 1
                    if md_tbl:
                        md_blocks.append(md_tbl)
                    structured.append(
                        {
                            "block_idx": block_idx,
                            "body_index": body_index,
                            "type": "table",
                            "rows": len(rows),
                            "cols": len(rows[0]) if rows else 0,
                            "data": rows,
                            "merged_cells": [
                                {
                                    "row": ri,
                                    "cell": ci,
                                    "grid_span": tc.grid_span,
                                    "v_merge": tc.vMerge,
                                }
                                for ri, tr in enumerate(blk._tbl.tr_lst)
                                for ci, tc in enumerate(tr.tc_lst)
                                if tc.grid_span > 1 or tc.vMerge is not None
                            ],
                        }
                    )
                    block_idx += 1

            md_text = "\n\n".join(md_blocks) + "\n"
            md_path = out_dir / "output.md"
            json_path = out_dir / "structured.json"
            md_path.write_text(md_text, encoding="utf-8")
            json_path.write_text(
                json.dumps(structured, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            elapsed = round(time.perf_counter() - t0, 4)

            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="success",
                elapsed_seconds=elapsed,
                server_duration_seconds=elapsed,
                char_count=len(md_text),
                non_ws_char_count=len("".join(md_text.split())),
                table_count=table_count,
                heading_count=heading_count,
                has_page_provenance=False,
                has_bbox_provenance=False,
                output_dir=str(out_dir),
                artifacts={
                    "output.md": str(md_path),
                    "structured.json": str(json_path),
                },
                extra={
                    "sha256": sha256,
                    "parser": "python-docx",
                    "block_count": block_idx,
                },
            )
            res.save_meta(out_dir / "meta.json")
            return res
        except Exception as exc:  # noqa: BLE001 - persist per-file errors
            elapsed = round(time.perf_counter() - t0, 4)
            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="failed",
                elapsed_seconds=elapsed,
                error=f"{type(exc).__name__}: {exc}",
                output_dir=str(out_dir),
                extra={"sha256": sha256},
            )
            res.save_meta(out_dir / "meta.json")
            return res

    def _parse_xlsx(
        self, sample_id: str, file_path: Path, out_dir: Path, sha256: str
    ) -> ParseResult:
        t0 = time.perf_counter()
        try:
            wb = load_workbook(str(file_path), read_only=False, data_only=False)
            md_parts: list[str] = [f"# {file_path.stem}"]
            sheets_summary: list[dict[str, Any]] = []
            total_rows = 0

            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                rows_iter = ws.iter_rows(values_only=True)
                header: list[str] = []
                data_rows: list[list[str]] = []
                row_count = 0
                non_empty_cells = 0
                for idx, row in enumerate(rows_iter):
                    row_count += 1
                    vals = ["" if v is None else str(v) for v in row]
                    non_empty_cells += sum(1 for v in vals if v)
                    if idx == 0:
                        header = vals
                    else:
                        data_rows.append(vals)
                total_rows += row_count
                sheets_summary.append(
                    {
                        "sheet_name": sheet_name,
                        "row_count": row_count,
                        "col_count": len(header),
                        "non_empty_cells": non_empty_cells,
                        "header": header,
                        "rows": data_rows,
                        "merged_ranges": [str(r) for r in ws.merged_cells.ranges],
                    }
                )
                md_parts.append(
                    f"\n## Sheet: {sheet_name} ({row_count} rows x {len(header)} cols)"
                )
                if header:
                    esc = lambda s: s.replace("|", "\\|")
                    md_parts.append("| " + " | ".join(esc(c) for c in header) + " |")
                    md_parts.append("| " + " | ".join("---" for _ in header) + " |")
                    for r in data_rows:
                        padded = r + [""] * (len(header) - len(r))
                        md_parts.append(
                            "| "
                            + " | ".join(esc(c) for c in padded[: len(header)])
                            + " |"
                        )
            wb.close()

            md_text = "\n".join(md_parts) + "\n"
            md_path = out_dir / "output.md"
            json_path = out_dir / "structured.json"
            md_path.write_text(md_text, encoding="utf-8")
            json_path.write_text(
                json.dumps(sheets_summary, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            elapsed = round(time.perf_counter() - t0, 4)

            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="success",
                elapsed_seconds=elapsed,
                server_duration_seconds=elapsed,
                char_count=len(md_text),
                non_ws_char_count=len("".join(md_text.split())),
                table_count=len(sheets_summary),
                heading_count=len(sheets_summary) + 1,
                has_page_provenance=False,
                has_bbox_provenance=False,
                output_dir=str(out_dir),
                artifacts={
                    "output.md": str(md_path),
                    "structured.json": str(json_path),
                },
                extra={
                    "sha256": sha256,
                    "parser": "openpyxl",
                    "sheet_count": len(sheets_summary),
                    "total_rows": total_rows,
                },
            )
            res.save_meta(out_dir / "meta.json")
            return res
        except Exception as exc:  # noqa: BLE001 - persist per-file errors
            elapsed = round(time.perf_counter() - t0, 4)
            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="failed",
                elapsed_seconds=elapsed,
                error=f"{type(exc).__name__}: {exc}",
                output_dir=str(out_dir),
                extra={"sha256": sha256},
            )
            res.save_meta(out_dir / "meta.json")
            return res
