"""Structural invariants only. No generated terms, CQs, materials or model responses."""

import os
from graphlib import CycleError
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from src.ontology.builds import Builds
from src.ontology.contracts import Request, Revision
from src.ontology.tbox import make_handler
from src.ontology.tbox.compiler import Proposal, _bounds, _hierarchy
from src.step1_ingest.processing.quality_gate import fingerprint


def test_strict_schema():
    schema = Proposal.model_json_schema()
    for obj in [schema, *schema["$defs"].values()]:
        assert obj["additionalProperties"] is False
        assert set(obj["properties"]) == set(obj["required"])
    with pytest.raises(ValidationError):
        Proposal.model_validate_json("{}")


def test_model_allowlist(tmp_path):
    with pytest.raises(ValueError, match="unsupported"):
        make_handler(tmp_path, authorize=None, record_call=None, model="")


def edges(*pairs):
    return [SimpleNamespace(child=i, parent=j, support=None) for i, j in pairs]


def test_dag():
    assert len(_hierarchy(range(4), edges((0, 1), (0, 2), (1, 3), (2, 3)))) == 4
    with pytest.raises(CycleError):
        _hierarchy(range(3), edges((0, 1), (1, 2), (2, 0)))
    with pytest.raises(CycleError):
        _hierarchy([0, 0], edges((0, 1)))


@pytest.mark.parametrize("index", [-1, 2])
def test_dangling(index):
    with pytest.raises(ValueError, match="dangling"):
        _hierarchy(range(2), edges((0, index)))


@pytest.mark.parametrize("low,high", [(-1, None), (None, -1), (2, 1)])
def test_bounds(low, high):
    with pytest.raises(ValueError, match="cardinality"):
        _bounds(low, high)
    assert _bounds(0, 0) == {"owl:minCardinality": 0, "owl:maxCardinality": 0}


def test_pending_tbox(tmp_path, monkeypatch):
    if not (root := os.getenv("O4_PENDING_ROOT")):
        pytest.skip("set O4_PENDING_ROOT to trial_ad209/recheck")
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/workbench-api")
    )
    import ledger
    import samples

    key = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"
    monkeypatch.setenv("WB_TRIALS", root)
    source = next(s for s in samples.sources() if s[1] == key)
    monkeypatch.setattr(ledger, "sources", lambda: iter([source]))
    sample = samples.load_one(source[0], None, source[2], key, "v2")
    db = tmp_path / "review.sqlite"
    summary = ledger.Ledger(db).register({key: sample})[key][0]
    assert summary.review == "pending" and summary.version == 0
    jobs = Builds(tmp_path / "build.sqlite", db)
    revision = Revision(
        document_sha256=summary.id,
        result_sha256=summary.result_sha256,
        version=summary.version,
    )
    req = Request(
        schema_version="1.0",
        target="tbox",
        documents=(revision,),
        config_digest=fingerprint({}),
    )
    with pytest.raises(PermissionError, match="inactive or unreviewed result"):
        jobs.submit(req)
    assert jobs.list_status() == ()


def test_released_build(tmp_path):
    """Recheck an existing O1 build without modifying it or invoking O0."""
    import sqlite3
    from contextlib import closing
    from graphlib import TopologicalSorter

    from src.ontology.contracts import TBox

    if not (key := os.getenv("O4_BUILD_ID")):
        pytest.skip("set O4_BUILD_ID, O4_BUILD_DB and O4_LEDGER for real output")
    source = Path(os.environ["O4_BUILD_DB"]).resolve(strict=True)
    copy = tmp_path / "build.sqlite"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db,
        closing(sqlite3.connect(copy)) as dst,
    ):
        db.backup(dst)
    jobs = Builds(copy, Path(os.environ["O4_LEDGER"]))
    terms, questions, box = jobs.results(key)[:3]
    assert isinstance(box, TBox)
    assert TBox.model_validate_json(box.model_dump_json()) == box
    allowed = {m.citation for m in jobs.materials(key)}
    assert all(set(a.evidence) <= allowed for a in box.items)
    assert len({a.id for a in box.items}) == len(box.items)
    kinds = {a.subject: a.object for a in box.items if a.predicate == "rdf:type"}
    graph = TopologicalSorter()
    for a in box.items:
        assert a.subject in kinds
        if a.predicate in ("rdfs:subClassOf", "rdfs:domain", "owl:onProperty"):
            assert a.object in kinds
        if a.predicate == "rdfs:subClassOf":
            graph.add(a.subject, a.object)
        if a.predicate == "rdfs:range":
            assert a.object in kinds or a.object.startswith("xsd:")
    graph.prepare()
    assert {a.object for a in box.items if a.predicate == "o4:sourceTerm"} == {
        t.id for t in terms.items
    }
    assert {a.object for a in box.items if a.predicate == "o4:coversCQ"} == {
        q.id for q in questions.items
    }
