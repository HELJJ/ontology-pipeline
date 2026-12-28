"""Single-process MinerU queue. SQLite persists work, revisions fence stale workers."""

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Condition, Event, Thread
from uuid import uuid4

from fastapi import HTTPException

from ledger import Ledger
from rebuild import normalize
from upload import (
    Assets,
    Attempt,
    NormalizedResult,
    Parser,
    ParseRequest,
    ParseTask,
    RouteDecision,
    Status,
    TaskAction,
    TaskList,
)

# Use the API server's configured INFO handler without installing global handlers.
log = logging.getLogger("uvicorn.error.parse_scheduler")
TERMINAL = {"succeeded", "failed", "cancelled"}
UNKNOWN = "提交结果未确认，请恢复原尝试"
DISCONNECTED = "远端状态未确认，请恢复原尝试"
CANCEL_PENDING = "取消未确认，请恢复原尝试以继续取消"
UNRESOLVED = {UNKNOWN, DISCONNECTED, CANCEL_PENDING}
NO_PDF = "无法读取原件"


def _unresolved(task):
    # Fail closed even if older releases used different error wording for
    # missing receipts. A known pre-submit failure alone permits retry.
    return task.error in UNRESOLVED or (
        task.status == "failed"
        and bool(task.attempts)
        and not task.attempts[-1].remote_id
        and task.error != NO_PDF
    )


def _now():
    return datetime.now(timezone.utc).isoformat()


def _task(db, key):
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT * FROM parse_tasks WHERE id=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, "解析任务不存在")
    attempts = []
    for item in db.execute(
        "SELECT * FROM attempts WHERE task_id=? ORDER BY number", (key,)
    ).fetchall():
        data = dict(item)
        del data["task_id"]
        for field in ("started_at", "finished_at"):
            if data[field]:
                data[field] = datetime.fromisoformat(data[field])
        attempts.append(Attempt(**data))
    data = dict(row)
    data["route"] = RouteDecision.model_validate_json(data["route"])
    for field in ("created_at", "updated_at"):
        data[field] = datetime.fromisoformat(data[field])
    return ParseTask(**data, attempts=attempts)


def _change(
    db,
    task,
    status,
    *,
    new=False,
    error=None,
    remote_id=None,
    progress=None,
    digest=None,
):
    """Caller holds BEGIN IMMEDIATE and has checked the revision."""
    now = _now()
    db.execute(
        """UPDATE parse_tasks SET status=?,updated_at=?,revision=revision+1,
           error=?,result_sha256=? WHERE id=?""",
        (status, now, error, digest, task.id),
    )
    number = len(task.attempts)
    if new:
        number += 1
        db.execute(
            """INSERT INTO attempts(task_id,number,status,request_key,started_at)
               VALUES(?,?,?,?,?)""",
            (task.id, number, status, uuid4().hex, now),
        )
    elif number:
        db.execute(
            """UPDATE attempts SET status=?,error=?,finished_at=?,
               remote_id=coalesce(?,remote_id),progress=coalesce(?,progress)
               WHERE task_id=? AND number=?""",
            (
                status,
                error,
                now if status in TERMINAL else None,
                remote_id,
                progress,
                task.id,
                number,
            ),
        )
    log.info(
        "parse task=%s attempt=%d revision=%d stage=%s progress=%s error=%s",
        task.id,
        number,
        task.revision + 1,
        status,
        progress,
        error,
    )
    return _task(db, task.id)


class ParseScheduler:
    # Fixed worker slots cover submit through collect, including remote queue time.
    concurrency = 1
    poll_interval = 2.0

    def __init__(self, ledger: Ledger, storage: Path, assets: Assets, engine: Parser):
        self.ledger = ledger
        self.storage = Path(storage).resolve()
        # Two full digests plus raw image names exceed legacy MAX_PATH.
        if self.storage.drive.endswith(":") and not str(self.storage).startswith(
            "\\\\?\\"
        ):
            self.storage = Path("\\\\?\\" + str(self.storage))
        self.assets = assets
        self.engine = engine
        self._condition = Condition()
        self._stop = Event()
        self._threads = []
        self._leased = set()
        self.on_publish = None

    def get(self, task_id: str) -> ParseTask:
        with self.ledger.transaction() as db:
            return _task(db, task_id)

    def search(
        self,
        document_id: str | None,
        batch_id: str | None,
        status: Status | None,
        offset: int,
        limit: int,
    ) -> TaskList:
        filters = {"document_id": document_id, "batch_id": batch_id, "status": status}
        params = {k: v for k, v in filters.items() if v is not None}
        clause = " AND ".join(f"{k}=:{k}" for k in params) or "1"
        with self.ledger.transaction() as db:
            total = db.execute(
                f"SELECT count(*) FROM parse_tasks WHERE {clause}", params
            ).fetchone()[0]
            rows = db.execute(
                f"""SELECT id FROM parse_tasks WHERE {clause}
                               ORDER BY rowid DESC LIMIT :limit OFFSET :offset""",
                dict(params, limit=limit, offset=offset),
            ).fetchall()
            return TaskList(total=total, items=[_task(db, key) for (key,) in rows])

    def create(self, body: ParseRequest) -> ParseTask:
        pdf = self.assets.pdf(body.document_id)
        route = self.engine.decide(pdf, body)
        return self._enqueue(body, route)

    def _enqueue(self, body, route):
        doc, batch = body.document_id, body.batch_id
        with self.ledger.transaction() as db:
            if batch is not None:
                if not db.execute(
                    "SELECT 1 FROM batches WHERE id=?", (batch,)
                ).fetchone():
                    raise HTTPException(404, "批次不存在")
                if not db.execute(
                    """SELECT 1 FROM batch_items WHERE batch_id=? AND document_id=?
                                   AND disposition IN ('created','duplicate')""",
                    (batch, doc),
                ).fetchone():
                    raise HTTPException(422, "文档不属于该批次")
            # Same batch + document is an idempotency key, including terminal rows.
            # Without a batch an explicit request may reparse a finished document.
            row = db.execute(
                """SELECT id FROM parse_tasks WHERE document_id=?
                              ORDER BY rowid DESC LIMIT 1""",
                (doc,),
            ).fetchone()
            if row:
                last = _task(db, row[0])
                if last.status not in TERMINAL or _unresolved(last):
                    return last
            if batch is not None:
                row = db.execute(
                    "SELECT id FROM parse_tasks WHERE document_id=? AND batch_id=?",
                    (doc, batch),
                ).fetchone()
                if row:
                    return _task(db, row[0])
            key, now = uuid4().hex, _now()
            db.execute(
                """INSERT INTO parse_tasks(id,document_id,batch_id,status,route,created_at,updated_at)
                       VALUES(?,?,?,'queued',?,?,?)""",
                (key, doc, batch, route.model_dump_json(), now, now),
            )
            task = _task(db, key)
        log.info("parse task=%s stage=queued", key)
        self._wake()
        return task

    def act(self, task_id: str, body: TaskAction) -> ParseTask:
        with self.ledger.transaction() as db:
            task = _task(db, task_id)
            latest = db.execute(
                "SELECT id FROM parse_tasks WHERE document_id=? ORDER BY rowid DESC LIMIT 1",
                (task.document_id,),
            ).fetchone()[0]
            if task.revision != body.revision or latest != task_id:
                raise HTTPException(409, "任务已更新，请刷新")
            if body.action == "cancel" and task.status not in TERMINAL | {"cancelling"}:
                status = "cancelled" if task.status == "queued" else "cancelling"
            elif (
                body.action == "retry"
                and task.status in {"failed", "cancelled"}
                and not _unresolved(task)
            ):
                status = "queued"
            elif (
                body.action == "recover"
                and task.status == "failed"
                and task.attempts
                and task.error != NO_PDF
            ):
                status = "cancelling" if task.error == CANCEL_PENDING else "recovering"
            else:
                raise HTTPException(409, "当前状态不允许该操作")
            result = _change(db, task, status, new=body.action == "retry")
        self._wake()
        return result

    def _wake(self):
        with self._condition:
            self._condition.notify_all()

    def recover(self) -> None:
        with self._condition:
            if self._threads or self._stop.is_set():
                return
            with self.ledger.transaction() as db:
                rows = db.execute("""SELECT id FROM parse_tasks WHERE status IN
                                  ('submitting','running','recovering','cancelling')""").fetchall()
                for (key,) in rows:
                    task = _task(db, key)
                    _change(
                        db,
                        task,
                        "cancelling" if task.status == "cancelling" else "recovering",
                    )
            for i in range(self.concurrency):
                thread = Thread(target=self._worker, name=f"parse-{i}", daemon=True)
                thread.start()
                self._threads.append(thread)

    def close(self) -> None:
        self._stop.set()
        self._wake()
        for thread in self._threads:
            thread.join()

    def _claim(self):
        # Called under the condition lock. On restart every nonqueued lease is
        # reclaimed by lookup/poll only, even if submit never returned an ID.
        with self.ledger.transaction() as db:
            rows = db.execute("""SELECT id FROM parse_tasks WHERE status NOT IN
                              ('succeeded','failed','cancelled')
                              ORDER BY status='queued',updated_at,rowid""")
            key = next((key for (key,) in rows if key not in self._leased), None)
            if not key:
                return None
            task = _task(db, key)
            if task.status == "queued":
                task = _change(db, task, "submitting", new=not task.attempts)
            elif task.status == "submitting":
                # An exception may release a slot before the receipt commits.
                task = _change(db, task, "recovering")
        self._leased.add(key)
        return task

    def _worker(self):
        while not self._stop.is_set():
            task = None
            try:
                with self._condition:
                    if self._stop.is_set():
                        return
                    task = self._claim()
                    if not task:
                        self._condition.wait(timeout=10)
                        continue
                self._run(task)
            except Exception:  # noqa: BLE001 - keep other queue slots available
                # DB failures relinquish the lease. A persisted submitting row
                # must never pass through submit again.
                log.error("parse worker interrupted task=%s", task.id if task else None)
                self._stop.wait(self.poll_interval)
            finally:
                if task:
                    with self._condition:
                        self._leased.discard(task.id)
                        self._condition.notify_all()

    def _advance(self, lease, status, **fields):
        with self.ledger.transaction() as db:
            current = _task(db, lease.id)
            if current.revision != lease.revision:
                # Cancellation can race the receipt. Save the ID without
                # overwriting the cancellation or touching a newer attempt.
                if (
                    fields.get("remote_id")
                    and current.status == "cancelling"
                    and current.attempts[-1].request_key
                    == lease.attempts[-1].request_key
                    and not current.attempts[-1].remote_id
                ):
                    _change(db, current, "cancelling", remote_id=fields["remote_id"])
                return None
            return _change(db, current, status, **fields)

    def _ready(self, task, pdf):
        with self.ledger.transaction() as db:
            current = _task(db, task.id)
            if current.revision != task.revision:
                if (
                    current.status == "cancelling"
                    and current.revision == task.revision + 1
                ):
                    _change(db, current, "cancelled")
                return False
            if not pdf:
                _change(db, current, "failed", error=NO_PDF)
                return False
            if self._stop.is_set():
                _change(db, current, "queued")
                return False
            return True

    def _run(self, task):
        attempt = task.attempts[-1]
        remote = attempt.remote_id
        cancelling = task.status == "cancelling"
        if not remote:
            if task.status == "submitting":
                try:
                    pdf = self.assets.pdf(task.document_id)
                except (OSError, HTTPException):
                    pdf = None
                if not self._ready(task, pdf):
                    return
                try:
                    remote = self.engine.submit(pdf, attempt.request_key)
                except Exception:  # noqa: BLE001 - any submit exception is ambiguous
                    task = self._advance(task, "recovering")
                    if not task:
                        return
            if not remote:
                try:
                    remote = self.engine.recover(attempt.request_key)
                except Exception:  # noqa: BLE001 - adapter errors may include secrets
                    remote = None
            if not remote:
                self._advance(
                    task, "failed", error=CANCEL_PENDING if cancelling else UNKNOWN
                )
                return
        if task.status != "running" and (not cancelling or not attempt.remote_id):
            task = self._advance(
                task, "cancelling" if cancelling else "running", remote_id=remote
            )
            if not task:
                return
        if cancelling:
            try:
                confirmed = self.engine.cancel(remote)
            except Exception:  # noqa: BLE001 - poll for confirmation after any error
                confirmed = False
            if confirmed:
                self._advance(task, "cancelled")
                return

        while not self._stop.is_set():
            if self.get(task.id).revision != task.revision:
                return
            try:
                state = self.engine.poll(remote)
            except Exception:  # noqa: BLE001 - preserve ID on any adapter failure
                self._advance(
                    task, "failed", error=CANCEL_PENDING if cancelling else DISCONNECTED
                )
                return
            if state.status == "cancelled":
                self._advance(task, "cancelled")
                return
            if state.status == "failed":
                self._advance(task, "failed", error="远端解析失败")
                return
            if state.status == "succeeded":
                if cancelling:
                    self._advance(task, "cancelled", error="远端已完成，本地已取消发布")
                else:
                    self._collect(task, remote)
                return
            if (
                state.progress is not None
                and task.attempts[-1].progress != state.progress
            ):
                task = self._advance(task, task.status, progress=state.progress)
                if not task:
                    return
            self._stop.wait(self.poll_interval)

    def _collect(self, task, remote):
        log.info("parse task=%s stage=collect", task.id)
        try:
            self.storage.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=self.storage, prefix="parse-") as directory:
                staging = Path(directory)
                result = self.engine.collect(remote, task.document_id, staging)
                self._publish(task, result, staging)
        except Exception:  # noqa: BLE001 - isolate corrupt archives and adapter errors
            self._advance(task, "failed", error="结果收集、校验或入库失败")

    def _publish(self, lease: ParseTask, result: NormalizedResult, staging: Path):
        doc, digest = lease.document_id, result.result_sha256
        if result.document_id != doc or not result.readable or result.error:
            raise ValueError("解析结果不可读")
        source = staging / doc
        target = self.storage / "results" / digest / doc
        with self.ledger.transaction() as db:
            existing = db.execute(
                "SELECT archive_path FROM candidates WHERE document_id=? AND result_sha256=?",
                (doc, digest),
            ).fetchone()
        archive = Path(existing[0]) if existing else target
        reuse = bool(existing) or target.exists()
        # Verify both orphaned directories and fresh material outside SQLite.
        log.info("parse task=%s stage=verify reuse=%s", lease.id, reuse)
        verified = normalize(archive if reuse else source)
        if (
            verified.document_sha256 != doc
            or verified.result_sha256 != digest
            or verified.page_count != result.pages
        ):
            raise ValueError("归档校验失败")
        if not reuse:
            target.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger.transaction() as db:
            current = _task(db, lease.id)
            if (
                current.status != "running"
                or current.revision != lease.revision
                or current.attempts[-1].request_key != lease.attempts[-1].request_key
            ):
                return
            if (
                not reuse
                and not db.execute(
                    "SELECT 1 FROM candidates WHERE document_id=? AND result_sha256=?",
                    (doc, digest),
                ).fetchone()
            ):
                source.rename(target)
            self.ledger.add_candidate(db, doc, digest, archive, lease.id)
            _change(db, current, "succeeded", digest=digest, progress=100)
        if self.on_publish:
            self.on_publish()
