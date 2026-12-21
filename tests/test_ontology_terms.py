"""Real offline ledgers only. No paid calls or shared index writes."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from src.ontology.builds import Builds
from src.ontology.contracts import Context, Request, Revision, Terms
from src.ontology.release import fingerprint
from src.ontology.terms import handle
from src.ontology.terms.inventory import Classification, inventory
from src.ontology.terms.rag import CQIndex


def test_schema():
    schema = Classification.model_json_schema()
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["category"]


def offline(tmp_path, env, target):
    if not (path := os.getenv(env)):
        pytest.skip(f"set {env} to an offline single-head QA ledger")
    ledger = tmp_path / "qa.sqlite"
    with (
        closing(
            sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        ) as source,
        closing(sqlite3.connect(ledger)) as copy,
    ):
        source.backup(copy)
        ((state,),) = copy.execute("SELECT state FROM heads")
    s = json.loads(state)["summary"]
    revision = Revision(
        document_sha256=s["id"], result_sha256=s["result_sha256"], version=s["version"]
    )
    request = Request(
        schema_version="1.0",
        documents=(revision,),
        target=target,
        config_digest=fingerprint({"o2": "offline-v1"}),
    )
    return Builds(tmp_path / "builds.sqlite", ledger), request


def test_qa(tmp_path):
    jobs, req = offline(tmp_path, "O1_QA_LEDGER", "cq")
    with pytest.raises(PermissionError):
        jobs.submit(req.model_copy(update={"target": "terms"}))
    key = jobs.submit(req).build_id
    ctx = Context(
        schema_version="1.0",
        build_id=key,
        stage="cq",
        request=req,
        materials=jobs.materials(key),
        previous=(),
    )
    with pytest.raises(PermissionError):
        handle(ctx, pytest.fail)
    with pytest.raises(ValueError, match="not committed"):
        inventory(jobs, key)
    with pytest.raises(ValueError, match="policy"):
        inventory(jobs, key, max_calls=1)
    with pytest.raises(PermissionError):
        CQIndex(jobs, ctx.model_copy(update={"materials": ctx.materials[1:]}))
    index = CQIndex(jobs, ctx)
    assert index.chunk_count == 5
    refs = set()
    for m in ctx.materials:
        hits = index.retrieve(m.unit.text[:60])
        for hit in hits:
            refs.update(ctx.check_hit(hit.chunk))
    assert refs == {m.citation for m in ctx.materials}
    with closing(sqlite3.connect(jobs.ledger)) as db, db:
        db.execute("DELETE FROM active_results")
    with pytest.raises(PermissionError):
        index.retrieve(ctx.materials[0].unit.text[:60])
    print(
        "U7 CQ/RAG",
        key,
        "chunks",
        index.chunk_count,
        "citations",
        len(refs),
        "revocation blocked",
    )


def test_unreviewed_unavailable(tmp_path, monkeypatch):
    if not (root := os.getenv("RAG_TRIAL_ROOT")):
        pytest.skip("set RAG_TRIAL_ROOT to recheck")
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/workbench-api")
    )
    monkeypatch.setenv("WB_TRIALS", root)
    import ledger
    import samples

    doc = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"
    source = next(row for row in samples.sources() if row[1] == doc)
    # Restrict registration to this actual manifest entry.
    monkeypatch.setattr(ledger, "sources", lambda: (source,))
    sample = samples.load_one(source[0], None, source[2], doc, "v2")
    store = ledger.Ledger(tmp_path / "pending.sqlite")
    summary = store.register({doc: sample})[doc][0]
    assert summary.review == "pending" and summary.version == 0
    jobs = Builds(tmp_path / "builds.sqlite", store.path)
    rev = Revision(
        document_sha256=doc,
        result_sha256=summary.result_sha256,
        version=summary.version,
    )
    for target in ("terms", "cq"):
        with pytest.raises(PermissionError, match="inactive or unreviewed"):
            jobs.submit(
                Request(
                    schema_version="1.0",
                    documents=(rev,),
                    target=target,
                    config_digest=fingerprint({"o2": "offline-v1"}),
                )
            )
    assert not jobs.list_status()
    print("pending v0", doc, "terms and cq blocked")


def test_released_terms(tmp_path):
    jobs, req = offline(tmp_path, "O2_TERMS_LEDGER", "terms")
    key = jobs.submit(req).build_id
    assert jobs.run(key, {"terms": handle}).status == "succeeded"
    (terms,) = jobs.results(key)
    assert Terms.model_validate_json(terms.model_dump_json()) == terms
    report = inventory(jobs, key)
    assert report["calls"] == {}
    assert report["units"] == len(jobs.materials(key))
    assert len(report["items"]) == len(terms.items)
    assert all(
        s["evidence"]["bbox"]
        for item in report["items"]
        for u in item["originals"]
        for s in u["sources"]
    )
