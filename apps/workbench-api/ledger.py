"""Local SQLite ledger. Only short compare-and-publish transactions hold a writer lock."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel

from models import Event, Gate, Issue, Job, Patch, Revision, Summary, Transition
from rebuild import normalize, rebuild
from samples import quarantine, report_issues, sources


class State(BaseModel):
    summary: Summary
    overlay: dict[str, dict] = {}
    issues: list[Issue]
    printed: list[str | None] = []

    def page(self, baseline):
        page = baseline.model_copy(deep=True)
        page.version = self.summary.version
        if self.printed:
            page.printed = self.printed[page.page_idx]
        for block in page.blocks:
            for field, value in self.overlay.get(block.id, {}).items():
                setattr(block, field, value)
        return page

    def apply(self, sample, patch):
        blocks = {
            b.id: b for page in sample[2] for b in page.blocks if b.source == "mineru"
        }
        before = []
        seen = set()
        for edit in patch.edits:
            key, field = edit.block_id, edit.field
            if key not in blocks or (key, field) in seen:
                raise HTTPException(422, "块不存在或同一字段重复修改")
            seen.add((key, field))
            fields = self.overlay.setdefault(key, {})
            old = fields.get(field, getattr(blocks[key], field))
            before.append(edit.model_copy(update={"value": old}))
            fields[field] = edit.value
        self.summary.review = "in_review"
        return before


def batch(sample):
    s = sample[0]
    return s.id + ":" + s.result_sha256


class Ledger:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 2:
                raise RuntimeError("Unsupported workbench database version")
            for migration in ("migration.sql", "preparation.sql")[version:]:
                sql = Path(__file__).with_name(migration).read_text(encoding="utf8")
                statement = ""
                for line in sql.splitlines(True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        db.execute(statement)
                        statement = ""
                if statement.strip():
                    raise RuntimeError("Incomplete migration")

    def register(self, samples):
        # Normalization is independent of M5–M7 and runs outside the writer lock.
        reviews = {}
        for root, key, pdf in sources():
            archive = root / "m3" / key
            try:
                result = normalize(archive)
                size = pdf.stat().st_size
            except Exception as exc:  # noqa: BLE001 - skip only this archive
                quarantine("registration", exc)
                continue
            args = key, result.result_sha256
            with self.transaction() as db:
                db.execute(
                    "INSERT OR IGNORE INTO assets(document_id,name,pdf_path,byte_size,pages,origin) VALUES(?,?,?,?,?,'trial')",
                    (key, pdf.name, str(pdf), size, result.page_count),
                )
                self.add_candidate(db, key, result.result_sha256, archive)
                if (
                    key in samples
                    and samples[key][0].result_sha256 == result.result_sha256
                ):
                    db.execute("INSERT OR IGNORE INTO active_results VALUES(?,?)", args)
                    if self.active(db, samples[key]):
                        reviews[key] = samples[key]
        return {key: reviews[key] for key in samples if key in reviews}

    @staticmethod
    def add_candidate(db, document_id, result_sha256, archive, task_id=None):
        """Append a verified, already materialized M3 directory in the caller's transaction."""
        args = document_id, result_sha256
        if db.execute(
            "SELECT 1 FROM candidates WHERE document_id=? AND result_sha256=?",
            args,
        ).fetchone():
            return False
        db.execute(
            "INSERT INTO candidates(document_id,result_sha256,archive_path,task_id) VALUES(?,?,?,?)",
            (*args, str(archive), task_id),
        )
        if task_id:
            db.execute(
                "INSERT INTO preparations(document_id,result_sha256) VALUES(?,?)", args
            )
        return True

    @staticmethod
    def active(db, sample):
        row = db.execute(
            "SELECT result_sha256 FROM active_results WHERE document_id=?",
            (sample[0].id,),
        ).fetchone()
        return row is not None and row[0] == sample[0].result_sha256

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def state(self, sample, db=None):
        if db is None:
            with closing(sqlite3.connect(self.path)) as reader:
                return self.state(sample, reader)
        row = db.execute(
            "SELECT state FROM heads WHERE batch=?", (batch(sample),)
        ).fetchone()
        if row:
            return State.model_validate_json(row[0])
        return State(summary=sample[0].model_copy(deep=True), issues=sample[3])

    def save(self, db, sample, state):
        db.execute(
            "INSERT OR REPLACE INTO heads VALUES (?,?)",
            (batch(sample), state.model_dump_json()),
        )

    def audit(self, sample):
        with closing(sqlite3.connect(self.path)) as db:
            return [
                Event.model_validate_json(row[0])
                for row in db.execute(
                    "SELECT event FROM events WHERE batch=? ORDER BY seq",
                    (batch(sample),),
                )
            ]

    def submit(self, sample, command):
        with self.transaction() as db:
            state = self.state(sample, db)
            s = state.summary
            if (
                command.base_version != s.version
                or command.result_sha256 != s.result_sha256
                or not self.active(db, sample)
            ):
                raise HTTPException(409, s.version)
            before = []
            job = None
            if isinstance(command, Patch):
                action = "patch"
                before = state.apply(sample, command)
                s.version += 1
            elif isinstance(command, Transition):
                action = "review"
                allowed = (
                    ("approved", "changes_requested")
                    if s.review == "in_review"
                    else ("in_review",)
                )
                if command.review not in allowed:
                    raise HTTPException(422, "不允许的审核状态转换")
                if command.review == "approved" and s.gate_version != s.version:
                    raise HTTPException(422, "当前修订尚未重算，请先完成 M5–M7")
                s.review = command.review
                if s.gate_version == s.version:
                    s.gate_version += 1
                s.version += 1
            else:
                action = "recompute"
                job = Job(
                    id=uuid4().hex,
                    document_id=s.id,
                    version=s.version,
                    status="queued",
                    error=None,
                )
                db.execute(
                    "INSERT INTO jobs VALUES (?,?,?,NULL)",
                    (job.id, batch(sample), job.model_dump_json()),
                )
            event = Event(
                at=datetime.now(timezone.utc),
                version=s.version,
                command=command,
                action=action,
                job_id=job.id if job else None,
                before=before,
            )
            db.execute(
                "INSERT INTO events(batch,event) VALUES (?,?)",
                (batch(sample), event.model_dump_json()),
            )
            self.save(db, sample, state)
            return job or Revision(
                version=s.version, review=s.review, gate_version=s.gate_version
            )

    def job(self, sample, job_id, db=None):
        if db is None:
            with closing(sqlite3.connect(self.path)) as reader:
                return self.job(sample, job_id, reader)
        row = db.execute(
            "SELECT job FROM jobs WHERE id=? AND batch=?", (job_id, batch(sample))
        ).fetchone()
        if not row:
            raise HTTPException(404, "任务不存在")
        return Job.model_validate_json(row[0])

    def recover(self):
        # Single local service. Interrupted computations are retried by a new command.
        with self.transaction() as db:
            for (raw,) in db.execute(
                "SELECT job FROM jobs WHERE json_extract(job,'$.status') IN ('queued','running')"
            ).fetchall():
                job = Job.model_validate_json(raw)
                job.status = "failed"
                job.error = "服务重启，重算中断，请重试"
                db.execute(
                    "UPDATE jobs SET job=? WHERE id=?", (job.model_dump_json(), job.id)
                )

    def archive(self, sample):
        summary = sample[0]
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT archive_path FROM candidates WHERE document_id=? AND result_sha256=?",
                (summary.id, summary.result_sha256),
            ).fetchone()
        return Path(row[0]) if row else None

    def run(self, sample, job_id):
        with self.transaction() as db:
            job = self.job(sample, job_id, db)
            if job.status != "queued":
                return
            state = self.state(sample, db)
            job.status = (
                "running" if job.version == state.summary.version else "superseded"
            )
            db.execute(
                "UPDATE jobs SET job=? WHERE id=?", (job.model_dump_json(), job.id)
            )
        if job.status != "running":
            return
        try:
            artifacts = rebuild(sample, state.overlay, self.archive(sample))
            report = artifacts["report"]
            state.issues = report_issues(report, sample[2])
            state.printed = [p["printed"] for p in artifacts["units"]["pages"]]
            s = state.summary
            s.gate = Gate.model_validate(report["gate"]["purposes"])
            s.quality = report["status"]
            s.issue_count = len(state.issues)
            s.gate_version = job.version
            blob = json.dumps(artifacts, ensure_ascii=False).encode()
        except Exception as exc:  # noqa: BLE001 - terminate the job even for unexpected pipeline errors
            job.error = f"重算失败 ({type(exc).__name__})，请检查原件、归档和修订后重试"
            blob = None
        with self.transaction() as db:
            if self.job(sample, job_id, db).status != "running":
                return
            if (
                not self.active(db, sample)
                or self.state(sample, db).summary.version != job.version
            ):
                job.status = "superseded"
                job.error = None
                blob = None
            elif blob is None:
                job.status = "failed"
            else:
                job.status = "succeeded"
                self.save(db, sample, state)
            db.execute(
                "UPDATE jobs SET job=?,artifacts=? WHERE id=?",
                (job.model_dump_json(), blob, job.id),
            )
