"""O5 offline checks. No generated upstream artifacts or model requests."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import copyfile

import pytest

from src.common.llm_client import MODELS
from src.ontology.abox import _batches, make_handler
from src.ontology.abox.compiler import Response, Vocabulary, _ground, _key, _literal
from src.ontology.builds import Builds
from src.ontology.contracts import Request, Revision
from src.ontology.release import fingerprint


def test_model_contract(tmp_path):
    schema = Response.model_json_schema()
    for model in [schema, *schema["$defs"].values()]:
        assert model["additionalProperties"] is False
        assert set(model["required"]) == set(model["properties"])
    assert MODELS == ("gpt-6.3-astra", "gpt-6.2-astra")
    for model in MODELS:
        assert callable(
            make_handler(
                tmp_path, model=model, authorize=pytest.fail, record_call=pytest.fail
            )
        )
    with pytest.raises(ValueError):
        make_handler(tmp_path, model="", authorize=pytest.fail, record_call=pytest.fail)


@pytest.mark.parametrize(
    "kind,valid,invalid",
    [
        ("integer", "+10", "10.0"),
        ("decimal", "-0.01", "NaN"),
        ("boolean", "false", "yes"),
        ("date", "2024-02-29", "2025-02-29"),
        ("dateTime", "2024-04-30T12:10:00Z", "2024-04-30T25:00:00"),
        ("string", "0", " "),
        ("anyURI", "urn:o5:instance", "https://"),
    ],
)
def test_type(kind, valid, invalid):
    _literal("xsd:" + kind, valid)
    with pytest.raises(ValueError):
        _literal("xsd:" + kind, invalid)


def test_o4_ranges():
    from src.ontology.abox.compiler import XSD_RANGES
    from src.ontology.tbox.compiler import Property

    choices = Property.model_json_schema()["properties"]["datatype"]["anyOf"]
    names = next(c["enum"] for c in choices if "enum" in c)
    assert XSD_RANGES == {"xsd:" + name for name in names}


def test_alignment_keys():
    assert _key("Ａ  １") == _key("A 1")
    assert _key("MW") != _key("mW")


def test_u7_approved_sources_and_rejection(tmp_path):
    if not (path := os.getenv("O1_QA_LEDGER")):
        pytest.skip("set O1_QA_LEDGER to closed U7 QA demo.sqlite")
    assert not Path(path + "-wal").exists()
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
    jobs = Builds(tmp_path / "builds.sqlite", ledger)
    with pytest.raises(PermissionError):
        jobs.submit(req.model_copy(update={"target": "abox"}))
    key = jobs.submit(req).build_id
    materials = jobs.materials(key)
    assert len(materials) == 7
    assert [m for batch in _batches(materials) for m in batch] == list(materials)
    for m in materials:
        for s in m.unit.sources:
            assert s.evidence.bbox and s.physical_page == s.evidence.page_idx + 1
            text = m.unit.source_text[slice(*s.span)].strip()
            if text:
                _ground(m, text, text)
        with pytest.raises(ValueError):
            _ground(m, m.unit.source_text + m.unit_id)
    handler = make_handler(ledger, authorize=pytest.fail, record_call=pytest.fail)
    state = jobs.run(key, {"cq": handler})
    assert state.status == "failed" and state.error == "ValueError"
    assert not jobs.results(key)


def test_released_build(tmp_path):
    key = os.getenv("O5_BUILD_ID")
    if not key:
        pytest.skip("requires an actual submitted O5 result")
    path = Path(os.environ["O5_BUILD_DB"]).resolve(strict=True)
    snapshot = tmp_path / "snapshot.sqlite"
    with (
        closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(snapshot)) as dest,
    ):
        src.backup(dest)
    jobs = Builds(snapshot, Path(os.environ["O5_LEDGER"]))
    from src.ontology.abox import _inputs
    from src.ontology.contracts import Context

    results = jobs.results(key)
    tbox, abox = results[2:4]
    assert (tbox.stage, abox.stage) == ("tbox", "abox")
    vocab = _inputs(
        Context(
            schema_version="1.0",
            build_id=key,
            request=jobs.status(key).request,
            stage="abox",
            previous=results[:3],
            materials=jobs.materials(key),
        )
    )
    assert vocab.prompt == Vocabulary(tbox).prompt
    materials = {m.citation: m for m in jobs.materials(key)}
    types = {a.subject: a.object for a in abox.items if a.predicate == "rdf:type"}
    assert types and set(types.values()) <= set(vocab.classes)
    assert len({(a.subject, a.predicate, a.object) for a in abox.items}) == len(
        abox.items
    )
    for a in abox.items:
        assert a.subject in types
        assert a.id == "urn:o5:axiom:" + fingerprint([a.subject, a.predicate, a.object])
        for ref in a.evidence:
            m = materials[ref]
            assert "cq" in m.purposes
            assert all(
                s.evidence.bbox and s.physical_page == s.evidence.page_idx + 1
                for s in m.unit.sources
            )
        if a.predicate in {"rdf:type", "rdfs:label", "skos:altLabel"}:
            continue
        domain, target, relation = vocab.signature[a.predicate]
        assert domain in vocab.types[types[a.subject]]
        if relation:
            assert target in vocab.types[types[a.object]]
        else:
            _literal(target, a.object)
            assert all(a.object in materials[r].unit.source_text for r in a.evidence)
