"""One local ledger is one visibility and deduplication scope."""

import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from threading import Lock
from uuid import uuid4

import pymupdf
from fastapi import HTTPException, UploadFile
from ledger import Ledger
from reading import _render_lock
from stream_hash import file_digest
from upload import Asset, AssetList, Batch, BatchItem

MAX_FILES = 50
MAX_BATCH_BYTES = 512 << 20
MAX_FILE_BYTES = 200 << 20
MAX_PAGES = 1000
RESERVE_BYTES = 256 << 20

# Serialise disk admission and MuPDF access across concurrent upload requests.
_upload_lock = Lock()
_SELECT = """
    SELECT a.document_id, a.name, a.byte_size, a.pages, a.origin, a.created_at,
           r.result_sha256 AS active_result_sha256
    FROM assets a LEFT JOIN active_results r USING(document_id)
"""


@dataclass(frozen=True)
class _Staged:
    path: Path
    digest: str
    size: int
    pages: int


class _Rejected(Exception):
    pass


def _stage(upload: UploadFile, path: Path, size: int) -> _Staged:
    if size > MAX_FILE_BYTES:
        raise _Rejected("超过单文件大小限制")
    if shutil.disk_usage(path.parent).free < size + RESERVE_BYTES:
        raise _Rejected("原件存储空间不足")
    source = upload.file
    source.seek(0)
    if source.read(5) != b"%PDF-":
        raise _Rejected("无效的 PDF 文件头")
    source.seek(0)
    digest = sha256()
    with path.open("xb") as out:
        remaining = size
        while remaining:
            chunk = source.read(min(remaining, 1 << 20))
            if not chunk:
                raise _Rejected("文件传输不完整")
            digest.update(chunk)
            out.write(chunk)
            remaining -= len(chunk)
        out.flush()
        os.fsync(out.fileno())

    try:
        with _render_lock, pymupdf.open(path) as doc:
            if not doc.is_pdf or doc.needs_pass or doc.is_repaired:
                raise _Rejected("PDF 损坏或受密码保护")
            if not doc.permissions & pymupdf.PDF_PERM_COPY:
                raise _Rejected("PDF 限制内容提取")
            pages = doc.page_count
            if not 1 <= pages <= MAX_PAGES:
                raise _Rejected("PDF 页数超出允许范围")
            for index in range(pages):
                doc.load_page(index)
    except (
        RuntimeError,
        ValueError,
        IndexError,
        OverflowError,
        OSError,
        pymupdf.mupdf.FzErrorBase,
    ):
        # MuPDF errors may contain the local staging path.
        raise _Rejected("无法读取 PDF") from None
    return _Staged(path, digest.hexdigest(), size, pages)


def _asset(row: sqlite3.Row) -> Asset:
    values = dict(row)
    values["created_at"] = datetime.fromisoformat(row["created_at"]).replace(
        tzinfo=timezone.utc
    )
    return Asset(**values)


class AssetStore:
    def __init__(self, ledger: Ledger, storage: Path):
        self.ledger = ledger
        self.directory = Path(storage).resolve() / "pdf"

    def upload(self, files: list[UploadFile]) -> Batch:
        if not files:
            raise HTTPException(422, "请选择 PDF")
        if len(files) > MAX_FILES:
            raise HTTPException(413, "超过批次文件数量限制")
        # Multipart streams are seekable. Count actual bytes, including duplicates.
        sizes = []
        for upload in files:
            try:
                sizes.append(upload.file.seek(0, os.SEEK_END))
            except (OSError, ValueError):
                sizes.append(None)
        if sum(n for n in sizes if n is not None) > MAX_BATCH_BYTES:
            raise HTTPException(413, "超过批次大小限制")

        with _upload_lock:
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                if self.directory.resolve() != self.directory:
                    raise HTTPException(409, "原件存储目录异常")
                with TemporaryDirectory(dir=self.directory) as temp:
                    prepared = []
                    for i, (upload, size) in enumerate(zip(files, sizes)):
                        name = PureWindowsPath(upload.filename or "").name
                        path = Path(temp) / f"{i}.pdf"
                        try:
                            if not name.lower().endswith(".pdf"):
                                raise _Rejected("仅支持 PDF 文件")
                            if size is None:
                                raise _Rejected("无法读取上传文件")
                            staged = _stage(upload, path, size)
                            self._check_orphan(staged)
                            prepared.append((name, staged, None))
                        except (_Rejected, OSError) as exc:
                            path.unlink(missing_ok=True)
                            error = (
                                str(exc)
                                if isinstance(exc, _Rejected)
                                else "原件读写失败"
                            )
                            prepared.append((name, None, error))
                    return self._publish(prepared)
            except OSError:
                raise HTTPException(409, "原件存储不可用") from None

    def _check_orphan(self, staged: _Staged):
        # A crash after rename but before SQLite commit can leave a complete PDF.
        target = self.directory / f"{staged.digest}.pdf"
        if target.is_symlink():
            raise _Rejected("原件路径异常")
        if target.exists():
            with target.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != staged.digest:
                    raise _Rejected("已存原件校验失败")

    def _publish(self, prepared):
        batch_id = uuid4().hex
        with self.ledger.transaction() as db:
            db.execute("INSERT INTO batches(id) VALUES(?)", (batch_id,))
            for position, (name, staged, error) in enumerate(prepared):
                key = None
                disposition = "rejected"
                if staged:
                    target = self.directory / f"{staged.digest}.pdf"
                    if db.execute(
                        "SELECT 1 FROM assets WHERE document_id=?", (staged.digest,)
                    ).fetchone():
                        key = staged.digest
                        disposition = "duplicate"
                    else:
                        try:
                            from src.storage.runtime import mode

                            if mode() == "v2":
                                from src.storage.intake import stage
                                from src.storage.store import JsonlBackend

                                _, target = stage(JsonlBackend(), staged.path, name)
                            elif not target.exists():
                                staged.path.replace(target)
                        except ValueError as exc:
                            raise HTTPException(409, "原件或目录校验失败") from exc
                        except OSError:
                            error = "无法保存原件"
                        else:
                            key = staged.digest
                            disposition = "created"
                            db.execute(
                                """INSERT INTO assets(document_id,name,pdf_path,byte_size,pages,origin)
                                   VALUES(?,?,?,?,?,'upload')""",
                                (key, name, str(target), staged.size, staged.pages),
                            )
                db.execute(
                    "INSERT INTO batch_items(batch_id,position,name,document_id,disposition,error) VALUES(?,?,?,?,?,?)",
                    (batch_id, position, name, key, disposition, error),
                )
        return self.batch(batch_id)

    def batch(self, batch_id: str) -> Batch:
        with closing(sqlite3.connect(self.ledger.path)) as db:
            row = db.execute(
                "SELECT created_at FROM batches WHERE id=?", (batch_id,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "批次不存在")
            db.row_factory = sqlite3.Row
            items = db.execute(
                """SELECT position,name,document_id,disposition,error FROM batch_items
                   WHERE batch_id=? ORDER BY position""",
                (batch_id,),
            ).fetchall()
            return Batch(
                id=batch_id,
                created_at=datetime.fromisoformat(row[0]).replace(tzinfo=timezone.utc),
                items=[BatchItem(**item) for item in items],
            )

    def search(self, q: str, offset: int, limit: int) -> AssetList:
        where = " WHERE instr(lower(a.name),lower(?)) OR instr(a.document_id,lower(?))"
        args = (q.strip(), q.strip())
        with self.ledger.list_reader() as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            total = db.execute(
                "SELECT count(*) FROM assets a" + where, args
            ).fetchone()[0]
            rows = db.execute(
                _SELECT
                + where
                + " ORDER BY a.created_at DESC,a.rowid DESC LIMIT ? OFFSET ?",
                (*args, limit, min(offset, total)),
            ).fetchall()
        return AssetList(total=total, items=[_asset(row) for row in rows])

    def get(self, document_id: str) -> Asset:
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                _SELECT + " WHERE a.document_id=?", (document_id,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "文档不存在")
            return _asset(row)

    def pdf(self, document_id: str) -> Path:
        with closing(sqlite3.connect(self.ledger.path)) as db:
            row = db.execute(
                "SELECT pdf_path,origin FROM assets WHERE document_id=?", (document_id,)
            ).fetchone()
        if not row:
            raise HTTPException(404, "文档不存在")
        path = Path(row[0])
        try:
            if (
                row[1] == "upload"
                and path.resolve() != self.directory / f"{document_id}.pdf"
            ):
                # A read-mode change must not change the identity or location
                # of a previously accepted upload. Never trust arbitrary DB paths.
                from src.storage.cutover import ledger_path
                from src.storage.fs_utils import DATA, ROOT
                from src.storage.store import JsonlBackend

                incoming = ROOT / "incoming" / document_id / "original.pdf"
                if (
                    self.ledger.path.resolve() != ledger_path(DATA)
                    or path.resolve() != path
                ):
                    raise HTTPException(409, "unexpected asset path")
                if path != incoming:
                    backend = JsonlBackend()
                    key = backend.resolve_doc_id(source_sha256=document_id)
                    if not key or path != backend.get_original_path(key, document_id):
                        raise HTTPException(409, "unexpected asset path")
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != document_id:
                    raise HTTPException(409, "原件校验失败")
        except ValueError:
            raise HTTPException(409, "asset evidence mismatch") from None
        except OSError:
            raise HTTPException(404, "原件不可用") from None
        return path
