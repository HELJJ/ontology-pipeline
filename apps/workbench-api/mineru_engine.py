"""Offline routing and single-document MinerU Tasks API adapter for the workbench."""

import hashlib
from stream_hash import file_digest
import io
import json
import re
import sys
import tempfile
from functools import wraps
from pathlib import Path

import httpx2
from fastapi import HTTPException

from reading import _render_lock
from upload import NormalizedResult, ParseRequest, RemoteState, RouteDecision

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.step1_ingest.parsers.pdf.normalizer import normalize
from src.step1_ingest.parsers.pdf.preflight import preflight
from src.step1_ingest.storage.__main__ import (
    LIMIT,
    extract,
    read_record,
    transfer,
    verify_content,
)

ORIGIN = "http://10.13.14.230:5002"
KINDS = {
    "electronic": "电子",
    "scanned": "扫描",
    "mixed": "混合",
    "uncertain": "类型未确定",
}


def _safe(fn):
    """Avoid exposing local paths, response bodies or document contents to U3."""

    @wraps(fn)
    def call(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except HTTPException:
            raise
        except Exception:  # noqa: BLE001 - third-party diagnostics can contain private data
            raise HTTPException(502, "MinerU 回执、通信或归档校验失败") from None

    return call


def _require(ok):
    if not ok:
        raise HTTPException(502, "MinerU 任务身份、状态或结果不一致")


def _inspect(pdf):
    if pdf.suffix.lower() != ".pdf" or not pdf.is_file():
        raise HTTPException(422, "需要可读取的 PDF 原件")
    if pdf.stat().st_size > LIMIT:
        raise HTTPException(413, "PDF 超过 256 MiB")
    with _render_lock:
        report = preflight([pdf])
    if report["source_errors"] or len(report["documents"]) != 1:
        raise HTTPException(422, "M1 无法核对 PDF 原件")
    doc = report["documents"][0]
    if doc["preflight_status"] != "success" or doc["preflight_level"] not in {
        "PASS",
        "WARNING",
    }:
        raise HTTPException(422, "M1 未通过，请检查 PDF 完整性和提取权限")
    return doc


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _id(value):
    _require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,160}", value))
    return value


def _request(method, path, *, target=None, **kwargs):
    # No automatic resubmission, proxy inheritance or forwarding to supplied URLs.
    with (
        httpx2.Client(
            base_url=ORIGIN, trust_env=False, follow_redirects=False, timeout=60
        ) as client,
        client.stream(method, path, **kwargs) as response,
    ):
        if not response.is_success:
            raise HTTPException(502, f"MinerU {method} HTTP {response.status_code}")
        limit = LIMIT if target else 1024**2
        with target.open("xb") if target else io.BytesIO() as out:
            for chunk in response.iter_bytes(65536):
                _require(out.tell() + len(chunk) <= limit)
                out.write(chunk)
            if target:
                return
            return json.loads(out.getvalue())


def _finish(root, record, pdf):
    """Apply the M3 member, CRC and reference checks before reading M4."""
    _require(root.name == record["sha256"])
    files = {}
    (root / "record.json").write_bytes(json.dumps(record, indent=2).encode())
    read_record(root)
    for name in ("record.json", "result.zip"):
        with (root / name).open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        files[name] = {"sha256": digest, "size_bytes": (root / name).stat().st_size}
    raw = extract(root, files)
    refs = verify_content(raw, record["page_count"], files)
    manifest = {"version": 1, "source": record, "files": files, "references": refs}
    (root / "manifest.json").write_bytes(
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    )
    doc = normalize(root)
    blocks = sum(len(p.blocks) for p in doc.pages)
    _require(blocks and doc.result_sha256 == files["result.zip"]["sha256"])
    # M7 needs original bytes only to verify pages without extracted blocks.
    if any(not p.blocks for p in doc.pages):
        with pdf.open("rb") as source:
            _require(
                transfer(source, root / "original.pdf", record["size_bytes"])
                == doc.document_sha256
            )
    return NormalizedResult(
        document_id=doc.document_sha256,
        result_sha256=doc.result_sha256,
        engine="mineru",
        pages=doc.page_count,
        blocks=blocks,
        readable=True,
        error=None,
    )


class MinerUEngine:
    def __init__(self, storage: Path):
        self.receipts = storage / "mineru"

    @_safe
    def decide(self, pdf: Path, request: ParseRequest) -> RouteDecision:
        doc = _inspect(pdf)
        if doc["sha256"] != request.document_id:
            raise HTTPException(409, "PDF 摘要与文档不一致")
        choice = (
            "自动选择唯一通过适配的引擎" if request.engine == "auto" else "指定引擎"
        )
        return RouteDecision(
            requested=request.engine,
            engine="mineru",
            scope="document",
            policy="pdf-v1",
            reason=f"M1 {doc['preflight_level']}，{doc['page_count']} 页，抽样为{KINDS[doc['kind']]} PDF。"
            f"{choice} MinerU，整份解析，standard 档，自动 OCR。",
        )

    def _receipt(self, remote_id):
        path = self.receipts / (_hash(_id(remote_id)) + ".json")
        receipt = json.loads(path.read_bytes())
        _require(receipt["record"]["task_id"] == remote_id)
        return receipt

    def _reserve(self, request_key):
        self.receipts.mkdir(parents=True, exist_ok=True)
        marker = self.receipts / (_hash(request_key) + ".request")
        try:
            marker.touch(exist_ok=False)
        except FileExistsError:
            raise HTTPException(409, "请求已登记，请恢复原尝试") from None
        return marker

    def _remember(self, marker, record, pdf):
        # Persist identity before PUT. An empty reservation is ambiguous:
        # 230 offers no remote lookup by client request key.
        task = _id(record["task_id"])
        receipt = {"key": marker.stem, "record": record, "pdf": str(pdf.absolute())}
        path = self.receipts / (_hash(task) + ".json")
        with path.open("xb") as stream:
            stream.write(json.dumps(receipt).encode())
        marker.write_text(task, encoding="ascii")
        return receipt

    @_safe
    def submit(self, pdf: Path, request_key: str) -> str:
        doc = _inspect(pdf)
        digest = doc["sha256"]
        if re.fullmatch("[0-9a-f]{64}", pdf.stem) and pdf.stem != digest:
            raise HTTPException(409, "入库后 PDF 摘要发生变化")
        marker = self._reserve(request_key)
        name = digest + ".pdf"
        created = _request(
            "POST",
            "/v1/tasks",
            json={
                "tier": "standard",
                "ocr_mode": "auto",
                "output_formats": ["default"],
                "files": [
                    {"file_name": name, "bytes": doc["size_bytes"], "sha256sum": digest}
                ],
            },
        )
        task = _id(created["task_id"])
        (item,) = created["files"]
        _require(item["file_name"] == name)
        record = {
            k: doc[k]
            for k in (
                "sha256",
                "size_bytes",
                "page_count",
                "preflight_level",
                "recovery",
            )
        }
        record.update(task_id=task, file_id=_id(item["file_id"]))
        receipt = self._remember(marker, record, pdf)
        if item["status"] == "waiting-file" and item.get("upload"):
            self._upload(receipt, item["upload"])
        return task

    @_safe
    def recover(self, request_key: str) -> str | None:
        key = _hash(request_key)
        marker = self.receipts / (key + ".request")
        if not marker.is_file() or not (task := marker.read_text("ascii")):
            return None
        _require(self._receipt(task)["key"] == key)
        return task

    def _upload(self, receipt, upload):
        record = receipt["record"]
        task, file = record["task_id"], record["file_id"]
        path = f"/v1/tasks/{task}/uploads/{file}"
        headers = {"Content-Type": "application/octet-stream"}
        _require(
            upload["url"] == ORIGIN + path
            and httpx2.Headers(upload["headers"]) == httpx2.Headers(headers)
        )
        with Path(receipt["pdf"]).open("rb") as stream:
            data = stream.read(LIMIT + 1)
        _require(hashlib.sha256(data).hexdigest() == record["sha256"])
        marker = self.receipts / (_hash(task) + ".put")
        try:
            marker.touch(exist_ok=False)
        except FileExistsError:
            raise HTTPException(409, "上传结果未确认，请稍后恢复原任务") from None
        response = _request("PUT", path, headers=headers, content=data)
        _require(response["task_id"] == task and response["file_id"] == file)

    def _detail(self, remote_id):
        receipt = self._receipt(remote_id)
        record = receipt["record"]
        result = _request("GET", f"/v1/tasks/{remote_id}")
        (item,) = result["files"]
        _require(
            result["task_id"] == remote_id
            and result["output_formats"] == ["default"]
            and item["file_id"] == record["file_id"]
            and item["file_name"] == record["sha256"] + ".pdf"
            and item["bytes"] == record["size_bytes"]
        )
        return receipt, result["status"], item

    @_safe
    def poll(self, remote_id: str) -> RemoteState:
        receipt, status, item = self._detail(remote_id)
        stage = item["status"]
        if status == stage == "completed":
            return RemoteState(status="succeeded", progress=100, error=None)
        if status == stage == "canceled":
            return RemoteState(status="cancelled", progress=None, error=None)
        if status in {"failed", "partial"} or stage in {"failed", "canceled"}:
            return RemoteState(
                status="failed", progress=None, error="MinerU 未完整解析 PDF"
            )
        active = {"waiting-file", "pending", "running"}
        _require(status in active and stage in active | {"completed"})
        if stage == "waiting-file" and item.get("upload"):
            self._upload(receipt, item["upload"])
        return RemoteState(
            status="running" if "running" in (status, stage) else "queued",
            progress=None,
            error=None,
        )

    @_safe
    def cancel(self, remote_id: str) -> bool:
        record = self._receipt(remote_id)["record"]
        result = _request("POST", f"/v1/tasks/{remote_id}/cancel")
        (item,) = result["files"]
        return (
            result["task_id"] == remote_id
            and result["status"] == "canceled"
            and item["file_id"] == record["file_id"]
            and item["status"] == "canceled"
        )

    @_safe
    def collect(
        self, remote_id: str, document_id: str, staging: Path
    ) -> NormalizedResult:
        receipt, status, item = self._detail(remote_id)
        record = receipt["record"]
        _require(
            status == item["status"] == "completed"
            and record["sha256"] == document_id
            and re.fullmatch("[0-9a-f]{64}", document_id)
        )
        path = f"/v1/files/{record['file_id']}/content"
        _require(item["result_url"] == ORIGIN + path)
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=staging) as tmp:
            root = Path(tmp) / document_id
            root.mkdir()
            _request("GET", path, target=root / "result.zip")
            result = _finish(
                root, dict(record, parse_status="success"), Path(receipt["pdf"])
            )
            root.rename(staging / document_id)
            return result
