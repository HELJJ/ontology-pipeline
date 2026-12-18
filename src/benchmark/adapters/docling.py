"""Docling Serve 1.43.0 / Docling 2.159.1 adapter (md + json outputs with provenance)."""

from __future__ import annotations

import json
import mimetypes
import re
import time
from pathlib import Path
from typing import Any

import httpx

from .base import ParseResult, compute_sha256

MD_HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)
MD_TABLE_SEP_RE = re.compile(
    r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$", re.MULTILINE
)


class DoclingAdapter:
    name = "docling"

    def __init__(
        self,
        base_url: str = "http://10.13.14.230:5001",
        timeout_seconds: float = 600.0,
        do_ocr: bool = True,
        do_table_structure: bool = True,
        table_mode: str = "accurate",
        do_pdf_heading_hierarchy: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.do_ocr = do_ocr
        self.do_table_structure = do_table_structure
        self.table_mode = table_mode
        self.do_pdf_heading_hierarchy = do_pdf_heading_hierarchy

    def _make_client(self) -> httpx.Client:
        return httpx.Client(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self.timeout_seconds, connect=15.0),
        )

    @staticmethod
    def _inspect_docling_json(doc_json: dict[str, Any] | None) -> dict[str, Any]:
        if not isinstance(doc_json, dict):
            return {
                "json_tables": 0,
                "json_texts": 0,
                "json_section_headers": 0,
                "has_page_provenance": False,
                "has_bbox_provenance": False,
                "pages_count": 0,
            }
        texts = doc_json.get("texts") or []
        tables = doc_json.get("tables") or []
        pages = doc_json.get("pages") or {}
        has_page = False
        has_bbox = False
        section_headers = 0
        for item in texts:
            if not isinstance(item, dict):
                continue
            if item.get("label") in ("section_header", "title"):
                section_headers += 1
            for prov in item.get("prov") or []:
                if isinstance(prov, dict):
                    if prov.get("page_no") is not None:
                        has_page = True
                    if prov.get("bbox"):
                        has_bbox = True
        for tbl in tables:
            if not isinstance(tbl, dict):
                continue
            for prov in tbl.get("prov") or []:
                if isinstance(prov, dict):
                    if prov.get("page_no") is not None:
                        has_page = True
                    if prov.get("bbox"):
                        has_bbox = True
        return {
            "json_tables": len(tables),
            "json_texts": len(texts),
            "json_section_headers": section_headers,
            "has_page_provenance": has_page,
            "has_bbox_provenance": has_bbox,
            "pages_count": len(pages) if isinstance(pages, dict) else 0,
        }

    def parse(self, sample_id: str, file_path: Path, out_dir: Path) -> ParseResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        sha256 = compute_sha256(file_path)
        t0 = time.perf_counter()
        mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"

        data_fields: dict[str, Any] = {
            "to_formats": ["md", "json"],
            "do_ocr": str(self.do_ocr).lower(),
            "do_table_structure": str(self.do_table_structure).lower(),
            "table_mode": self.table_mode,
            "do_pdf_heading_hierarchy": str(self.do_pdf_heading_hierarchy).lower(),
        }
        http_status: int | None = None

        try:
            with self._make_client() as client:
                raw = file_path.read_bytes()
                resp = client.post(
                    f"{self.base_url}/v1/convert/file",
                    data=data_fields,
                    files={"files": (file_path.name, raw, mime)},
                )
                http_status = resp.status_code
                elapsed = round(time.perf_counter() - t0, 3)

                if resp.status_code >= 400:
                    status = (
                        "unsupported"
                        if resp.status_code in (400, 415, 422)
                        else "failed"
                    )
                    res = ParseResult(
                        sample_id=sample_id,
                        file_name=file_path.name,
                        engine=self.name,
                        status=status,
                        elapsed_seconds=elapsed,
                        http_status=http_status,
                        error=f"HTTP {resp.status_code}: {resp.text[:500]}",
                        output_dir=str(out_dir),
                        extra={"sha256": sha256},
                    )
                    res.save_meta(out_dir / "meta.json")
                    return res

                payload = resp.json()
                raw_resp_path = out_dir / "response.json"
                raw_resp_path.write_text(
                    json.dumps(payload, ensure_ascii=False), encoding="utf-8"
                )

                conv_status = payload.get("status")
                errors = payload.get("errors") or []
                doc_obj = payload.get("document") or {}
                md_text = doc_obj.get("md_content") or ""
                doc_json = doc_obj.get("json_content")

                artifacts: dict[str, str] = {"response.json": str(raw_resp_path)}
                md_path = out_dir / "output.md"
                md_path.write_text(md_text, encoding="utf-8")
                artifacts["output.md"] = str(md_path)

                if doc_json is not None:
                    json_path = out_dir / "output.json"
                    json_path.write_text(
                        json.dumps(doc_json, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    artifacts["output.json"] = str(json_path)

                jstats = self._inspect_docling_json(doc_json)
                md_headings = len(MD_HEADING_RE.findall(md_text))
                md_tables = len(MD_TABLE_SEP_RE.findall(md_text))
                server_dur = payload.get("processing_time")
                if server_dur is not None:
                    server_dur = round(float(server_dur), 3)

                final_status = "success"
                err_msg = None
                if conv_status and conv_status not in ("success", "partial_success"):
                    final_status = "failed"
                    err_msg = f"Docling status={conv_status}, errors={errors}"
                elif conv_status == "partial_success":
                    err_msg = f"partial_success: {errors}"

                res = ParseResult(
                    sample_id=sample_id,
                    file_name=file_path.name,
                    engine=self.name,
                    status=final_status,
                    elapsed_seconds=elapsed,
                    server_duration_seconds=server_dur,
                    http_status=http_status,
                    error=err_msg,
                    char_count=len(md_text),
                    non_ws_char_count=len("".join(md_text.split())),
                    table_count=max(md_tables, jstats["json_tables"]),
                    heading_count=max(md_headings, jstats["json_section_headers"]),
                    has_page_provenance=jstats["has_page_provenance"],
                    has_bbox_provenance=jstats["has_bbox_provenance"],
                    output_dir=str(out_dir),
                    artifacts=artifacts,
                    extra={
                        "sha256": sha256,
                        "conv_status": conv_status,
                        "errors": errors,
                        "md_headings": md_headings,
                        "md_tables": md_tables,
                        **jstats,
                    },
                )
                res.save_meta(out_dir / "meta.json")
                return res

        except httpx.TimeoutException as exc:
            elapsed = round(time.perf_counter() - t0, 3)
            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="timeout",
                elapsed_seconds=elapsed,
                http_status=http_status,
                error=f"HTTP timeout after {self.timeout_seconds}s: {exc}",
                output_dir=str(out_dir),
                extra={"sha256": sha256},
            )
            res.save_meta(out_dir / "meta.json")
            return res
        except Exception as exc:  # noqa: BLE001 - persist per-file errors
            elapsed = round(time.perf_counter() - t0, 3)
            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="failed",
                elapsed_seconds=elapsed,
                http_status=http_status,
                error=f"{type(exc).__name__}: {exc}",
                output_dir=str(out_dir),
                extra={"sha256": sha256},
            )
            res.save_meta(out_dir / "meta.json")
            return res
