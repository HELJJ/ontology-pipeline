"""Opt in with a closed QA ledger containing a real approved CQ revision."""

import json
import os
import sqlite3
from contextlib import closing
from shutil import copyfile

import pytest

from src.ontology.builds import OUTPUT, Builds, Snapshot
from src.ontology.contracts import STAGES, Context, Request, Revision
from src.ontology.release import fingerprint, read_release


def test_schema():
    assert set(OUTPUT.json_schema()["discriminator"]["mapping"]) == set(STAGES)
    for model in (Snapshot, Context, Request):
        assert model.model_json_schema()["additionalProperties"] is False


@pytest.fixture
def approved(tmp_path):
    path = os.getenv("O1_QA_LEDGER")
    if not path:
        pytest.skip("set O1_QA_LEDGER to the closed U7 QA demo.sqlite")
    ledger = tmp_path / "review.sqlite"
    copyfile(path, ledger)
    with closing(sqlite3.connect(ledger)) as db:
        (raw,) = db.execute("SELECT state FROM heads").fetchone()
    s = json.loads(raw)["summary"]
    revision = Revision(
        document_sha256=s["id"], result_sha256=s["result_sha256"], version=s["version"]
    )
    req = Request(
        schema_version="1.0",
        documents=(revision,),
        config_digest=fingerprint({}),
        target="cq",
    )
    return Builds(tmp_path / "builds.sqlite", ledger), req


def test_release(approved):
    b, req = approved
    rows = read_release(b.ledger, req)
    assert len(rows) == 7
    assert all(set(m.purposes) == {"cq", "rag"} for m in rows)
    assert all(
        s.evidence.bbox and s.physical_page == s.evidence.page_idx + 1
        for m in rows
        for s in m.unit.sources
    )
    with pytest.raises(PermissionError):
        b.submit(req.model_copy(update={"target": "terms"}))
    with pytest.raises(PermissionError):
        b.submit(req.model_copy(update={"target": "export"}))
    rev = req.documents[0]
    with pytest.raises(PermissionError):
        b.submit(
            req.model_copy(
                update={
                    "documents": (rev.model_copy(update={"version": rev.version - 1}),)
                }
            )
        )
    with pytest.raises(ValueError):
        Builds(b.ledger, b.ledger)


def test_recovery(approved):
    b, req = approved
    state = b.submit(req)
    key = state.build_id
    assert b.submit(req) == state
    other = Builds(b.path, b.ledger)
    assert other.run(key, {}).status == "waiting"
    assert not other.results(key)

    def interrupt(ctx, progress):
        assert Context.model_validate_json(ctx.model_dump_json()) == ctx
        progress(31)
        assert other.run(key, {}).percent == 31
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        b.run(key, {"cq": interrupt})
    (running,) = other.list_status()
    assert running.status == "running"
    with pytest.raises(RuntimeError):
        b.recover(key, running.attempt - 1)
    assert other.recover(key, running.attempt).error == "interrupted"

    def fail(ctx, progress):
        progress(42)
        raise TimeoutError

    failed = b.run(key, {"cq": fail})
    assert (
        failed.status == "failed"
        and failed.percent == 42
        and failed.error == "TimeoutError"
    )
    assert other.submit(req) == failed
    assert other.run(key, {}).status == "waiting"
    assert not b.results(key)


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM active_results",
        "DELETE FROM jobs",
        "DELETE FROM events",
        "DELETE FROM events WHERE json_extract(event,'$.action')='patch'",
        "UPDATE heads SET state=json_set(state,'$.summary.gate_version',json_extract(state,'$.summary.version')-1)",
        "UPDATE jobs SET artifacts=NULL",
        "DELETE FROM preparations",
        "UPDATE heads SET state=json_remove(state,'$.summary.gate.cq.released[0]')",
    ],
)
def test_revocation(approved, sql):
    b, req = approved
    key = b.submit(req).build_id
    with closing(sqlite3.connect(b.ledger)) as db, db:
        db.execute(sql)
    with pytest.raises(PermissionError):
        b.materials(key)
    with pytest.raises(PermissionError):
        b.results(key)
    assert b.run(key, {}).status == "failed"


def test_rag_bridge(approved):
    from src.step1_ingest.path_b_rag import RagChunk
    from src.step1_ingest.path_b_rag.chunker import SectionChunker

    b, req = approved
    key = b.submit(req).build_id
    rows = b.materials(key)
    ctx = Context(
        schema_version="1.0",
        build_id=key,
        request=req,
        stage="cq",
        materials=rows,
        previous=(),
    )
    baseline = ctx.rag_chunks(req.documents[0].document_sha256, RagChunk)
    chunks = SectionChunker().chunk(baseline)
    assert len(chunks) == 5
    assert {ref for c in chunks for ref in ctx.check_hit(c)} == {
        m.citation for m in rows
    }
    restricted = ctx.model_copy(update={"materials": rows[1:]})
    with pytest.raises(PermissionError):
        restricted.check_hit(chunks[0])
