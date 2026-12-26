"""Offline O3 regression using only U7 QA and the actual O3 QA response."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import copyfile

import pytest

from src.ontology import abox, tbox, terms
from src.ontology.builds import OUTPUT, Builds
from src.ontology.contracts import Context, Request, Revision
from src.ontology.cq import (
    Candidate,
    Draft,
    Excerpt,
    Response,
    Scope,
    assemble,
    make_handler,
    select,
)
from src.ontology.release import fingerprint, read_release
from src.ontology.terms.rag import CQIndex

REV = Revision(
    document_sha256="7b181bb83664b2ca2617b1965267092e725b087881022718d5fa90f881370ec9",
    result_sha256="09b08fc64d975819bef02909a12d6833620cb0a876276433fad33d19243c654c",
    version=2,
)
REAL = Candidate(
    source=0,
    question="是否对每次爆破作业进行单独的爆破技术设计和施工组织设计？",
    anchor="爆破作业",
    category="constraint",
    answer_type="boolean",
)


def test_schema():
    assert Response.model_json_schema()["additionalProperties"] is False
    assert "answer_type" in Candidate.model_json_schema()["required"]
    assert "category" in Candidate.model_json_schema()["required"]


@pytest.fixture
def qa(tmp_path):
    if not (path := os.getenv("O1_QA_LEDGER")):
        pytest.skip("requires closed U7 QA ledger")
    req = Request(
        schema_version="1.0",
        documents=(REV,),
        target="cq",
        config_digest=fingerprint({}),
    )
    ledger = tmp_path / "qa.sqlite"
    copyfile(path, ledger)
    jobs = Builds(tmp_path / "jobs.sqlite", ledger)
    rows = read_release(ledger, req)
    (m,) = (m for m in rows if m.unit_id.startswith("24a20388"))
    assert len(rows) == 7 and len(m.unit.sources) == 2
    scope = Scope(
        topic="作业设计管理",
        cleared=(
            Excerpt(
                citation=m.citation,
                text="未对每次爆破作业进行单独的爆破技术设计和施工组织设计",
            ),
        ),
    )
    ctx = Context(
        schema_version="1.0",
        build_id=jobs.submit(req).build_id,
        stage="cq",
        request=req,
        materials=rows,
        previous=(),
    )
    return ctx, scope, jobs


def test_intersection(qa):
    ctx, scope, jobs = qa
    index = CQIndex(jobs, ctx)
    assert index.chunk_count == 5
    assert select(ctx, scope, index) == scope.cleared
    scoped = scope.model_copy(update={"per_excerpt": True})
    assert select(ctx, scoped, index) == scope.cleared
    part = scoped.cleared[0]
    row = next(m for m in ctx.materials if m.citation == part.citation)
    assert abox._source(row, scoped.cleared) == part.text != row.unit.source_text
    with pytest.raises(PermissionError, match="invalid instance excerpt"):
        abox._source(row, scoped.cleared * 2)
    # Revoking RAG on even a different unit must invalidate a whole hit.
    first, *rest = ctx.materials
    restricted = ctx.model_copy(
        update={"materials": (first.model_copy(update={"purposes": ("cq",)}), *rest)}
    )
    with pytest.raises(PermissionError):
        select(restricted, scope, index)
    with pytest.raises(PermissionError):
        select(ctx.model_copy(update={"materials": (first,)}), scope, None)
    with pytest.raises(PermissionError):
        select(
            ctx,
            scope.model_copy(
                update={
                    "cleared": (
                        scope.cleared[0].model_copy(update={"text": first.unit.text}),
                    )
                }
            ),
            None,
        )


def test_assembly(qa):
    ctx, scope, _ = qa
    alternate = REAL.model_copy(update={"question": REAL.question[:-1] + "?"})
    out, details = assemble(ctx, scope.cleared, Response(questions=(REAL, alternate)))
    (item,) = out.items
    assert item.term_ids == () and item.evidence == (scope.cleared[0].citation,)
    assert details[item.id] == [0, 1]
    assert OUTPUT.validate_json(out.model_dump_json()) == out
    for bad in ({"source": -1}, {"source": 1}, {"anchor": REAL.question}):
        with pytest.raises(ValueError):
            assemble(
                ctx, scope.cleared, Response(questions=(REAL.model_copy(update=bad),))
            )


def test_denied_attempt(qa, tmp_path):
    from src.ontology.integration.single import matches_prompt

    ctx, scope, jobs = qa
    decisions, calls = [], []

    def deny(context, prompt):
        assert context == ctx
        assert scope.cleared[0].text in prompt
        assert all(m.unit.text not in prompt for m in context.materials)
        assert matches_prompt(jobs, context, prompt, scope, frozenset())
        assert not matches_prompt(
            jobs, context, prompt + ctx.materials[0].unit.text, scope, frozenset()
        )
        decisions.append(context.build_id)
        return False

    callbacks = {
        "authorize": deny,
        "record_call": lambda k, model: calls.append((k, model)),
    }
    handlers = {
        "terms": terms.handle,
        "cq": make_handler(
            jobs,
            scope=scope,
            directory=tmp_path,
            retriever_factory=CQIndex,
            **callbacks,
        ),
        "tbox": tbox.make_handler(jobs.ledger, **callbacks),
        "abox": abox.make_handler(jobs.ledger, **callbacks),
    }
    state = jobs.run(ctx.build_id, handlers)
    assert state.status == "failed" and state.error == "PermissionError"
    assert decisions == [ctx.build_id] and not calls
    assert not jobs.results(ctx.build_id)
    assert not (tmp_path / ctx.build_id / "cq.json").exists()


def test_scope_and_withdrawal(qa, tmp_path):
    from src.ontology.integration.single import check_scope, grant_active

    ctx, scope, jobs = qa
    key = ctx.build_id
    scoped = scope.model_copy(update={"topic": REAL.anchor})
    ids = frozenset([scope.cleared[0].citation.unit_id])
    check_scope(ctx.materials, scoped, ids)
    with pytest.raises(PermissionError):
        check_scope(ctx.materials, scoped, frozenset([REV.document_sha256]))
    marker = tmp_path / "offline.active"
    assert not grant_active(marker, key)
    marker.write_text(key, encoding="ascii")
    assert not grant_active(marker, key)
    marker.with_suffix(".consumed").write_text(key, encoding="ascii")
    assert grant_active(marker, key)
    assert not grant_active(marker, ctx.request.config_digest)
    marker.unlink()
    assert not grant_active(marker, key)
    with closing(sqlite3.connect(jobs.ledger)) as db, db:
        db.execute("DELETE FROM active_results")
    with pytest.raises(PermissionError):
        jobs.materials(key)


def test_real_replay(qa, tmp_path):
    if not (root := os.getenv("O3_QA_ROOT")):
        pytest.skip(
            "requires closed O3 QA v1 builds.sqlite, cq.json and questions.json"
        )
    _, scope, jobs = qa
    source = Path(root)
    archive = tmp_path / "archive.sqlite"
    copyfile(source / "builds.sqlite", archive)
    past = Builds(archive, jobs.ledger)
    (state,) = past.list_status()
    key = jobs.submit(state.request).build_id
    assert key == state.build_id and state.status == "succeeded"
    saved = OUTPUT.validate_json((source / key / "questions.json").read_bytes())
    assert past.results(key) == (saved,)
    folder = tmp_path / key
    folder.mkdir()
    copyfile(source / key / "cq.json", folder / "cq.json")
    draft = Draft.model_validate_json((folder / "cq.json").read_bytes())
    assert draft.response.questions == (REAL,)
    handler = make_handler(
        jobs,
        scope=scope,
        directory=tmp_path,
        authorize=pytest.fail,
        record_call=pytest.fail,
    )
    assert jobs.run(key, {"cq": handler}).status == "succeeded"
    assert jobs.results(key) == (saved,)
    assert draft.details[saved.items[0].id] == (0,)


def test_pending_only(tmp_path, monkeypatch):
    if not (root := os.getenv("RAG_TRIAL_ROOT")):
        pytest.skip("requires trial_ad209/recheck")
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/workbench-api")
    )
    monkeypatch.setenv("WB_TRIALS", root)
    import ledger

    doc = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"
    sources = [s for s in ledger.sources() if s[1] == doc]
    assert len(sources) == 1
    monkeypatch.setattr(ledger, "sources", lambda: sources)
    path = tmp_path / "pending.sqlite"
    ledger.Ledger(path).register({})
    with closing(sqlite3.connect(path)) as db:
        (digest,) = db.execute(
            "SELECT result_sha256 FROM candidates WHERE document_id=?", (doc,)
        ).fetchone()
    jobs = Builds(tmp_path / "jobs.sqlite", path)
    req = Request(
        schema_version="1.0",
        documents=(Revision(document_sha256=doc, result_sha256=digest, version=0),),
        target="cq",
        config_digest=fingerprint({}),
    )
    with pytest.raises(PermissionError, match="inactive or unreviewed"):
        jobs.submit(req)
    assert not jobs.list_status()
