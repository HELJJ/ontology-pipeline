"""Offline queue boundaries using a real PDF, MinerU receipt, ZIP and raw files.

Set WB_TRIALS to a trial root. No remote client is installed or called here.
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from shutil import copyfile, copytree
from uuid import uuid4

import pytest
from fastapi import HTTPException

from ledger import Ledger
from parse_scheduler import UNKNOWN, ParseScheduler
from rebuild import normalize
from samples import sources
from upload import NormalizedResult, ParseRequest, RouteDecision, TaskAction


@pytest.fixture
def evidence(tmp_path):
    source = next(sources(), None)
    if not source:
        pytest.skip("requires WB_TRIALS with a real PDF and M3 archive")
    root, key, pdf = source
    archive = root / "m3" / key
    record = json.loads((archive / "record.json").read_bytes())
    doc = normalize(archive)
    result = NormalizedResult(
        document_id=key,
        result_sha256=doc.result_sha256,
        pages=doc.page_count,
        blocks=sum(len(page.blocks) for page in doc.pages),
        engine="mineru",
        readable=True,
        error=None,
    )
    ledger = Ledger(tmp_path / "ledger.sqlite3")
    batch = uuid4().hex
    with ledger.transaction() as db:
        db.execute(
            """INSERT INTO assets(document_id,name,pdf_path,byte_size,pages,origin)
                   VALUES(?,?,?,?,?,'trial')""",
            (key, pdf.name, str(pdf), pdf.stat().st_size, doc.page_count),
        )
        db.execute("INSERT INTO batches(id) VALUES(?)", (batch,))
        db.execute(
            """INSERT INTO batch_items(batch_id,position,name,document_id,disposition)
                   VALUES(?,0,?,?,'duplicate')""",
            (batch, pdf.name, key),
        )
    queue = ParseScheduler(ledger, tmp_path, None, None)
    request = ParseRequest(document_id=key, batch_id=batch, engine="mineru")
    decision = RouteDecision(
        requested=request.engine,
        engine=result.engine,
        reason="整份 PDF",
        policy="pdf-v1",
        scope="document",
    )
    yield queue, request, decision, archive, result, record["task_id"]
    queue.close()


def action(queue, task, name):
    return queue.act(task.id, TaskAction(action=name, revision=task.revision))


def restart(queue):
    queue.close()
    resumed = ParseScheduler(Ledger(queue.ledger.path), queue.storage, None, None)
    # Run the real startup transaction with automatic remote dispatch disabled.
    resumed.concurrency = 0
    resumed.recover()
    return resumed


def stage(archive, target):
    target.mkdir(parents=True)
    for name in ("record.json", "result.zip"):
        copyfile(archive / name, target / name)
    copytree(archive / "raw", target / "raw")


def test_concurrent_batch_retry_and_revision(evidence):
    q, body, route, *_ = evidence
    with ThreadPoolExecutor(4) as pool:
        tasks = list(pool.map(lambda _: q._enqueue(body, route), range(8)))
    assert len({t.id for t in tasks}) == 1
    task = tasks[0]
    assert q.search(body.document_id, body.batch_id, "queued", 0, 1).items == [task]
    cancelled = action(q, task, "cancel")
    assert cancelled.status == "cancelled"
    assert q._enqueue(body, route) == cancelled
    with pytest.raises(HTTPException) as exc:
        action(q, task, "retry")
    assert exc.value.status_code == 409
    retry = action(q, cancelled, "retry")
    assert retry.attempts[0].number == 1
    lease = q._claim()
    assert q._claim() is None
    assert lease.attempts[0].request_key == retry.attempts[0].request_key
    assert lease.status == "submitting"


def test_restart_unknown_submission(evidence):
    q, body, route, *_ = evidence
    q._enqueue(body, route)
    lease = q._claim()
    q = restart(q)
    recovered = q._claim()
    assert recovered.status == "recovering"
    assert recovered.attempts[0].request_key == lease.attempts[0].request_key
    assert recovered.attempts[0].remote_id is None
    failed = q._advance(recovered, "failed", error=UNKNOWN)
    assert q._enqueue(ParseRequest(document_id=body.document_id), route) == failed
    with pytest.raises(HTTPException) as exc:
        action(q, failed, "retry")
    assert exc.value.status_code == 409
    resumed = action(q, failed, "recover")
    assert resumed.status == "recovering"
    assert resumed.attempts == recovered.attempts


def test_late_receipt_and_cancel_restart(evidence):
    q, body, route, _archive, _result, remote = evidence
    q._enqueue(body, route)
    lease = q._claim()
    assert action(q, lease, "cancel").status == "cancelling"
    assert q._advance(lease, "running", remote_id=remote) is None
    q = restart(q)
    pending = q._claim()
    assert pending.status == "cancelling"
    assert pending.attempts[-1].remote_id == remote
    cancelled = q._advance(pending, "cancelled")
    retry = action(q, cancelled, "retry")
    assert [a.number for a in retry.attempts] == [1, 2]
    assert len({a.request_key for a in retry.attempts}) == 2
    assert retry.attempts[-1].remote_id is None


@pytest.mark.parametrize("orphan", [True, False])
def test_real_archive_publication_and_fencing(evidence, orphan, caplog):
    caplog.set_level(logging.INFO, logger="uvicorn.error.parse_scheduler")
    q, body, route, archive, result, remote = evidence
    task = q._enqueue(body, route)
    old = q._advance(q._claim(), "running", remote_id=remote)
    q = restart(q)
    lease = q._claim()
    assert lease.status == "recovering" and lease.attempts[-1].remote_id == remote
    current = q._advance(lease, "running")
    target = q.storage / "results" / result.result_sha256 / body.document_id
    staging = q.storage / "incoming"
    stage(archive, target if orphan else staging / body.document_id)
    q._publish(old, result, staging)
    assert q.get(task.id) == current
    with q.ledger.transaction() as db:
        assert db.execute("SELECT count(*) FROM candidates").fetchone() == (0,)
    q._publish(current, result, staging)
    done = q.get(task.id)
    assert "stage=verify" in caplog.text
    assert "stage=succeeded" in caplog.text
    assert str(q.storage) not in caplog.text and str(archive) not in caplog.text
    assert done.status == "succeeded" and done.result_sha256 == result.result_sha256
    assert normalize(target).result_sha256 == result.result_sha256
    assert q._enqueue(body, route) == done
    q = restart(q)
    repeat = q._enqueue(ParseRequest(document_id=body.document_id), route)
    running = q._advance(q._claim(), "running", remote_id=remote)
    q._publish(running, result, staging)
    assert q.get(repeat.id).status == "succeeded"
    with q.ledger.transaction() as db:
        assert db.execute("SELECT archive_path,task_id FROM candidates").fetchall() == [
            (str(target), task.id)
        ]
        for table in ("active_results", "heads", "jobs"):
            assert not db.execute(f"SELECT * FROM {table}").fetchall()


def test_no_pdf_before_submit(evidence):
    q, body, route, *_ = evidence
    task = q._enqueue(body, route)
    assert not q._ready(q._claim(), None)
    failed = q.get(task.id)
    assert failed.status == "failed" and failed.attempts[-1].remote_id is None
    with pytest.raises(HTTPException) as exc:
        action(q, failed, "recover")
    assert exc.value.status_code == 409
    retry = action(q, failed, "retry")
    assert retry.status == "queued" and retry.attempts[-1].number == 2


def test_cancel_during_collect(evidence):
    q, body, route, archive, result, remote = evidence
    q._enqueue(body, route)
    running = q._advance(q._claim(), "running", remote_id=remote)
    incoming = q.storage / "incoming"
    stage(archive, incoming / body.document_id)
    pending = action(q, running, "cancel")
    q._publish(running, result, incoming)
    assert q.get(running.id) == pending
    assert (incoming / body.document_id).is_dir()
    with q.ledger.transaction() as db:
        assert not db.execute("SELECT * FROM candidates").fetchall()


def test_idle_startup_does_not_schedule_trials(evidence):
    q, *_ = evidence
    q.recover()
    q.recover()
    assert len(q._threads) == q.concurrency
    assert q.search(None, None, None, 0, 10).total == 0
    q.close()
    assert all(not t.is_alive() for t in q._threads)
