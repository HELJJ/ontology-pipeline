"""RAGFlow DeepDoc v0.20.5 CPU adapter (strictly serial, <=32 MiB, proxy-disabled)."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from .base import ParseResult, compute_sha256

DEEPDOC_MAX_BYTES = 32 * 1024 * 1024
CLAUSE_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s+|\d+(?:\.\d+){0,2}\s+\S|[一二三四五六七八九十]+、)", re.MULTILINE
)


class DeepDocAdapter:
    name = "deepdoc"

    def __init__(
        self,
        base_url: str = "http://10.13.14.230:15023",
        timeout_seconds: float = 600.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    def _make_client(self) -> httpx.Client:
        return httpx.Client(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(self.timeout_seconds, connect=15.0),
        )

    def parse(self, sample_id: str, file_path: Path, out_dir: Path) -> ParseResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        sha256 = compute_sha256(file_path)
        ext = file_path.suffix.lower()
        size_bytes = file_path.stat().st_size

        endpoint_map = {
            ".pdf": "/deepdoc/v1/parse/pdf",
            ".docx": "/deepdoc/v1/parse/docx",
        }
        if ext not in endpoint_map:
            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="unsupported",
                elapsed_seconds=0.0,
                error=f"DeepDoc service only exposes /parse/pdf and /parse/docx (got {ext})",
                output_dir=str(out_dir),
                extra={"sha256": sha256, "ext": ext},
            )
            res.save_meta(out_dir / "meta.json")
            return res

        if size_bytes > DEEPDOC_MAX_BYTES:
            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="unsupported",
                elapsed_seconds=0.0,
                error=f"File size {size_bytes} exceeds DeepDoc 32 MiB limit",
                output_dir=str(out_dir),
                extra={"sha256": sha256, "size_bytes": size_bytes},
            )
            res.save_meta(out_dir / "meta.json")
            return res

        url = f"{self.base_url}{endpoint_map[ext]}"
        t0 = time.perf_counter()
        http_status: int | None = None

        try:
            raw = file_path.read_bytes()
            with self._make_client() as client:
                resp = client.post(
                    url,
                    content=raw,
                    headers={
                        "Content-Type": "application/octet-stream",
                        "X-File-Name": quote(file_path.name, safe=""),
                    },
                )
            http_status = resp.status_code
            elapsed = round(time.perf_counter() - t0, 3)

            if resp.status_code >= 400:
                status = (
                    "unsupported"
                    if resp.status_code in (400, 413, 415, 422)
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
            raw_json_path = out_dir / "response.json"
            raw_json_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            text = payload.get("text") or ""
            tables = payload.get("tables") or []
            text_path = out_dir / "output.txt"
            text_path.write_text(text, encoding="utf-8")

            # Build a combined markdown view (text + tables) for uniform downstream inspection
            combined_parts = [text]
            if tables:
                combined_parts.append("\n\n<!-- DEEPDOC_TABLES -->\n")
                for idx, tbl in enumerate(tables, 1):
                    tbl_str = (
                        tbl
                        if isinstance(tbl, str)
                        else json.dumps(tbl, ensure_ascii=False)
                    )
                    combined_parts.append(f"\n<!-- TABLE {idx} -->\n{tbl_str}\n")
            combined_md = "".join(combined_parts)
            md_path = out_dir / "output.md"
            md_path.write_text(combined_md, encoding="utf-8")

            artifacts: dict[str, str] = {
                "response.json": str(raw_json_path),
                "output.txt": str(text_path),
                "output.md": str(md_path),
            }

            # Check whether DeepDoc returns any page/bbox markers (e.g. @@page x0 x1 y0 y1##)
            has_page = bool(re.search(r"@@\d+\t", text))
            has_bbox = bool(re.search(r"@@\d+\t[\d.]+\t[\d.]+\t[\d.]+\t[\d.]+##", text))
            heading_est = len(CLAUSE_HEADING_RE.findall(text))

            res = ParseResult(
                sample_id=sample_id,
                file_name=file_path.name,
                engine=self.name,
                status="success",
                elapsed_seconds=elapsed,
                server_duration_seconds=payload.get("elapsed_seconds"),
                http_status=http_status,
                char_count=len(combined_md),
                non_ws_char_count=len("".join(combined_md.split())),
                table_count=len(tables),
                heading_count=heading_est,
                has_page_provenance=has_page,
                has_bbox_provenance=has_bbox,
                output_dir=str(out_dir),
                artifacts=artifacts,
                extra={
                    "sha256": sha256,
                    "backend": payload.get("backend"),
                    "source": payload.get("source"),
                    "text_char_count": len(text),
                    "tables_char_count": sum(len(str(t)) for t in tables),
                    "raw_keys": sorted(payload.keys()),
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
