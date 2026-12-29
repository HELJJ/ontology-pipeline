"""Digest-scoped MinerU previews and transactional review selection."""

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import RLock
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from fastapi import HTTPException
from ledger import Ledger, State
from models import Block
from preparation import load_ready
from reading import Reading, ReadingBlock
from rebuild import normalize, ref
from samples import check, load_one, quarantine, roots
from upload import Activate, Candidate, NormalizedResult

_EVIDENCE_ERRORS = (
    OSError,
    ValueError,
    LookupError,
    TypeError,
    RuntimeError,
    BadZipFile,
    AttributeError,
    CompressionError,
    EOFError,
    ArithmeticError,
)

_SELECT = """
SELECT c.*, a.pages, a.pdf_path, a.name, p.status AS prep_status, p.error AS prep_error, r.result_sha256 IS NOT NULL AS active, h.state
FROM candidates c JOIN assets a USING(document_id)
LEFT JOIN preparations p USING(document_id, result_sha256)
LEFT JOIN active_results r USING(document_id, result_sha256)
LEFT JOIN heads h ON h.batch=c.document_id || ':' || c.result_sha256
"""


def _head(row):
    if row["state"] is None:
        return None
    state = State.model_validate_json(row["state"])
    check(state.summary.id == row["document_id"])
    check(state.summary.result_sha256 == row["result_sha256"])
    return state


def _read(row):
    try:
        doc = normalize(Path(row["archive_path"]))
        check(doc.document_sha256 == row["document_id"])
        check(doc.result_sha256 == row["result_sha256"])
        check(doc.page_count == row["pages"])
        return doc
    except _EVIDENCE_ERRORS as exc:
        quarantine("candidate", exc)
        raise HTTPException(409, "解析归档不可读或摘要不一致") from None


def _candidate(row, doc, sample, *, activating=False):
    active = activating or bool(row["active"])
    state = _head(row)
    summary = state.summary if state else sample[0] if sample else None
    # A persisted overlay alone cannot establish the availability of M5–M7.
    evidence = summary if sample else None
    gate = evidence.gate.model_copy(deep=True) if evidence else None
    if gate:
        for purpose in (gate.terms, gate.rag, gate.cq):
            if (
                not active
                or doc is None
                or evidence.quality == "FAILED"
                or evidence.version != evidence.gate_version
                or purpose.decision != "pass"
            ):
                purpose.released = []
    waiver = (
        evidence.waiver
        if (
            active
            and doc is not None
            and evidence
            and evidence.waiver is not None
            and evidence.version
            == evidence.gate_version
            == evidence.waiver.version
            == evidence.waiver.gate_version
            and evidence.waiver.result_sha256 == evidence.result_sha256
        )
        else None
    )
    return Candidate(
        result=NormalizedResult(
            document_id=row["document_id"],
            result_sha256=row["result_sha256"],
            engine="mineru",
            pages=row["pages"],
            blocks=sum(len(p.blocks) for p in doc.pages) if doc else 0,
            readable=doc is not None,
            error=None if doc else "解析归档不可读或摘要不一致",
        ),
        preparation=(
            {"status": "failed", "error": "质检证据不可用，请检查归档后重试"}
            if row["prep_status"] == "ready" and not sample
            else {"status": row["prep_status"], "error": row["prep_error"]}
            if row["prep_status"]
            else None
        ),
        task_id=row["task_id"],
        created_at=datetime.fromisoformat(row["created_at"]).replace(
            tzinfo=timezone.utc
        ),
        active=active,
        version=summary.version if summary else 0,
        review=summary.review if summary else None,
        quality=evidence.quality if evidence else None,
        gate_version=evidence.gate_version if evidence else None,
        gate=gate,
        waiver=waiver,
    )


def _entry(block, overlay):
    path = ref(block.evidence)
    original = Block(
        id=path,
        source="mineru",
        path=path,
        middle_path=path,
        type=block.type,
        content=block.content,
        level=block.level,
        bbox=block.evidence.bbox,
    )
    revised = original.model_copy(
        update={k: v for k, v in overlay.get(path, {}).items() if k != "structure"}
    )
    return ReadingBlock(
        original=original,
        revised=revised if revised != original else None,
        captions=[x.content for x in block.captions],
        footnotes=[x.content for x in block.footnotes],
        image=bool(block.image_source and block.image_source.endswith(".webp")),
    )


class VersionStore:
    def __init__(self, ledger: Ledger, storage: Path, reviews: dict):
        self.ledger = ledger
        self.storage = storage
        self.reviews = reviews
        self.registered = reviews.copy()
        # Shared with the API when taking an active review snapshot.
        self.lock = RLock()

    def _rows(self, key=None, digest=None):
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.row_factory = sqlite3.Row
            if key is None:
                return db.execute(
                    _SELECT + " WHERE r.document_id IS NOT NULL"
                ).fetchall()
            sql = _SELECT + " WHERE c.document_id=?"
            if digest is not None:
                row = db.execute(
                    sql + " AND c.result_sha256=?", (key, digest)
                ).fetchone()
                if row is None:
                    raise HTTPException(404, "此文档没有该解析结果")
                return row
            if not db.execute(
                "SELECT 1 FROM assets WHERE document_id=?", (key,)
            ).fetchone():
                raise HTTPException(404, "文档不存在")
            return db.execute(sql + " ORDER BY c.rowid DESC", (key,)).fetchall()

    def _sample(self, row):
        import logging

        from storage_bridge import checked_sample

        from src.storage.runtime import mode

        sample = self._operational_sample(row)
        if sample is None:
            return None
        try:
            return checked_sample(row, sample)
        except _EVIDENCE_ERRORS as exc:
            logging.getLogger(__name__).error(
                "%s isolated new archive document=%s result=%s error=%s",
                mode(),
                row["document_id"],
                row["result_sha256"],
                exc,
            )
            if mode() == "dual_verify":
                return sample
            return None

    def _operational_sample(self, row):
        key, digest = row["document_id"], row["result_sha256"]
        pdf = Path(row["pdf_path"])
        archive = Path(row["archive_path"])
        if row["prep_status"]:
            if row["prep_status"] != "ready":
                return None
            try:
                return load_ready(self.ledger, row)
            except _EVIDENCE_ERRORS as exc:
                quarantine("prepared evidence", exc)
                with self.lock, self.ledger.transaction() as db:
                    db.execute(
                        """UPDATE preparations SET status='failed',error='质检证据校验失败，请检查归档后重试'
                                  WHERE document_id=? AND result_sha256=? AND status='ready'""",
                        (key, digest),
                    )
                    current = self.reviews.get(key)
                    if current and current[0].result_sha256 == digest:
                        self.reviews.pop(key)
                return None
        # Identical ZIPs may be registered from several trial roots. Only one
        # of those roots may contain the complete review evidence.
        locations = [archive.parent.parent] if archive.parent.name == "m3" else []
        for root in dict.fromkeys([*locations, *roots()]):
            if not (root / "v2/m7" / key / "quality_report.json").is_file():
                continue
            try:
                sample = load_one(root, None, pdf, key, "v2")
                if sample[0].result_sha256 != digest:
                    continue
                registered = self.registered.get(key)
                if registered and registered[0] == sample[0] and registered[1] == pdf:
                    return registered
                return sample
            except _EVIDENCE_ERRORS as exc:
                quarantine("review evidence", exc)
        return None

    def restore(self) -> None:
        with self.lock:
            restored = {}
            for row in self._rows():
                try:
                    _read(row)
                    _head(row)
                    if sample := self._sample(row):
                        restored[row["document_id"]] = sample
                except (HTTPException, *_EVIDENCE_ERRORS) as exc:
                    quarantine("review restore " + row["document_id"], exc)
            self.reviews.clear()
            self.reviews.update(
                {k: restored.pop(k) for k in self.registered if k in restored}
            )
            self.reviews.update(restored)

    def candidates(self, document_id: str) -> list[Candidate]:
        items = []
        for row in self._rows(document_id):
            try:
                doc = _read(row)
            except HTTPException:
                doc = None
            items.append(_candidate(row, doc, self._sample(row)))
        return items

    def activate(self, document_id: str, body: Activate) -> Candidate:
        digest = body.result_sha256
        row = self._rows(document_id, digest)
        doc = _read(row)
        with self.lock:
            row = self._rows(document_id, digest)
            sample = self._sample(row)
            if sample is None and row["prep_status"] in ("ready", None):
                from src.storage.runtime import mode

                if mode() == "v2":
                    raise HTTPException(409, "review evidence unavailable")
            with self.ledger.transaction() as db:
                db.row_factory = sqlite3.Row
                self.ledger.require_operator(db, document_id, body.actor)
                old = db.execute(
                    _SELECT + " WHERE r.document_id=?", (document_id,)
                ).fetchone()
                base = old["result_sha256"] if old else None
                head = _head(old) if old else None
                version = head.summary.version if head else 0
                if (base, version) != (body.base_result_sha256, body.base_version):
                    raise HTTPException(
                        409, "当前结果或审核修订已变更，请刷新后重新确认"
                    )
                if digest == base:
                    raise HTTPException(409, "该结果已是当前版本")
                target = db.execute(
                    _SELECT + " WHERE c.document_id=? AND c.result_sha256=?",
                    (document_id, digest),
                ).fetchone()
                result = _candidate(target, doc, sample, activating=True)
                db.execute(
                    """INSERT INTO active_results VALUES (?,?)
                       ON CONFLICT(document_id) DO UPDATE SET result_sha256=excluded.result_sha256""",
                    (document_id, digest),
                )
                db.execute(
                    """INSERT INTO activations
                       (document_id,result_sha256,base_result_sha256,base_version,actor,reason)
                       VALUES (?,?,?,?,?,?)""",
                    (document_id, digest, base, version, body.actor, body.reason),
                )
            if sample:
                self.reviews[document_id] = sample
            else:
                self.reviews.pop(document_id, None)
            return result

    def preview(self, document_id: str, result_sha256: str) -> Reading:
        row = self._rows(document_id, result_sha256)
        doc = _read(row)
        state = _head(row)
        overlay = state.overlay if state else {}
        return Reading(
            version=state.summary.version if state else 0,
            pages=[[_entry(b, overlay) for b in p.blocks] for p in doc.pages],
        )

    def image(
        self, document_id: str, result_sha256: str, physical_page: int, block_index: int
    ) -> bytes:
        row = self._rows(document_id, result_sha256)
        doc = _read(row)
        if 1 <= physical_page <= len(doc.pages):
            blocks = doc.pages[physical_page - 1].blocks
            if 0 <= block_index < len(blocks):
                name = blocks[block_index].image_source
                if name and name.endswith(".webp"):
                    try:
                        data = (Path(row["archive_path"]) / "result.zip").read_bytes()
                        check(sha256(data).hexdigest() == result_sha256)
                        with ZipFile(BytesIO(data)) as archive:
                            return archive.read(name)
                    except _EVIDENCE_ERRORS as exc:
                        quarantine("illustration", exc)
                        raise HTTPException(409, "解析图片不可读") from None
        raise HTTPException(404, "此块没有解析图片")
