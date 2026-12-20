"""Local SQLite ledger. Only short compare-and-publish transactions hold a writer lock."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel

from models import Event, Gate, Issue, Job, Patch, Revision, Summary, Transition
from rebuild import rebuild
from samples import report_issues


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
            db.executescript("""
            CREATE TABLE IF NOT EXISTS heads(batch TEXT PRIMARY KEY, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, batch TEXT NOT NULL, event TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS history ON events(batch,seq);
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, batch TEXT NOT NULL, job TEXT NOT NULL, artifacts BLOB);
            """)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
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
            if command.base_version != s.version:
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
            artifacts = rebuild(sample, state.overlay)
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
            if self.state(sample, db).summary.version != job.version:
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
