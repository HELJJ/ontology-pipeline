"""Synchronous stage runner. Call from a worker, outside the workbench request thread."""

import sqlite3
from collections.abc import Mapping
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import Field, NonNegativeInt, TypeAdapter

from src.common.schemas import Digest
from src.step1_ingest.processing.quality_gate import fingerprint

from .contracts import (
    Context,
    Handler,
    Output,
    Record,
    Request,
    Stage,
    Validation,
    validation_status,
)
from .release import read_release, require

OUTPUT = TypeAdapter(Output)
Mode = Literal["full", "guided", "module"]


class Status(Record):
    schema_version: Literal["1.0"]
    build_id: Digest
    request: Request
    status: Literal["queued", "running", "waiting", "failed", "invalid", "succeeded"]
    stage: Stage
    completed: tuple[Stage, ...] = ()
    percent: NonNegativeInt = Field(default=0, le=100)
    attempt: NonNegativeInt = 0
    error: str | None = None
    updated_at: datetime
    mode: Mode | None = None
    operation: str | None = None


class Snapshot(Record):
    state: Status
    outputs: tuple[Output, ...] = ()
    owner: str | None = None


def identity(request, materials):
    return fingerprint(
        {
            "request": request.model_dump(mode="json"),
            "sources": [m.model_dump(mode="json") for m in materials],
        }
    )


def matches_identity(key, request, rows):
    if identity(request, rows) == key:
        return True
    # Version 1789769 serialized the same evidence without derived RAG context.
    return key == fingerprint(
        {
            "request": request.model_dump(mode="json"),
            "sources": [
                m.model_dump(mode="json", exclude={"rag_context"}) for m in rows
            ],
        }
    )


def validate(context, output):
    if output.stage != context.stage or len({i.id for i in output.items}) != len(
        output.items
    ):
        raise ValueError("wrong stage or duplicate identifiers")
    allowed = {m.citation for m in context.materials}
    refs = {c for item in output.items for c in item.evidence}
    if isinstance(output, Validation):
        refs.update(output.evidence)
    require(refs <= allowed, "unknown evidence")
    if output.stage == "cq":
        terms = {
            t.id
            for step in context.previous
            if step.stage == "terms"
            for t in step.items
        }
        if any(set(q.term_ids) - terms for q in output.items):
            raise ValueError("unknown term")


def now():
    return datetime.now(timezone.utc)


class Builds:
    def __init__(self, path: Path, ledger: Path):
        self.path, self.ledger = path.resolve(), ledger.resolve(strict=True)
        if self.path.exists() and self.path.samefile(self.ledger):
            raise ValueError("use a separate build database")
        with self._write() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS builds(id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)"
            )

    @contextmanager
    def _write(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _read(db, key):
        row = db.execute("SELECT snapshot FROM builds WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError(key)
        return Snapshot.model_validate_json(row[0])

    def status(self, key: str) -> Status:
        with closing(sqlite3.connect(self.path)) as db:
            return self._read(db, key).state

    def list_status(self) -> tuple[Status, ...]:
        with closing(sqlite3.connect(self.path)) as db:
            return tuple(
                Snapshot.model_validate_json(row[0]).state
                for row in db.execute("SELECT snapshot FROM builds ORDER BY rowid DESC")
            )

    def submit(
        self, request: Request, *, mode=None, operation=None, expected_id=None
    ) -> Status:
        request = Request.model_validate_json(request.model_dump_json())
        request = request.model_copy(
            update={
                "documents": tuple(
                    sorted(request.documents, key=lambda d: d.document_sha256)
                )
            }
        )
        key = identity(request, read_release(self.ledger, request))
        require(expected_id is None or key == expected_id, "release changed")
        state = Status(
            schema_version="1.0",
            build_id=key,
            request=request,
            status="queued",
            stage=request.stages[0],
            updated_at=now(),
            mode=mode,
            operation=operation,
        )
        with self._write() as db:
            db.execute(
                "INSERT OR IGNORE INTO builds VALUES(?,?)",
                (key, Snapshot(state=state).model_dump_json()),
            )
            return self._read(db, key).state

    def _materials(self, state):
        rows = read_release(self.ledger, state.request)
        require(
            matches_identity(state.build_id, state.request, rows), "release changed"
        )
        return rows

    def materials(self, key: str):
        return self._materials(self.status(key))

    def results(self, key: str) -> tuple[Output, ...]:
        with closing(sqlite3.connect(self.path)) as db:
            snap = self._read(db, key)
        self._materials(snap.state)
        return snap.outputs

    def _change(self, key, owner, *, new_owner=None, output=None, **values):
        with self._write() as db:
            snap = self._read(db, key)
            if snap.owner != owner:
                raise RuntimeError("worker superseded")
            outputs = snap.outputs
            if output is not None:
                outputs += (output,)
                values["completed"] = tuple(o.stage for o in outputs)
            state = snap.state.model_copy(update=dict(values, updated_at=now()))
            saved = Snapshot(state=state, outputs=outputs, owner=new_owner)
            db.execute(
                "UPDATE builds SET snapshot=? WHERE id=?",
                (saved.model_dump_json(), key),
            )
            return state

    def recover(self, key: str, attempt: int) -> Status:
        """Explicit operator recovery after a worker crash. Fence late writes."""
        with closing(sqlite3.connect(self.path)) as db:
            snap = self._read(db, key)
        if not snap.owner or snap.state.attempt != attempt:
            raise RuntimeError("attempt not running")
        return self._change(key, snap.owner, status="failed", error="interrupted")

    def transition_plan(self, key, attempt, *, interrupted=False):
        """Persist a user-confirmed transition before returning from the API."""
        with self._write() as db:
            snap = self._read(db, key)
            state = snap.state
            require(
                state.mode
                and not snap.owner
                and state.attempt == attempt
                and state.status
                in (("queued",) if interrupted else ("waiting", "failed")),
                "not resumable",
            )
            changed = state.model_copy(
                update={
                    "status": "failed" if interrupted else "queued",
                    "error": "interrupted" if interrupted else None,
                    "updated_at": now(),
                }
            )
            db.execute(
                "UPDATE builds SET snapshot=? WHERE id=?",
                (Snapshot(state=changed, outputs=snap.outputs).model_dump_json(), key),
            )
            return changed

    def run(self, key: str, handlers: Mapping[Stage, Handler]) -> Status:
        while True:
            with closing(sqlite3.connect(self.path)) as db:
                snap = self._read(db, key)
            state = snap.state
            if snap.owner or state.status in ("succeeded", "invalid"):
                return state
            if state.mode and state.status != "queued":
                return state
            stages, index = state.request.stages, len(snap.outputs)
            stage = stages[index]
            handler = handlers.get(stage)
            token = uuid4().hex
            # Claim only the observed snapshot. A concurrent runner may already
            # have committed and released its ownership.
            with self._write() as db:
                if self._read(db, key) != snap:
                    continue
                state = state.model_copy(
                    update={
                        "status": "running",
                        "stage": stage,
                        "error": None,
                        "attempt": state.attempt + 1,
                        "percent": index * 100 // len(stages),
                        "updated_at": now(),
                    }
                )
                claimed = Snapshot(state=state, outputs=snap.outputs, owner=token)
                db.execute(
                    "UPDATE builds SET snapshot=? WHERE id=?",
                    (claimed.model_dump_json(), key),
                )
            try:
                rows = self._materials(state)
                if handler is None:
                    return self._change(
                        key, token, status="waiting", error=f"missing handler: {stage}"
                    )
                context = Context(
                    schema_version="1.0",
                    build_id=key,
                    request=state.request,
                    stage=stage,
                    materials=tuple(
                        m
                        for m in rows
                        if stage not in ("terms", "cq") or stage in m.purposes
                    ),
                    previous=snap.outputs,
                )

                count = len(stages)

                def progress(value, owner=token, offset=index, total=count):
                    if type(value) != int or not 0 <= value < 100:
                        raise ValueError("expected integer 0..99")
                    self._change(
                        key,
                        owner,
                        new_owner=owner,
                        percent=(offset * 100 + value) // total,
                    )

                result = handler(context, progress)
                # Reparse even handlers returning unchecked Pydantic copies.
                output = OUTPUT.validate_json(result.model_dump_json())
                validate(context, output)
                self._materials(state)
            except Exception as exc:  # noqa: BLE001 - persist handler failure without logging evidence
                return self._change(
                    key, token, status="failed", error=type(exc).__name__
                )
            verdict = (
                validation_status((*context.previous, output))
                if isinstance(output, Validation)
                else None
            )
            invalid = verdict in ("unverified", "failed")
            last = index + 1 == len(stages)
            pause = state.mode == "guided" and not last and not invalid
            state = self._change(
                key,
                token,
                output=output,
                status="invalid"
                if invalid
                else "succeeded"
                if last
                else "waiting"
                if pause
                else "queued",
                stage=stage if last or invalid else stages[index + 1],
                percent=(index + 1) * 100 // len(stages),
                error="validation unverified"
                if verdict == "unverified"
                else "validation errors"
                if invalid
                else None,
            )
            if invalid or last or pause:
                return state
