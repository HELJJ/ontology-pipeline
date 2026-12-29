"""Local SQLite ledger. Only short compare-and-publish transactions hold a writer lock."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from models import (
    Event,
    Gate,
    Issue,
    Job,
    Patch,
    Revision,
    RevokeWaiver,
    Structure,
    Summary,
    Transition,
    Waiver,
    WaiverCommand,
)
from pydantic import BaseModel
from rebuild import normalize, rebuild
from samples import quarantine, report_issues, sources

# isort: split
# rebuild installs the repository root for the standalone API entry point.
from src.step1_ingest.processing.quality_gate import eligible_waiver_units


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
                if field != "structure":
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
            if isinstance(edit, Structure):
                before.append(
                    Structure.model_validate(
                        {**edit.model_dump(), "value": fields.get(field)}
                    )
                )
                if edit.value is None:
                    fields.pop(field, None)
                    if not fields:
                        del self.overlay[key]
                else:
                    refs = [key, *edit.value.following]
                    if len(set(refs)) != len(refs) or not set(refs) <= blocks.keys():
                        raise HTTPException(422, "结构映射块重复或不存在")
                    fields[field] = edit.value.model_dump()
                continue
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
            if getattr(self, "project_storage", False):
                # A large preparation must not obtain EXCLUSIVE by spilling
                # dirty pages before the projector can take the publication lock.
                db.execute("PRAGMA cache_spill=OFF")
            db.execute("BEGIN IMMEDIATE")
            from storage_bridge import commit, cursor

            before = cursor(db) if getattr(self, "project_storage", False) else None
            yield db
            commit(db, before)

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

    @contextmanager
    def list_reader(self):
        # Reserve time for the workbench snapshot lock and response encoding
        # within the launcher's five-second queue probe. Never fabricate rows.
        try:
            with closing(sqlite3.connect(self.path, timeout=1.5)) as reader:
                yield reader
        except sqlite3.OperationalError as exc:
            if str(exc) not in ("database is locked", "database table is locked"):
                raise
            raise HTTPException(
                503, "Ledger busy", headers={"Retry-After": "1"}
            ) from exc

    def summaries(self, samples):
        # One statement for the entire queue. Never keep a read cursor open
        # while Pydantic validates the heads or the response is serialized.
        with self.list_reader() as reader:
            heads = dict(reader.execute("SELECT batch,state FROM heads").fetchall())
        return self._summaries(samples, heads)

    @staticmethod
    def _summaries(samples, heads):
        for sample in samples:
            raw = heads.get(batch(sample))
            yield (
                State.model_validate_json(raw).summary
                if raw is not None
                else sample[0].model_copy(deep=True)
            )

    def save(self, db, sample, state):
        db.execute(
            "INSERT OR REPLACE INTO heads VALUES (?,?)",
            (batch(sample), state.model_dump_json()),
        )

    def audit(self, sample):
        if getattr(self, "project_storage", False):
            from src.storage.cutover import history
            from src.storage.fs_utils import DATA, LOCK, ROOT

            if (DATA / "phase3.json").exists():
                with LOCK:
                    if (ROOT / "ledger.pending").exists():
                        raise HTTPException(503, "Review recovery pending")
                    return [
                        Event.model_validate_json(payload)
                        for _, key, payload in history(DATA)[0]
                        if key == batch(sample)
                    ]
        with closing(sqlite3.connect(self.path)) as db:
            return [
                Event.model_validate_json(row[0])
                for row in db.execute(
                    "SELECT event FROM events WHERE batch=? ORDER BY seq",
                    (batch(sample),),
                ).fetchall()
            ]

    def _current_artifacts(self, db, sample, state):
        s = state.summary
        key = batch(sample)
        events = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT event FROM events WHERE batch=? ORDER BY seq", (key,)
            )
        ]
        patch_ver = max(
            (e["version"] for e in events if e["action"] == "patch"), default=0
        )
        for e in reversed(events):
            if e["version"] < patch_ver:
                continue
            if e["action"] != "recompute":
                continue
            row = db.execute(
                "SELECT job, artifacts FROM jobs WHERE batch=? AND id=?",
                (key, e["job_id"]),
            ).fetchone()
            if not row:
                continue
            meta = json.loads(row[0])
            if meta["status"] == "succeeded" and row[1]:
                data = json.loads(row[1])
                if data.get("overlay", {}) == state.overlay:
                    return data
        if patch_ver or state.overlay:
            raise HTTPException(422, "当前修订缺少重算产物，请先重算 M5–M7")
        prep = db.execute(
            "SELECT status, artifacts FROM preparations WHERE document_id=? AND result_sha256=?",
            (s.id, s.result_sha256),
        ).fetchone()
        if prep and prep[0] == "ready" and prep[1]:
            return json.loads(prep[1])
        arch = db.execute(
            "SELECT archive_path FROM candidates WHERE document_id=? AND result_sha256=?",
            (s.id, s.result_sha256),
        ).fetchone()
        if arch:
            root = Path(arch[0])
            base = root.parent.parent / "v2"
            report_path = base / "m7" / root.name / "quality_report.json"
            units_path = base / "m6" / root.name / "semantic_units.json"
            if report_path.is_file() and units_path.is_file():
                return {
                    "units": json.loads(units_path.read_bytes()),
                    "report": json.loads(report_path.read_bytes()),
                }
        raise HTTPException(422, "缺少已核验的 M6/M7 产物，无法执行豁免放行")

    def require_operator(self, db, source, actor):
        import os

        path = getattr(self, "path", None)
        bound = path is not None and (
            (path.name == "workbench.sqlite" and path.parent.name == "operations")
            or (path.name == "rollback.sqlite" and path.parent.name == "wb")
        )
        if (
            bound
            or getattr(self, "project_storage", False)
            or os.getenv("ONTOLOGY_DATA_ROOT")
        ):
            try:
                from src.storage.o1_journal import verify

                if bound:
                    from src.storage.cutover import ledger_path
                    from src.storage.fs_utils import DATA

                    if path.resolve() != ledger_path(DATA):
                        raise ValueError("wrong O1 custody root")
                verify(db)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                sqlite3.Error,
                IndexError,
            ) as error:
                raise HTTPException(403, "O1 custody mismatch") from error
        elif (
            db.execute("SELECT 1 FROM sqlite_master WHERE name='o1_events'").fetchone()
            and db.execute(
                "SELECT 1 FROM o1_events WHERE source=?", (source,)
            ).fetchone()
        ):
            raise HTTPException(403, "O1 custody unavailable")
        if (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='o1_managed'"
            ).fetchone()
            and db.execute(
                "SELECT 1 FROM o1_managed WHERE source=?", (source,)
            ).fetchone()
            and (not actor or getattr(self, "o1_actor", None) != actor)
        ):
            raise HTTPException(403, "Service-authenticated O1 operator required")

    def submit(self, sample, command):
        with self.transaction() as db:
            self.require_operator(db, sample[0].id, command.actor)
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
            now = datetime.now(timezone.utc)
            if isinstance(command, Patch):
                action = "patch"
                before = state.apply(sample, command)
                s.waiver = None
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
                if (
                    command.review == "approved"
                    and s.waiver is not None
                    and s.waiver.version == s.version - 1
                    and s.waiver.gate_version == s.gate_version - 1
                    and s.waiver.result_sha256 == s.result_sha256
                ):
                    s.waiver = s.waiver.model_copy(
                        update={
                            "version": s.version,
                            "gate_version": s.gate_version,
                        }
                    )
                else:
                    s.waiver = None
            elif isinstance(command, WaiverCommand):
                action = "waiver"
                if s.gate_version != s.version:
                    raise HTTPException(422, "当前修订尚未重算，请先完成 M5–M7")
                if s.review not in ("in_review", "approved"):
                    raise HTTPException(422, "请先进入审核后再执行豁免放行")
                items = list(dict.fromkeys(command.items))
                purposes = list(dict.fromkeys(command.purposes))
                if s.quality != "FAILED" and all(
                    getattr(s.gate, p).decision == "pass" for p in purposes
                ):
                    raise HTTPException(422, "所选用途已通过 M7 机器门禁，无需豁免")
                data = self._current_artifacts(db, sample, state)
                if not data["report"].get("source_verified"):
                    raise HTTPException(422, "原始证据核验未通过，不可豁免")
                units = data["units"]["units"]
                waived_released = {
                    p: eligible_waiver_units(units, set(getattr(s.gate, p).scope))
                    for p in purposes
                }
                if not any(waived_released.values()):
                    raise HTTPException(422, "所选用途无可放行的非排除语义单元")
                s.gate_version += 1
                s.version += 1
                command = command.model_copy(
                    update={"items": items, "purposes": purposes}
                )
                s.waiver = Waiver(
                    actor=command.actor,
                    reason=command.reason,
                    at=now,
                    items=items,
                    purposes=purposes,
                    released=waived_released,
                    version=s.version,
                    gate_version=s.gate_version,
                    result_sha256=s.result_sha256,
                )
            elif isinstance(command, RevokeWaiver):
                action = "revoke_waiver"
                if s.waiver is None:
                    raise HTTPException(422, "当前没有生效的人工豁免")
                s.waiver = None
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
                at=now,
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
            if "structure" in artifacts:
                trace = artifacts["structure"]
                trace["revision"] = job.version
                # Keep each binding tied to its own patch across later content edits.
                history = {}
                for event in self.audit(sample):
                    if event.version > job.version or event.action != "patch":
                        continue
                    for edit, old in zip(
                        event.command.edits, event.before, strict=True
                    ):
                        if isinstance(edit, Structure):
                            history[edit.block_id] = {
                                "version": event.version,
                                "actor": event.command.actor,
                                "reason": event.command.reason,
                                "rollback": old.model_dump(mode="json"),
                            }
                for mapping in trace["bindings"]:
                    mapping["patch"] = history[mapping["blocks"][0]]
            report = artifacts["report"]
            state.issues = report_issues(report, sample[2])
            state.printed = [p["printed"] for p in artifacts["units"]["pages"]]
            s = state.summary
            s.gate = Gate.model_validate(report["gate"]["purposes"])
            s.quality = report["status"]
            s.issue_count = len(state.issues)
            s.gate_version = job.version
            s.waiver = None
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
