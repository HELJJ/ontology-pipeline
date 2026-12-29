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


def test_journal_rejects_missing_tail_and_restores_exact_prefix(tmp_path):
    # Empty transport frames exercise backup boundaries, never review actions.
    from src.ontology.o1 import install, log
    from src.storage.fs_utils import digest, encode
    from src.storage.o1_journal import paths, preserve, restore, rows, verify

    base = tmp_path / "workbench-o1"
    source = digest(b"")
    with sqlite3.connect(":memory:") as db:
        db.execute("BEGIN IMMEDIATE")
        install(db)
        from src.storage.o1_journal import enroll

        db.execute("INSERT INTO o1_managed VALUES(?)", (source,))
        enroll(db, (), base)
        prev = None
        for n in (1, 2):
            before = rows(db)
            frame = encode({"seq": n, "previous": prev, "cut": {"source": source}})
            db.execute(
                "INSERT INTO o1_events VALUES(?,?,?)", (source, n, frame.decode())
            )
            preserve(db, before, base)
            prev = digest(frame)
        with pytest.raises((ValueError, KeyError)):
            log(db, source)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM o1_events")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE o1_events SET event=''")
        with sqlite3.connect(":memory:") as stale:
            stale.execute("BEGIN IMMEDIATE")
            install(stale)
            stale.executemany("INSERT INTO o1_events VALUES(?,?,?)", before)
            with pytest.raises(ValueError, match="rollback"):
                verify(stale, base)
            with pytest.raises(ValueError, match="rollback"):
                restore(stale, base)
            journal, backup, marks = paths(base)
            tail = max(journal.glob("*.json"))
            tail.unlink()
            with pytest.raises(ValueError):
                verify(stale, base)
            restore(stale, base, explicit=True)
            assert rows(stale) == rows(db)
            assert stale.execute("SELECT source FROM o1_managed").fetchall() == [
                (source,)
            ]
            (backup / tail.name).write_bytes(b"")
            with pytest.raises(ValueError, match="divergence"):
                verify(stale, base)
            (backup / tail.name).write_bytes(tail.read_bytes())
            (marks / tail.name).write_bytes(b"")
            with pytest.raises(ValueError, match="water"):
                verify(stale, base)


def test_dependencies_and_glyphs(guide):
    import re

    import pymupdf

    from src.ontology.o1 import source_proof
    from src.ontology.o1_rules import (
        check_dependency,
        needs_decision,
        plan,
        project,
        relations,
    )
    from src.storage.fs_utils import lines, read

    doc, _, (meta, data) = guide
    prior, proof, deps = source_proof(doc, meta, data, lines(doc / "reviews.jsonl"))
    units = data["units"]["units"]
    assert {
        d["source"]["order"]: [t["order"] for t in d["targets"]] for d in deps.values()
    } == {
        49: [32, 33],
        52: [53],
        60: [32, 34, 33],
        75: [78],
        97: [32, 35],
        101: [32, 35],
        104: [105],
        111: [112, 113, 114],
    }
    for dep in deps.values():
        with pytest.raises(ValueError):
            check_dependency(dep, None, {})
        if dep["source"]["order"] in (97, 101):
            assert dep["appendices"] == ["D"]
    parsed = doc / "runs" / meta["run_id"] / "parsed"
    raw = read(parsed / "structured_content.json")
    middle = read(parsed / "middle_json.json")
    assert needs_decision(units) == {units[133]["id"]}
    ctx = {
        "cut": {"source": meta["source_sha256"]},
        "prior": prior,
        "proof": proof,
        "dependencies": deps,
        "mandatory": needs_decision(units),
        "approved": False,
        "data": data,
    }
    assert plan(ctx, []) == ({}, {})
    view = project(ctx, [])
    assert "missing_separate_table_decision" in view["exclusions"][81]["reasons"]
    assert "unresolved_dependency" in view["exclusions"][111]["reasons"]
    assert len(read(parsed / "_intermediate/audit.json")["glyphs"]) == 5
    with pymupdf.open(next((doc / "original").glob("*.pdf"))) as pdf:
        count = 0
        for pair in prior.values():
            for loc in pair["locations"]:
                i, j = map(int, loc["path"].split("/")[2::2])
                b = raw["pages"][i]["blocks"][j]
                text = (
                    "".join(x["content"] for x in b.get("captions", []))
                    + b["content"]
                    + "".join(x["content"] for x in b.get("footnotes", []))
                )
                compact = re.sub(r"\s+", "", re.sub("<[^>]*>", "", text))
                assert re.sub(r"\s+", "", pdf[i].get_text()).count(compact) == 1
                count += 1
        assert count == 72
    art = json.loads(json.dumps(data["units"]))
    art["units"][113]["source_text"] = ""
    with pytest.raises(ValueError, match="legend"):
        relations(art, raw, middle)


@pytest.mark.parametrize("other", ["publish", "resolve"])
def test_separation(other):
    from src.ontology.o1_snapshot import sha
    from src.ontology.o1_windows import role_check

    key = sha(b"")
    with pytest.raises(ValueError, match="overlap"):
        role_check(
            {"service_sid": None, "sources": {key: {"decide": [""], other: [""]}}},
            "decide",
            key,
            "",
        )


@pytest.mark.skipif(os.name != "nt", reason="Windows kernel SID")
def test_real_pipe_identity(monkeypatch):
    import threading

    import win32api
    import win32security as sec

    from src.ontology import o1_pipe as pipe

    monkeypatch.setattr(pipe, "PIPE", pipe.PIPE + str(os.getpid()))
    with pipe.managed(sec.OpenProcessToken(win32api.GetCurrentProcess(), 8)) as token:
        sid = sec.ConvertSidToStringSid(
            sec.GetTokenInformation(token, sec.TokenUser)[0]
        )
    with pipe.listener(sid, [sid]) as handle:
        thread = threading.Thread(
            target=pipe.serve,
            args=(
                handle,
                lambda payload, actor, privileged: [
                    actor == sid,
                    payload,
                    " " * 150000,
                ],
            ),
            kwargs={"once": True},
            daemon=True,
        )
        thread.start()
        assert pipe.request({}, sid) == [True, {}, " " * 150000]
        thread.join(3)
        assert not thread.is_alive()


def test_wire_replay_real_guide(guide):
    from src.ontology.o1 import source_proof
    from src.ontology.o1_snapshot import encode, evidence_files, replay_inputs
    from src.storage.fs_utils import lines

    doc, _, (meta, data) = guide
    _, proof, _ = source_proof(doc, meta, data, lines(doc / "reviews.jsonl"))
    files = evidence_files(
        doc,
        {
            "cut": {
                "kind": meta["kind"],
                "run": meta["run_id"],
                "source": meta["source_sha256"],
            },
            "data": data,
            "proof": proof,
        },
    )
    wire, decoded, raw, middle, anchors = replay_inputs(files)
    from src.ontology.o1_rules import repair_map
    from src.ontology.o1_snapshot import SCHEMA, sha, validate_evidence

    cut = {
        "proof": sha(files["authority.json"]),
        "run_digest": sha(encode(meta)),
        "source": meta["source_sha256"],
        "result": meta["result_sha256"],
        "run": meta["run_id"],
        "doc_id": meta["doc_id"],
        "kind": meta["kind"],
        "activation": None,
        "policy": SCHEMA,
        "gate": sha(files["gate.json"]),
        "gate_version": data["report"]["gate"]["version"],
        "structure": data["report"]["gate"]["document_digest"],
    }
    with pytest.raises(ValueError, match="activation missing"):
        validate_evidence(files, cut)
    from src.ontology.o1_rules import later_review, resolution

    # Real timeline only. An old event followed by actual reviews on that same
    # result never demonstrates a separate repair. Neither do pre-existing reviews.
    first = wire["history"][0]
    assert later_review(wire["parent"]["meta"], first, wire["history"]) == (
        "same_run",
        None,
    )
    assert later_review(meta, first, wire["history"]) == ("new_review_required", None)
    assert resolution({"cut": cut, "approved": False}, []) is None
    mapped = repair_map(wire["parent"], decoded, raw, middle, wire["repair_audit"])
    assert len(mapped) == 145 and all(m["targets"] and not m["gaps"] for m in mapped)
    assert mapped[2]["cover_edits"]
    assert len({v["unit"] for m in mapped for v in m["targets"]}) == 144
    assert repair_map(wire["parent"], decoded, raw, middle, {"edits": []})[2]["gaps"]
    assert wire == proof and decoded["units"] == data["units"]
    assert len(raw["pages"]) == len(middle["pages"]) == 16
    assert len(anchors) == 56
    uid = data["units"]["units"][29]["id"]
    assert anchors[uid][0]["page"] == 5
    # Corrupt actual block evidence, not a review decision.
    i, j = map(int, anchors[uid][0]["path"].split("/")[2::2])
    raw["pages"][i]["blocks"][j]["bbox"] = []
    with pytest.raises(ValueError, match="raw anchor"):
        validate_evidence(dict(files, **{"raw.json": encode(raw)}), cut)


def test_managed_only_restore(tmp_path):
    from src.ontology.o1 import install
    from src.storage.fs_utils import digest
    from src.storage.o1_journal import (
        enroll,
        managed,
        registration_paths,
        restore,
        verify,
    )

    base = tmp_path / "workbench-o1"
    first, second = digest(b""), digest(b"\n")
    with sqlite3.connect(":memory:") as db, sqlite3.connect(":memory:") as stale:
        db.execute("BEGIN")
        stale.execute("BEGIN")
        install(db)
        for source in (first, second):
            before = managed(db)
            db.execute("INSERT INTO o1_managed VALUES(?)", (source,))
            enroll(db, before, base)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM o1_managed")
        with pytest.raises(ValueError, match="registration"):
            verify(stale, base)
        with pytest.raises(ValueError, match="rollback"):
            restore(stale, base)
        install(stale)
        stale.execute("INSERT INTO o1_managed VALUES(?)", (first,))
        with pytest.raises(ValueError):
            verify(stale, base)
        journal, _, marks = registration_paths(base)
        tail = max(journal.iterdir())
        tail.unlink()
        with pytest.raises(ValueError):
            verify(stale, base)
        restore(stale, base, explicit=True)
        assert managed(stale) == (first, second)
        verify(stale, base)
        with sqlite3.connect(":memory:") as wrong:
            install(wrong)
            wrong.execute("INSERT INTO o1_managed VALUES(?)", (second,))
            with pytest.raises(ValueError):
                restore(wrong, base, explicit=True)
        (marks / tail.name).unlink()
        for operation in (verify, lambda db, b: restore(db, b, explicit=True)):
            with pytest.raises(ValueError):
                operation(stale, base)


@pytest.mark.skipif(os.name != "nt", reason="Windows legacy guard")
def test_guard_blocks_before_and_after_restore(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/workbench-api")
    )
    from fastapi import HTTPException
    from ledger import Ledger

    from src.ontology.o1 import install
    from src.storage import o1_journal as journal
    from src.storage.fs_utils import digest

    base = tmp_path / "workbench-o1"
    source = digest(b"")
    verify = journal.verify
    monkeypatch.setattr(journal, "verify", lambda db, root=base: verify(db, root))
    ledger = Ledger(tmp_path / "test.sqlite")
    ledger.project_storage = True
    with sqlite3.connect(":memory:") as db, sqlite3.connect(":memory:") as stale:
        install(db)
        db.execute("INSERT INTO o1_managed VALUES(?)", (source,))
        journal.enroll(db, (), base)
        stale.execute("BEGIN")
        for phase in ("before", "after", "broken"):
            if phase == "after":
                journal.restore(stale, base, explicit=True)
            if phase == "broken":
                next(journal.registration_paths(base)[1].iterdir()).unlink()
            with pytest.raises(HTTPException) as denied:
                ledger.require_operator(stale, source, None)
            assert denied.value.status_code == 403


@pytest.mark.parametrize("written", [1, 2, 3])
def test_registration_interrupted_before_sqlite_commit(tmp_path, monkeypatch, written):
    from src.ontology.o1 import install
    from src.storage import o1_journal as journal
    from src.storage.fs_utils import digest

    base = tmp_path / "workbench-o1"
    source = digest(b"")
    create = journal._create
    count = 0

    def interrupt(path, payload):
        nonlocal count
        create(path, payload)
        count += 1
        if count == written:
            raise InterruptedError

    monkeypatch.setattr(journal, "_create", interrupt)
    with sqlite3.connect(":memory:") as db:
        install(db)
        db.execute("BEGIN")
        db.execute("INSERT INTO o1_managed VALUES(?)", (source,))
        with pytest.raises(InterruptedError):
            journal.enroll(db, (), base)
        db.rollback()
        db.execute("BEGIN")
        with pytest.raises(ValueError):
            journal.verify(db, base)
        with pytest.raises(ValueError):
            journal.restore(db, base)
        if written < 3:
            with pytest.raises(ValueError):
                journal.restore(db, base, explicit=True)
            assert not journal.managed(db)
        else:
            journal.restore(db, base, explicit=True)
            assert journal.managed(db) == (source,)
            journal.verify(db, base)


def test_cursor_and_freshness_bind_enrollment(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "apps/workbench-api")
    )
    from storage_bridge import cursor

    from src.ontology.o1 import install
    from src.storage.freshness import binding
    from src.storage.fs_utils import digest

    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            PRAGMA user_version=2;
            CREATE TABLE events(seq,batch,event);
            CREATE TABLE heads(batch,state);
            CREATE TABLE active_results(document_id,result_sha256);
            CREATE TABLE preparations(document_id,result_sha256,status);
        """)
        install(db)
        before = cursor(db)
        initial = binding(db)
        source = digest(b"")
        db.execute("INSERT INTO o1_managed VALUES(?)", (source,))
        assert cursor(db)[:-2] == before[:-2] and cursor(db)[-2:] == ((source,), ())
        after = binding(db)
        assert after.pop("o1_managed") and after == initial
