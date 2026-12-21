import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

import main
import samples
from ledger import Ledger
from upload import Candidate, NormalizedResult


def test_empty_contract(tmp_path, monkeypatch):
    monkeypatch.delenv("WB_TRIALS", raising=False)
    monkeypatch.delenv("WB_DB", raising=False)
    monkeypatch.setenv("WB_HOME", str(tmp_path))
    monkeypatch.setattr(main, "docs", samples.load())
    with TestClient(main.app) as client:
        assert main.app.state.ledger.path == tmp_path / "ledger.sqlite3"
        assert client.get("/api/v1/documents").json() == {"items": [], "total": 0}
        assert [
            e["engine"] for e in client.get("/api/v1/engines").json() if e["selectable"]
        ] == ["mineru"]
        assert client.get("/api/v1/tasks?limit=101").status_code == 422
        assert client.post("/api/v1/batches").status_code == 422
        assert client.get("/api/v1/assets").status_code == 200
        with main.app.state.ledger.transaction() as db:
            assert db.execute("PRAGMA user_version").fetchone() == (2,)
            for table in ("assets", "batches", "parse_tasks", "attempts", "candidates"):
                assert not db.execute(f"SELECT * FROM {table}").fetchall()


def test_newer_database(tmp_path):
    path = tmp_path / "new.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=3")
    db.close()
    with pytest.raises(RuntimeError):
        Ledger(path)


real = pytest.mark.skipif(not main.docs, reason="requires local trial artifacts")


@real
def test_unpaired_and_isolation(monkeypatch):
    monkeypatch.delenv("WB_BENCH", raising=False)
    docs = samples.load()
    assert docs.keys() == main.docs.keys()
    assert all(
        b.source == "mineru"
        for _, _, pages, _ in docs.values()
        for p in pages
        for b in p.blocks
    )
    first = next(iter(docs))
    read = samples.read

    def unavailable(path):
        if first in path.parts:
            raise OSError("unavailable archive")
        return read(path)

    monkeypatch.setattr(samples, "read", unavailable)
    assert samples.load().keys() == docs.keys() - {first}


@real
def test_migration_and_digest(tmp_path, monkeypatch):
    sample = next(iter(main.docs.values()))
    summary, pdf, *_ = sample
    key, digest = summary.id, summary.result_sha256
    path = tmp_path / "test.sqlite3"
    monkeypatch.setenv("WB_DB", str(path))
    with TestClient(main.app) as client:
        url = f"/api/v1/documents/{key}/review"
        data = {
            "base_version": 0,
            "actor": "pytest",
            "reason": "review",
            "review": "in_review",
        }
        assert client.post(url, json=data).status_code == 422
        assert client.post(url, json=dict(data, result_sha256=key)).status_code == 409
        assert (
            client.post(url, json=dict(data, result_sha256=digest)).status_code == 200
        )
        assert (
            client.post(
                "/api/v1/tasks", json={"document_id": key, "engine": "docling"}
            ).status_code
            == 422
        )
        with pdf.open("rb") as f:
            assert (
                client.post(
                    "/api/v1/batches",
                    files=[("files", (pdf.name, f, "application/pdf"))],
                ).status_code
                == 201
            )
        ledger = main.app.state.ledger
        assert ledger.register(main.docs).keys() == main.docs.keys()
        with ledger.transaction() as db:
            assert db.execute("SELECT count(*) FROM candidates").fetchone()[0] >= len(
                main.docs
            )
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("UPDATE candidates SET archive_path=''")
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("DELETE FROM candidates")
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("INSERT OR REPLACE INTO candidates SELECT * FROM candidates")
            # Replay this real audit entry in a pre-migration database.
            event = json.loads(db.execute("SELECT event FROM events").fetchone()[0])
            del event["command"]["result_sha256"]
    old = tmp_path / "old.sqlite3"
    with sqlite3.connect(old) as db:
        db.execute(
            "CREATE TABLE events(seq INTEGER PRIMARY KEY,batch TEXT NOT NULL,event TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO events VALUES(1,?,?)", (key + ":" + digest, json.dumps(event))
        )
    db.close()
    migrated = Ledger(old).audit(sample)
    assert migrated == ledger.audit(sample)
    assert Ledger(old).audit(sample) == migrated


@real
def test_readable_without_release(tmp_path):
    from datetime import datetime, timezone

    s, _, pages, _ = next(iter(main.docs.values()))
    ledger = Ledger(tmp_path / "m3.sqlite3")
    assert ledger.register({}) == {}
    with ledger.transaction() as db:
        assert db.execute(
            "SELECT 1 FROM candidates WHERE document_id=? AND result_sha256=?",
            (s.id, s.result_sha256),
        ).fetchone()
        assert not db.execute("SELECT * FROM active_results").fetchall()
    result = NormalizedResult(
        document_id=s.id,
        result_sha256=s.result_sha256,
        engine="mineru",
        pages=s.pages,
        blocks=sum(b.source == "mineru" for p in pages for b in p.blocks),
        readable=True,
        error=None,
    )
    row = Candidate(
        result=result,
        task_id=None,
        created_at=datetime.now(timezone.utc),
        active=False,
        version=0,
        quality=None,
        review=None,
        gate_version=None,
        gate=None,
    )
    assert row.result.readable and row.gate is None
    if any(p.released for p in (s.gate.terms, s.gate.rag, s.gate.cq)):
        with pytest.raises(ValueError):
            Candidate(**{**row.model_dump(), "gate": s.gate})


def test_ingress_before_spooling(tmp_path, monkeypatch):
    monkeypatch.delenv("WB_TRIALS", raising=False)
    monkeypatch.delenv("WB_DB", raising=False)
    monkeypatch.setenv("WB_HOME", str(tmp_path))
    monkeypatch.setattr(main, "docs", {})
    with TestClient(main.app) as client:
        assert len(main.app.state.tasks._threads) == 1
        assert main.app.state.engine.receipts == tmp_path / "mineru"
        assert (
            client.post(
                "/api/v1/batches", headers={"content-length": str(514 << 20)}
            ).status_code
            == 413
        )
        monkeypatch.setattr(main, "RESERVE_BYTES", 1 << 62)
        assert client.post("/api/v1/batches").status_code == 413
        assert not (tmp_path / "pdf").exists()
