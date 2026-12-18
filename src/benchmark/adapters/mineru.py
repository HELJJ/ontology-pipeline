"""MinerU 4.4.6 Tasks API adapter (strictly serial, proxy-disabled, verified SHA-256 cache reuse)."""

from __future__ import annotations

import json
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

from .base import ParseResult, compute_sha256

MD_HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)
HTML_TABLE_RE = re.compile(r"<table\b", re.IGNORECASE)


class MinerUAdapter:
    name = "mineru"

    def __init__(
        self,
        base_url: str = "http://10.13.14.230:5002",
        tier: str = "standard",
        language: str = "auto",
        poll_interval: float = 2.0,
        timeout_seconds: float = 900.0,
        reuse_cache_dir: Path | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.tier = tier
        self.language = language
        self.poll_interval = poll_interval
        self.timeout_seconds = timeout_seconds
        self.reuse_cache_dir = reuse_cache_dir

    def _make_client(self, timeout: float = 120.0) -> httpx.Client:
        return httpx.Client(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(timeout, connect=15.0),
        )

    def _try_reuse_cache(
        self,
        sample_id: str,
        file_path: Path,
        sha256: str,
        out_dir: Path,
    ) -> ParseResult | None:
        if not self.reuse_cache_dir:
            return None
        cached_dir = self.reuse_cache_dir / sha256
        record_path = cached_dir / "record.json"
        md_path = cached_dir / "markdown.md"
        if not (record_path.exists() and md_path.exists()):
            return None

        record = json.loads(record_path.read_text(encoding="utf-8"))
        if record.get("sha256") != sha256:
            return None

        out_dir.mkdir(parents=True, exist_ok=True)
        artifacts: dict[str, str] = {}
        for fname in (
            "markdown.md",
            "middle_json.json",
            "structured_content.json",
            "result.zip",
            "record.json",
        ):
            src = cached_dir / fname
            if src.exists():
                dst = out_dir / fname
                shutil.copy2(src, dst)
                artifacts[fname] = str(dst)

        # Query server for historical task duration_ms if available
        task_id = record.get("task_id")
        server_dur: float | None = None
        http_status: int | None = None
        if task_id:
            try:
                with self._make_client(timeout=15.0) as client:
                    resp = client.get(f"{self.base_url}/v1/tasks/{task_id}")
                    http_status = resp.status_code
                    if resp.status_code == 200:
                        tdata = resp.json()
                        files = tdata.get("files") or []
                        if files and files[0].get("parse", {}).get("duration_ms"):
                            server_dur = round(
                                float(files[0]["parse"]["duration_ms"]) / 1000.0, 3
                            )
            except (OSError, httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                print(f"Optional MinerU metadata unavailable: {exc}")

        md_text = (out_dir / "markdown.md").read_text(encoding="utf-8")
        stats = self._analyze_outputs(md_text, out_dir)
        res = ParseResult(
            sample_id=sample_id,
            file_name=file_path.name,
            engine=self.name,
            status="success",
            elapsed_seconds=server_dur if server_dur is not None else 0.0,
            server_duration_seconds=server_dur,
            reused_cache=True,
            http_status=http_status,
            char_count=len(md_text),
            non_ws_char_count=len("".join(md_text.split())),
            table_count=stats["table_count"],
            heading_count=stats["heading_count"],
            has_page_provenance=stats["has_page_provenance"],
            has_bbox_provenance=stats["has_bbox_provenance"],
            output_dir=str(out_dir),
            artifacts=artifacts,
            extra={
                "task_id": task_id,
                "sha256": sha256,
                "reused_from": str(cached_dir),
                **stats["extra"],
            },
        )
        res.save_meta(out_dir / "meta.json")
        return res

    @staticmethod
    def _analyze_outputs(md_text: str, out_dir: Path) -> dict[str, Any]:
        headings = len(MD_HEADING_RE.findall(md_text))
        html_tables = len(HTML_TABLE_RE.findall(md_text))
        has_page = False
        has_bbox = False
        structured_items = 0
        structured_tables = 0
        pages_seen: set[int] = set()

        sc_path = out_dir / "structured_content.json"
        if sc_path.exists():
            try:
                sc = json.loads(sc_path.read_text(encoding="utf-8"))
                if isinstance(sc, list):
                    structured_items = len(sc)
                    for item in sc:
                        if not isinstance(item, dict):
                            continue
                        if "page_idx" in item:
                            has_page = True
                            pages_seen.add(int(item["page_idx"]))
                        if item.get("bbox"):
                            has_bbox = True
                        if item.get("type") == "table":
                            structured_tables += 1
                elif isinstance(sc, dict) and isinstance(sc.get("pages"), list):
                    # MinerU 4.4.6 structured_content schema: {pages: [{page_idx, blocks: [...]}]}
                    for pg in sc["pages"]:
                        if not isinstance(pg, dict):
                            continue
                        if "page_idx" in pg:
                            has_page = True
                            pages_seen.add(int(pg["page_idx"]))
                        blocks = pg.get("blocks") or []
                        structured_items += len(blocks)
                        for blk in blocks:
                            if not isinstance(blk, dict):
                                continue
                            if blk.get("bbox"):
                                has_bbox = True
                            if blk.get("type") == "table":
                                structured_tables += 1
            except (OSError, httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                print(f"Optional MinerU metadata unavailable: {exc}")

        mj_path = out_dir / "middle_json.json"
        if mj_path.exists() and (not has_page or not has_bbox):
            try:
                mj = json.loads(mj_path.read_text(encoding="utf-8"))
                if isinstance(mj, dict) and mj.get("pdf_info"):
                    has_page = True
                    for pg in mj["pdf_info"]:
                        for blk in pg.get("para_blocks", []) + pg.get(
                            "preproc_blocks", []
                        ):
                            if isinstance(blk, dict) and blk.get("bbox"):
                                has_bbox = True
                                break
                elif isinstance(mj, dict) and isinstance(mj.get("pages"), list):
                    # docvortex.middle v2.0 schema
                    has_page = True
                    for pg in mj["pages"]:
                        if not isinstance(pg, dict):
                            continue
                        for blk in pg.get("blocks") or []:
                            if isinstance(blk, dict) and blk.get("bbox"):
                                has_bbox = True
                                break
            except (OSError, httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                print(f"Optional MinerU metadata unavailable: {exc}")

        return {
            "heading_count": headings,
            "table_count": max(html_tables, structured_tables),
            "has_page_provenance": has_page,
            "has_bbox_provenance": has_bbox,
            "extra": {
                "html_tables_in_md": html_tables,
                "structured_tables": structured_tables,
                "structured_items": structured_items,
                "pages_in_structured": len(pages_seen),
            },
        }

    def parse(self, sample_id: str, file_path: Path, out_dir: Path) -> ParseResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        sha256 = compute_sha256(file_path)

        cached = self._try_reuse_cache(sample_id, file_path, sha256, out_dir)
        if cached is not None:
            return cached

        t0 = time.perf_counter()
        ext = file_path.suffix.lower()
        task_id: str | None = None
        last_status: int | None = None

        try:
            with self._make_client(timeout=180.0) as client:
                # 1. Create task (MinerU 4.4.6 strict schema: no 'language', 'bytes' required)
                raw = file_path.read_bytes()
                payload = {
                    "tier": self.tier,
                    "output_formats": ["default"],
                    "files": [
                        {
                            "file_name": file_path.name,
                            "bytes": len(raw),
                            "sha256sum": sha256,
                        }
                    ],
                }
                r_create = client.post(f"{self.base_url}/v1/tasks", json=payload)
                last_status = r_create.status_code
                if r_create.status_code >= 400:
                    elapsed = round(time.perf_counter() - t0, 3)
                    status = (
                        "unsupported"
                        if r_create.status_code in (400, 415, 422)
                        else "failed"
                    )
                    res = ParseResult(
                        sample_id=sample_id,
                        file_name=file_path.name,
                        engine=self.name,
                        status=status,
                        elapsed_seconds=elapsed,
                        http_status=r_create.status_code,
                        error=f"Create task failed ({r_create.status_code}): {r_create.text[:400]}",
                        output_dir=str(out_dir),
                        extra={"ext": ext},
                    )
                    res.save_meta(out_dir / "meta.json")
                    return res

                created = r_create.json()
                (out_dir / "created.json").write_bytes(r_create.content)
                task_id = created["task_id"]
                file_entry = created["files"][0]
                if file_entry["status"] == "waiting-file":
                    upload = file_entry.get("upload") or {}
                    url = upload.get("url") or file_entry.get("upload_url")
                    if not url:
                        raise ValueError("waiting-file without upload.url")
                    url = str(httpx.URL(self.base_url).join(url))
                    if not url.startswith(self.base_url + "/"):
                        raise ValueError("unexpected upload origin")
                    r_up = client.put(
                        url,
                        content=raw,
                        headers=upload.get("headers")
                        or {"Content-Type": "application/octet-stream"},
                    )
                    last_status = r_up.status_code
                    r_up.raise_for_status()

                # 3. Poll task until completed/failed/timeout
                deadline = t0 + self.timeout_seconds
                task_data: dict[str, Any] = {}
                while True:
                    r_poll = client.get(f"{self.base_url}/v1/tasks/{task_id}")
                    last_status = r_poll.status_code
                    if r_poll.status_code != 200:
                        raise RuntimeError(
                            f"Poll failed ({r_poll.status_code}): {r_poll.text[:300]}"
                        )
                    task_data = r_poll.json()
                    (out_dir / "task.json").write_bytes(r_poll.content)
                    t_status = task_data.get("status")
                    if t_status == "completed":
                        break
                    if t_status in (
                        "failed",
                        "cancelled",
                        "canceled",
                        "partial",
                        "error",
                    ):
                        elapsed = round(time.perf_counter() - t0, 3)
                        res = ParseResult(
                            sample_id=sample_id,
                            file_name=file_path.name,
                            engine=self.name,
                            status="failed",
                            elapsed_seconds=elapsed,
                            http_status=last_status,
                            error=f"Task {t_status}: {json.dumps(task_data, ensure_ascii=False)[:500]}",
                            output_dir=str(out_dir),
                            extra={"task_id": task_id, "task_data": task_data},
                        )
                        res.save_meta(out_dir / "meta.json")
                        return res
                    if time.perf_counter() > deadline:
                        elapsed = round(time.perf_counter() - t0, 3)
                        res = ParseResult(
                            sample_id=sample_id,
                            file_name=file_path.name,
                            engine=self.name,
                            status="timeout",
                            elapsed_seconds=elapsed,
                            http_status=last_status,
                            error=f"Polling timed out after {self.timeout_seconds}s (last status={t_status})",
                            output_dir=str(out_dir),
                            extra={"task_id": task_id},
                        )
                        res.save_meta(out_dir / "meta.json")
                        return res
                    time.sleep(self.poll_interval)

                # 4. Download result.zip
                f0 = task_data["files"][0]
                if f0.get("status") != "completed":
                    elapsed = round(time.perf_counter() - t0, 3)
                    res = ParseResult(
                        sample_id=sample_id,
                        file_name=file_path.name,
                        engine=self.name,
                        status="failed",
                        elapsed_seconds=elapsed,
                        http_status=last_status,
                        error=f"File status {f0.get('status')}: {json.dumps(f0, ensure_ascii=False)[:400]}",
                        output_dir=str(out_dir),
                        extra={"task_id": task_id},
                    )
                    res.save_meta(out_dir / "meta.json")
                    return res

                result_url = f0["result_url"]
                if result_url.startswith("/"):
                    result_url = f"{self.base_url}{result_url}"
                if not result_url.startswith(self.base_url + "/"):
                    raise ValueError("Unexpected result origin")
                r_zip = client.get(result_url)
                last_status = r_zip.status_code
                r_zip.raise_for_status()
                zip_path = out_dir / "result.zip"
                zip_path.write_bytes(r_zip.content)

                artifacts: dict[str, str] = {"result.zip": str(zip_path)}
                md_text = ""
                with zipfile.ZipFile(zip_path, "r") as zf:
                    for member in zf.namelist():
                        base = Path(member).name
                        if not base:
                            continue
                        if base.endswith(".md"):
                            data = zf.read(member)
                            dst = out_dir / "markdown.md"
                            dst.write_bytes(data)
                            md_text = data.decode("utf-8", errors="replace")
                            artifacts["markdown.md"] = str(dst)
                        elif base == "middle_json.json" or base.endswith(
                            "_middle.json"
                        ):
                            dst = out_dir / "middle_json.json"
                            dst.write_bytes(zf.read(member))
                            artifacts["middle_json.json"] = str(dst)
                        elif base in (
                            "structured_content.json",
                            "content_list.json",
                        ) or base.endswith("_content_list.json"):
                            dst = out_dir / "structured_content.json"
                            dst.write_bytes(zf.read(member))
                            artifacts["structured_content.json"] = str(dst)

                elapsed = round(time.perf_counter() - t0, 3)
                server_dur = None
                if f0.get("parse", {}).get("duration_ms") is not None:
                    server_dur = round(float(f0["parse"]["duration_ms"]) / 1000.0, 3)

                stats = self._analyze_outputs(md_text, out_dir)
                res = ParseResult(
                    sample_id=sample_id,
                    file_name=file_path.name,
                    engine=self.name,
                    status="success",
                    elapsed_seconds=elapsed,
                    server_duration_seconds=server_dur,
                    reused_cache=False,
                    http_status=last_status,
                    char_count=len(md_text),
                    non_ws_char_count=len("".join(md_text.split())),
                    table_count=stats["table_count"],
                    heading_count=stats["heading_count"],
                    has_page_provenance=stats["has_page_provenance"],
                    has_bbox_provenance=stats["has_bbox_provenance"],
                    output_dir=str(out_dir),
                    artifacts=artifacts,
                    extra={
                        "task_id": task_id,
                        "sha256": sha256,
                        "parse_meta": f0.get("parse"),
                        **stats["extra"],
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
                http_status=last_status,
                error=f"HTTP timeout: {exc}",
                output_dir=str(out_dir),
                extra={"task_id": task_id},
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
                http_status=last_status,
                error=f"{type(exc).__name__}: {exc}",
                output_dir=str(out_dir),
                extra={"task_id": task_id},
            )
            res.save_meta(out_dir / "meta.json")
            return res
