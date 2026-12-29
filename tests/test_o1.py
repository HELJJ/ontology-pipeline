"""No generated approval events or invented documents. Real tests require a private guide copy."""

import json
import os
import sqlite3
from pathlib import Path

import pytest

from src.ontology.o1_snapshot import _read, build, consume, decode, validate
from src.step1_ingest.processing.rowspan_proof import proven


def test_wire_rejects_duplicate_and_incomplete():
    with pytest.raises(ValueError):
        decode(b'{"id":null,"id":null}\n')
    with pytest.raises(ValueError):
        validate({})
    with pytest.raises(ValueError):
        consume(Path.cwd(), "../")


@pytest.mark.skipif(os.name != "posix", reason="POSIX receiver")
def test_receiver_boundaries(tmp_path):
    private = tmp_path / "snap"
    private.mkdir()
    item = private / "file"
    item.write_bytes(b"")
    item.chmod(0o400)
    with pytest.raises(ValueError):
        _read(private, {"file"})
    private.chmod(0o500)
    try:
        assert _read(private, {"file"}) == {"file": b""}
        redirect = tmp_path / "redirect"
        redirect.symlink_to(private)
        with pytest.raises(OSError):
            _read(redirect, {"file"})
        (tmp_path / "alias").hardlink_to(item)
        with pytest.raises(ValueError):
            _read(private, {"file"})
        with pytest.raises(ValueError):
            _read(private, {"../file"})
    finally:
        private.chmod(0o700)


@pytest.mark.skipif(os.name != "nt", reason="NTFS publisher")
def test_windows_handles(tmp_path):
    from src.ontology.o1_windows import _read as win_read

    f = tmp_path / "empty"
    f.write_bytes(b"")
    assert win_read(f) == b""
    (tmp_path / "alias").hardlink_to(f)
    with pytest.raises(ValueError):
        win_read(f)


@pytest.fixture(scope="module")
def guide():
    if "O1_GUIDE_COPY" not in os.environ:
        pytest.skip("no isolated data")
    from src.storage.fs_utils import ROOT, read
    from src.storage.o1_repair import verify_run

    doc = Path(os.environ["O1_GUIDE_COPY"])
    assert (
        doc.parent == ROOT / "docs"
        and doc.resolve() == doc
        and ROOT.parent.name.startswith("workbench-o1")
    )
    old = read(doc / "current.json")["run_id"]
    candidates = [
        p.name
        for p in (doc / "runs").iterdir()
        if read(p / "run.json").get("ontology_only")
    ]
    (rid,) = candidates
    before = verify_run(doc, old)
    after = verify_run(doc, rid)
    return doc, before, after


def test_real_gate(guide):
    from src.common.schemas import Document
    from src.step1_ingest.processing.quality_gate import analyze, project
    from src.storage.fs_utils import ROOT
    from src.storage.indexer import indexes

    doc, (_, old), (m, new) = guide
    assert old["report"]["gate"]["purposes"]["cq"]["released"] == []
    gate = new["report"]["gate"]
    assert gate["risk_counts"] == {"low": 4}
    assert len(gate["purposes"]["cq"]["released"]) == 56
    assert len(new["units"]["units"][133]["sources"]) == 3
    assert (
        project(*analyze(Document.model_validate(new["structured"])))["units"][133][
            "status"
        ]
        == "review"
    )
    out = indexes(ROOT, only=doc.name, pointer={"run_id": m["run_id"]})
    assert out["chunk_manifest.jsonl"] == out["ontology_manifest.jsonl"] == b""


def test_real_rows(guide):
    _, _, (_, new) = guide
    pages = new["structured"]["pages"]
    left = pages[13]["blocks"][4]["content"]
    right = pages[14]["blocks"][1]["content"]
    assert proven(left, right)
    assert not proven(left.replace('rowspan="2"', 'rowspan="3"', 1), right)
    assert not proven(left, right.replace(">7<", ">8<", 1))
    assert not proven(left, right.replace("序号", "", 1))


def test_review_fails_closed(guide):
    from src.ontology.o1 import _reanchor, active, append, install, log, project, token
    from src.storage.fs_utils import lines

    doc, _, (meta, data) = guide
    s = meta["source_sha256"]
    prior = _reanchor(doc, lines(doc / "reviews.jsonl"), meta, data)
    assert len(prior) == 55
    with sqlite3.connect(":memory:") as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE active_results(document_id,result_sha256)")
        with pytest.raises(ValueError, match="inactive"):
            active(db, s, meta["result_sha256"])
        install(db)
        ctx = {"cut": {"source": s}, "approved": False, "data": data, "prior": prior}
        assert log(db, s) == []
        with pytest.raises(ValueError, match="stale"):
            append(db, ctx, "", "confirm", next(iter(prior)), "", None)
        with pytest.raises(ValueError, match="review current"):
            append(
                db,
                ctx,
                "untrusted",
                "confirm",
                next(iter(prior)),
                "invalid",
                token(ctx, []),
            )
        view = project(ctx, log(db, s))
        assert "unbound_figure_caption" in view["exclusions"][114]["reasons"]
        assert not view["units"] and len(view["exclusions"]) == 144
        with pytest.raises(ValueError, match="empty strict"):
            build(doc, ctx, view, "")
        assert log(db, s) == []


@pytest.mark.parametrize(
    ("page", "field"), [(13, "captions"), (11, "footnotes"), (13, "bbox")]
)
def test_real_artifact_drift(guide, tmp_path, page, field):
    import shutil

    from src.storage.o1_repair import verify_run

    doc, _, (m, _) = guide
    copied = tmp_path / doc.name
    shutil.copytree(doc, copied)
    r = copied / "runs" / m["run_id"]
    path = r / "parsed/structured_content.json"
    raw = json.loads(path.read_bytes())
    assert raw["pages"][page]["blocks"][4][field]
    raw["pages"][page]["blocks"][4][field].clear()
    path.write_text(json.dumps(raw), encoding="utf8")
    with pytest.raises(ValueError, match="artifact drift"):
        verify_run(copied, r.name)


@pytest.mark.skipif(os.name != "nt", reason="Windows workbench")
def test_candidate_registration(guide, tmp_path, monkeypatch):
    from src.ontology.o1 import capture
    from src.ontology.release import _baseline
    from src.storage.fs_utils import sha
    from src.storage.o1_repair import register, verify_run

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/workbench-api")
    )
    from ledger import Ledger
    from version_store import _SELECT, VersionStore

    doc, _, (m, _) = guide
    before = sha(doc / "current.json"), sha(doc / "reviews.jsonl")
    s = m["source_sha256"]
    archive = tmp_path / "archives"
    original = doc / "original" / (s + ".pdf")
    b, data = verify_run(doc, m["parent_run_id"], tmp_path / s)
    ledger = Ledger(tmp_path / "test.sqlite")
    with ledger.transaction() as db:
        db.execute(
            "INSERT INTO assets(document_id,name,pdf_path,byte_size,pages,origin) VALUES(?,?,?,?,?,?)",
            (
                s,
                doc.name,
                str(original),
                original.stat().st_size,
                data["report"]["pages"],
                "trial",
            ),
        )
        with pytest.raises(ValueError, match="unregistered parent"):
            register(db, doc, m["run_id"], archive)
        Ledger.add_candidate(db, s, b["result_sha256"], tmp_path / s)
        for _ in range(2):
            assert register(db, doc, m["run_id"], archive) == m["result_sha256"]
        assert db.execute("SELECT count(*) FROM candidates").fetchone()[0] == 2
        assert not list(db.execute("SELECT * FROM activations"))
        with pytest.raises(ValueError, match="inactive"):
            capture(db, doc)
    with sqlite3.connect(ledger.path) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(_SELECT + " WHERE p.status='ready'").fetchone()
        versions = object.__new__(VersionStore)
        versions.ledger = ledger
        sample = versions._sample(row)
        assert (
            sample[0].result_sha256 == m["result_sha256"]
            and sample[0].gate.cq.decision == "pass"
        )
        with pytest.raises(PermissionError, match="strict O1"):
            _baseline(
                db.execute(
                    "SELECT c.task_id,p.status FROM candidates c JOIN preparations p USING(document_id,result_sha256)"
                ).fetchone(),
                Path(row["archive_path"]),
            )
    assert before == (sha(doc / "current.json"), sha(doc / "reviews.jsonl"))


def test_identity_and_order(guide):
    from src.ontology.o1 import check_identity
    from src.storage.fs_utils import read

    doc, _, (_, data) = guide
    manifest = read(doc / "manifest.json")
    check_identity(manifest, data)
    with pytest.raises(ValueError, match="identity"):
        check_identity(dict(manifest, code=""), data)
    with pytest.raises(ValueError, match="reading order"):
        check_identity(
            manifest, {"units": {"units": list(reversed(data["units"]["units"]))}}
        )
