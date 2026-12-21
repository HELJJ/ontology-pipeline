"""RDF codec checks use vocabulary terms only. No fabricated business records."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import copyfile

import pytest
from pyoxigraph import Literal, Triple, serialize

from src.ontology.builds import Builds
from src.ontology.contracts import Request, Revision
from src.ontology.export import (
    FORMATS,
    VERSION,
    _roundtrip,
    make_handler,
    verify_export,
)
from src.ontology.export.graph import iri, object_node
from src.ontology.release import fingerprint


@pytest.mark.parametrize("fmt", FORMATS.values(), ids=FORMATS)
def test_rdf_codec(fmt):
    triples = {
        Triple(iri("owl:Class"), iri("rdfs:subClassOf"), iri("rdfs:Class")),
        Triple(iri("owl:Restriction"), iri("rdfs:subClassOf"), iri("owl:Class")),
        Triple(
            iri("owl:minCardinality"), iri("rdfs:range"), iri("xsd:nonNegativeInteger")
        ),
        Triple(iri("owl:versionInfo"), iri("rdf:type"), iri("owl:AnnotationProperty")),
    }
    encoded = serialize(sorted(triples, key=str), format=fmt)
    _roundtrip(encoded, fmt, triples)
    with pytest.raises((ValueError, SyntaxError)):
        _roundtrip(encoded[: len(encoded) // 2], fmt, triples)
    with pytest.raises(ValueError, match="graph mismatch"):
        _roundtrip(encoded, fmt, set())


def test_wire_types():
    from src.ontology.abox.compiler import XSD_RANGES
    from src.ontology.export.graph import RANGES
    from src.ontology.validation.graph import DATATYPES

    assert RANGES == XSD_RANGES == DATATYPES
    assert object_node("o4:sourceTerm", "owl:Class", {}, {}) == Literal("owl:Class")
    assert object_node("rdf:type", "owl:Class", {}, {}) == iri("owl:Class")
    assert object_node("owl:maxCardinality", "0", {}, {}) == Literal(
        "0", datatype=iri("xsd:nonNegativeInteger")
    )
    with pytest.raises(ValueError):
        object_node("owl:minCardinality", "-1", {}, {})
    predicate = "owl:topDataProperty"
    kinds = {predicate: "owl:DatatypeProperty"}
    with pytest.raises(ValueError):
        object_node(predicate, "001", kinds, {})
    literal = object_node(predicate, "001", kinds, {predicate: "xsd:integer"})
    assert literal == Literal("001", datatype=iri("xsd:integer"))
    triples = {Triple(iri("owl:Thing"), iri(predicate), literal)}
    for fmt in FORMATS.values():
        _roundtrip(serialize(triples, format=fmt), fmt, triples)


def test_qa_rejects_export(tmp_path):
    if not (path := os.getenv("O1_QA_LEDGER")):
        pytest.skip("set O1_QA_LEDGER to closed U7 QA ledger")
    ledger = tmp_path / "review.sqlite"
    copyfile(path, ledger)
    with closing(sqlite3.connect(ledger)) as db:
        (raw,) = db.execute("SELECT state FROM heads").fetchone()
    summary = json.loads(raw)["summary"]
    revision = Revision(
        document_sha256=summary["id"],
        result_sha256=summary["result_sha256"],
        version=summary["version"],
    )
    request = Request(
        schema_version="1.0",
        target="export",
        documents=(revision,),
        config_digest=fingerprint(VERSION),
    )
    jobs = Builds(tmp_path / "build.sqlite", ledger)
    root = tmp_path / "private"
    handler = make_handler(jobs, root)
    with pytest.raises(PermissionError, match="terms not released"):
        jobs.submit(request)
    assert not jobs.list_status()
    from src.ontology.contracts import Context

    cq = jobs.submit(request.model_copy(update={"target": "cq"}))
    with pytest.raises(PermissionError, match="validation"):
        handler(
            Context(
                schema_version="1.0",
                stage="cq",
                request=cq.request,
                build_id=cq.build_id,
                materials=jobs.materials(cq.build_id),
                previous=(),
            ),
            lambda _: None,
        )
    with pytest.raises(PermissionError, match="incomplete"):
        verify_export(jobs, root, cq.build_id)
    assert not root.exists()


def test_committed_validation(tmp_path):
    from src.ontology import validation
    from src.ontology.contracts import Context, validation_status
    from src.ontology.integration import acceptance_digest, workbench_factory

    if not (key := os.getenv("O7_BUILD_ID")):
        pytest.skip("requires O7_BUILD_ID, O7_BUILD_DB and O7_LEDGER with real O6 pass")
    path = tmp_path / "builds.sqlite"
    uri = Path(os.environ["O7_BUILD_DB"]).resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True)) as source,
        closing(sqlite3.connect(path)) as dest,
    ):
        source.backup(dest)
    jobs = Builds(path, Path(os.environ["O7_LEDGER"]))
    assert jobs.status(key).status == "waiting"
    outputs = jobs.results(key)
    assert validation_status(outputs) == "passed"
    # Recheck the same real graph without plans, without committing any outputs.
    context = Context(
        schema_version="1.0",
        stage="validation",
        request=jobs.status(key).request,
        build_id=key,
        materials=jobs.materials(key),
        previous=outputs[:-1],
    )
    unchecked = validation.make_handler(jobs.ledger)(context, lambda _: None)
    assert not unchecked.executed and not unchecked.passed
    previous = (*context.previous, unchecked)
    assert validation_status(previous) == "unverified"
    root = tmp_path / "exports"
    with pytest.raises(PermissionError, match="successful validation"):
        make_handler(jobs, root)(
            context.model_copy(update={"stage": "export", "previous": previous}),
            lambda _: None,
        )
    assert not root.exists()
    result = jobs.run(key, {"export": make_handler(jobs, root)})
    assert result.status == "succeeded", result.error
    blobs = verify_export(jobs, root, key)
    assert blobs.keys() == FORMATS.keys()
    assert len(acceptance_digest(key, jobs.results(key))) == 64
    service = workbench_factory(revision="offline")(tmp_path, jobs.ledger)
    try:
        for name in FORMATS:
            with pytest.raises(PermissionError, match="unaccepted"):
                service.download(key, name)
    finally:
        service.close()
    for name, data in blobs.items():
        file = root / key / name
        file.write_bytes(data + b" ")
        with pytest.raises(ValueError, match="manifest"):
            verify_export(jobs, root, key)
        file.write_bytes(data)


def test_pending_export(tmp_path, monkeypatch):
    from src.ontology.integration.single import extract_once

    if not (root := os.getenv("RAG_TRIAL_ROOT")):
        pytest.skip("set RAG_TRIAL_ROOT to trial_ad209/recheck")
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
    request = Request(
        schema_version="1.0",
        target="export",
        documents=(revision,),
        config_digest=fingerprint(VERSION),
    )
    with pytest.raises(PermissionError, match="inactive or unreviewed result"):
        jobs.submit(request)
    assert not jobs.list_status()
    grant = tmp_path / "one.active"
    with pytest.raises(PermissionError, match="inactive or unreviewed result"):
        extract_once(
            tmp_path / "single",
            db,
            revision,
            None,
            frozenset(),
            grant=grant,
            client_factory=lambda: pytest.fail("attempted to load credentials"),
        )
    assert not (tmp_path / "single").exists()
    assert not grant.exists() and not grant.with_suffix(".consumed").exists()
