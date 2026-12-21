"""Offline O3 regression using only U7 QA and the actual O3 QA response."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from src.ontology.builds import OUTPUT, Builds
from src.ontology.contracts import Context, Request, Revision
from src.ontology.cq import (
    Candidate,
    CQHandler,
    Draft,
    Excerpt,
    Response,
    Scope,
    assemble,
    select,
)
from src.ontology.release import fingerprint, read_release
from src.step1_ingest.path_b_rag import Hit, RagChunk, SectionChunker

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
def qa():
    if not (path := os.getenv("O1_QA_LEDGER")):
        pytest.skip("requires closed U7 QA ledger")
    req = Request(
        schema_version="1.0",
        documents=(REV,),
        target="cq",
        config_digest=fingerprint({}),
    )
    rows = read_release(Path(path), req)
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
        build_id=fingerprint(req.model_dump()),
        stage="cq",
        request=req,
        materials=rows,
        previous=(),
    )
    return ctx, scope


def test_intersection(qa):
    ctx, scope = qa
    chunks = SectionChunker().chunk(ctx.rag_chunks(REV.document_sha256, RagChunk))
    assert len(chunks) == 5

    class Replay:
        def retrieve(self, query, *, limit):
            assert query == scope.topic and limit == scope.limit
            return [Hit(chunk=chunk, score=1.0) for chunk in chunks]

    assert select(ctx, scope, Replay()) == scope.cleared
    # Revoking RAG on even a different unit must invalidate a whole hit.
    first, *rest = ctx.materials
    restricted = ctx.model_copy(
        update={"materials": (first.model_copy(update={"purposes": ("cq",)}), *rest)}
    )
    with pytest.raises(PermissionError):
        select(restricted, scope, Replay())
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
    ctx, scope = qa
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


def test_real_replay(qa, tmp_path, monkeypatch):
    from src.common.llm_client import MODELS, LLMClient

    ctx, scope = qa
    calls = []

    def replay(self, prompt, schema):
        calls.append(self.model)
        assert scope.cleared[0].text in prompt
        assert all(m.unit.text not in prompt for m in ctx.materials)
        assert schema is Response
        return Response(questions=(REAL,))

    monkeypatch.setattr(LLMClient, "generate", replay)
    handler = CQHandler(LLMClient.model_construct(), scope, tmp_path)
    jobs = Builds(tmp_path / "jobs.sqlite", Path(os.environ["O1_QA_LEDGER"]))
    key = jobs.submit(ctx.request).build_id
    assert jobs.run(key, {"cq": handler}).status == "succeeded"
    (out,) = jobs.results(key)
    draft = Draft.model_validate_json((tmp_path / key / "cq.json").read_bytes())
    assert draft.details[out.items[0].id] == (0,)
    assert handler(ctx.model_copy(update={"build_id": key}), lambda _: None) == out
    assert calls == [MODELS[0]]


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
