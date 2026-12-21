"""Tests for audited human waiver / override across workbench API and O1 release."""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

import pymupdf
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import deepseek_build
import main as api_main
import ontology_api
from preparation import build as build_prep

from src.ontology.contracts import Request, Revision
from src.ontology.release import fingerprint, read_release


def _make_failed_archive(tmp_path: Path, tag: str = "a") -> tuple[str, str, Path, Path]:
    """Build a verified M3 archive that fails M7 due to a real missed-text empty page."""
    pdf_path = tmp_path / f"doc_{tag}.pdf"
    pdf = pymupdf.open()
    p1 = pdf.new_page(width=595, height=842)
    p1.insert_text((60, 100), f"1 术语和定义 ({tag})", fontsize=14)
    p1.insert_text((60, 140), "1.1 防水板 waterproof board", fontsize=11)
    p1.insert_text((60, 170), "用于隧道防排水的合成高分子卷材。", fontsize=11)
    p1.insert_text((60, 220), "2 技术要求", fontsize=14)
    p1.insert_text((60, 260), "2.1 防水板厚度不应小于 1.5 mm。", fontsize=11)
    p1.insert_text((60, 300), "2.2 排水板应满足抗压强度要求。", fontsize=11)
    p2 = pdf.new_page(width=595, height=842)
    # Real digital body text missed by parser -> guaranteed FAILED empty_page
    p2.insert_text((60, 240), f"Clause 3.1 Missed real body paragraph {tag}.", fontsize=12)
    raw_pdf = pdf.tobytes(deflate=True)
    pdf.close()
    pdf_path.write_bytes(raw_pdf)
    doc_sha = hashlib.sha256(raw_pdf).hexdigest()

    arch = tmp_path / "m3" / tag / doc_sha
    raw_dir = arch / "raw"
    raw_dir.mkdir(parents=True)
    (arch / "original.pdf").write_bytes(raw_pdf)

    p1_blocks = [
        ("paragraph_title", "1 术语和定义", 1, [0.1, 0.10, 0.45, 0.14]),
        ("paragraph_title", "1.1", 2, [0.1, 0.16, 0.18, 0.19]),
        ("text", "防水板 waterproof board", None, [0.1, 0.20, 0.55, 0.23]),
        ("text", "用于隧道防排水的合成高分子卷材。", None, [0.1, 0.24, 0.80, 0.28]),
        ("paragraph_title", "2 技术要求", 1, [0.1, 0.32, 0.40, 0.36]),
        ("text", f"2.1 防水板厚度不应小于 1.5 mm。（批次 {tag}）", None, [0.1, 0.38, 0.80, 0.42]),
        ("text", "2.2 排水板应满足抗压强度要求。", None, [0.1, 0.44, 0.80, 0.48]),
    ]
    sc_blocks, mid_blocks = [], []
    for idx, (btype, text, level, bbox) in enumerate(p1_blocks):
        sc_b = {"type": btype, "content": text, "bbox": bbox}
        mid_b = {
            "type": btype,
            "bbox": bbox,
            "index": idx,
            "content": [{"type": "text", "content": text, "bbox": bbox}],
        }
        if level is not None:
            sc_b["level"] = level
            mid_b["level"] = level
        sc_blocks.append(sc_b)
        mid_blocks.append(mid_b)

    metadata = {
        "producer": {"version": "mineru-test"},
        "document": {"page_count_kind": "physical", "page_count": 2},
    }
    extensions = {
        "mineru": {"parse_mode": "pdf"},
        "docvortex_layout": {
            "pages": [
                {"page_idx": 0, "width_pt": 595.0, "height_pt": 842.0},
                {"page_idx": 1, "width_pt": 595.0, "height_pt": 842.0},
            ]
        },
    }
    sc_bytes = json.dumps(
        {
            "schema": "docvortex.structured",
            "schema_version": "2.0",
            "is_full_document": True,
            "metadata": metadata,
            "extensions": extensions,
            "pages": [
                {"page_idx": 0, "blocks": sc_blocks},
                {"page_idx": 1, "blocks": []},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    mid_bytes = json.dumps(
        {
            "schema": "docvortex.middle",
            "schema_version": "2.0",
            "is_full_document": True,
            "metadata": metadata,
            "extensions": extensions,
            "pages": [
                {"page_idx": 0, "blocks": mid_blocks},
                {"page_idx": 1},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    (raw_dir / "structured_content.json").write_bytes(sc_bytes)
    (raw_dir / "middle_json.json").write_bytes(mid_bytes)
    (raw_dir / "markdown.md").write_bytes(b"")
    zip_path = arch / "result.zip"
    with ZipFile(zip_path, "w") as zf:
        zf.writestr("structured_content.json", sc_bytes)
        zf.writestr("middle_json.json", mid_bytes)
        zf.writestr("markdown.md", b"")
    res_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (arch / "record.json").write_text(
        json.dumps(
            {
                "sha256": doc_sha,
                "parse_status": "success",
                "page_count": 2,
                "preflight_level": "PASS",
            }
        ),
        encoding="utf-8",
    )
    return doc_sha, res_sha, pdf_path, arch


def _seed_doc(ledger_path: Path, doc_sha: str, res_sha: str, pdf_path: Path, arch: Path):
    row = {
        "document_id": doc_sha,
        "result_sha256": res_sha,
        "pages": 2,
        "name": pdf_path.name,
        "pdf_path": str(pdf_path),
        "archive_path": str(arch),
    }
    blob = build_prep(row)
    checksum = hashlib.sha256(blob).hexdigest()
    with closing(sqlite3.connect(ledger_path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "INSERT OR IGNORE INTO assets(document_id,name,pdf_path,byte_size,pages,origin) VALUES(?,?,?,?,?,'upload')",
            (doc_sha, pdf_path.name, str(pdf_path), pdf_path.stat().st_size, 2),
        )
        db.execute(
            "INSERT INTO parse_tasks(id,document_id,status,route,created_at,updated_at,result_sha256) VALUES(?,?,?,?,?,?,?)",
            (
                f"task-{res_sha[:8]}",
                doc_sha,
                "succeeded",
                "{}",
                "2026-12-21T00:00:00Z",
                "2026-12-21T00:00:00Z",
                res_sha,
            ),
        )
        db.execute(
            "INSERT INTO candidates(document_id,result_sha256,task_id,archive_path) VALUES(?,?,?,?)",
            (doc_sha, res_sha, f"task-{res_sha[:8]}", str(arch)),
        )
        db.execute(
            "INSERT INTO preparations(document_id,result_sha256,status,artifacts,checksum) VALUES(?,?,'ready',?,?)",
            (doc_sha, res_sha, blob, checksum),
        )
        db.execute(
            "INSERT INTO active_results VALUES(?,?) ON CONFLICT(document_id) DO UPDATE SET result_sha256=excluded.result_sha256",
            (doc_sha, res_sha),
        )


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("WB_TRIALS", raising=False)
    monkeypatch.delenv("WB_BENCH", raising=False)
    home = tmp_path / "home"
    db_path = tmp_path / "workbench.sqlite"
    monkeypatch.setenv("WB_HOME", str(home))
    monkeypatch.setenv("WB_DB", str(db_path))
    monkeypatch.setattr(api_main, "docs", {})
    doc_sha, res_sha, pdf_path, arch = _make_failed_archive(tmp_path, "a")

    with TestClient(api_main.app, base_url="http://127.0.0.1:8546") as client:
        _seed_doc(db_path, doc_sha, res_sha, pdf_path, arch)
        api_main.app.state.versions.restore()
        yield client, db_path, doc_sha, res_sha, pdf_path, arch


def _cmd(res_sha: str, version: int, **extra):
    return {
        "result_sha256": res_sha,
        "base_version": version,
        "actor": "审核员甲",
        "reason": "已人工核对第2页空页原因，仅放行第1页已核对非排除单元",
        **extra,
    }


def test_waiver_full_lifecycle_and_invalidation(env, monkeypatch):
    client, db_path, doc_sha, res_sha, _, _ = env
    base = f"/api/v1/documents/{doc_sha}"

    # 1. Initially FAILED and unwaived
    summary = client.get(base).json()
    assert summary["quality"] == "FAILED"
    assert summary["waiver"] is None
    assert all(g["decision"] == "block" and g["released"] == [] for g in summary["gate"].values())

    # Cannot waive while pending
    r = client.post(
        base + "/waiver",
        json=_cmd(res_sha, 0, items=["empty_page: P2 无块"], purposes=["terms", "rag", "cq"], confirmed=True),
    )
    assert r.status_code == 422

    # 2. Enter review and approve WITHOUT waiver -> still strictly blocked downstream!
    assert client.post(base + "/review", json=_cmd(res_sha, 0, review="in_review")).status_code == 200
    assert client.post(base + "/review", json=_cmd(res_sha, 1, review="approved")).status_code == 200
    approved = client.get(base).json()
    assert approved["review"] == "approved"
    assert approved["quality"] == "FAILED"
    assert approved["version"] == 2 and approved["gate_version"] == 2

    req_v2 = Request(
        schema_version="1.0",
        target="terms",
        documents=(Revision(document_sha256=doc_sha, result_sha256=res_sha, version=2),),
        config_digest=fingerprint({}),
    )
    with pytest.raises(PermissionError, match="stale or unapproved revision"):
        read_release(db_path, req_v2)

    assert (
        client.post(
            "/api/v1/ontology/builds",
            json={
                "target": "terms",
                "documents": [{"document_sha256": doc_sha, "result_sha256": res_sha, "version": 2}],
            },
        ).status_code
        == 409
    )

    # 3. Grant audited waiver on approved FAILED document
    w_resp = client.post(
        base + "/waiver",
        json=_cmd(
            res_sha,
            2,
            items=["empty_page: P2 无块"],
            purposes=["terms", "rag", "cq"],
            confirmed=True,
        ),
    )
    assert w_resp.status_code == 200
    assert w_resp.json() == {"version": 3, "review": "approved", "gate_version": 3}

    waived = client.get(base).json()
    # Original M7 machine conclusion MUST be preserved!
    assert waived["quality"] == "FAILED"
    assert all(g["decision"] == "block" and g["released"] == [] for g in waived["gate"].values())
    assert waived["waiver"] is not None
    assert waived["waiver"]["actor"] == "审核员甲"
    assert waived["waiver"]["version"] == 3
    assert waived["waiver"]["gate_version"] == 3
    assert waived["waiver"]["result_sha256"] == res_sha
    assert waived["waiver"]["items"] == ["empty_page: P2 无块"]
    assert len(waived["waiver"]["released"]["terms"]) == 1
    assert len(waived["waiver"]["released"]["rag"]) >= 2
    assert len(waived["waiver"]["released"]["cq"]) >= 2

    # Candidate endpoint also exposes waiver cleanly without mutating M7 gate
    cands = client.get(f"/api/v1/assets/{doc_sha}/versions").json()
    assert cands[0]["quality"] == "FAILED"
    assert cands[0]["waiver"]["reason"] == waived["waiver"]["reason"]

    # Audit event chain records structured waiver event
    events = client.get(base + "/audit").json()
    assert events[-1]["action"] == "waiver"
    assert events[-1]["version"] == 3
    assert events[-1]["command"]["confirmed"] is True

    # 4. Downstream O1 read_release and /ontology builds now succeed!
    req_v3 = Request(
        schema_version="1.0",
        target="export",
        documents=(Revision(document_sha256=doc_sha, result_sha256=res_sha, version=3),),
        config_digest=fingerprint({}),
    )
    materials = read_release(db_path, req_v3)
    assert materials
    assert any("terms" in m.purposes for m in materials)
    assert any({"rag", "cq"} <= set(m.purposes) for m in materials)

    build_resp = client.post(
        "/api/v1/ontology/builds",
        json={
            "target": "terms",
            "documents": [{"document_sha256": doc_sha, "result_sha256": res_sha, "version": 3}],
        },
    )
    assert build_resp.status_code == 202
    build_id = build_resp.json()["build_id"]
    api_main.app.state.ontology.pool.submit(lambda: None).result(timeout=15)
    report = client.get(f"/api/v1/ontology/builds/{build_id}/report").json()
    assert len(report["outputs"][0]["items"]) >= 1

    # Mocked DeepSeek route also passes read_release gate (never calls external API!)
    from pydantic import SecretStr

    fake_submit = Mock(return_value={"build_id": "offline-waived"})
    monkeypatch.setattr(deepseek_build, "submit", fake_submit)
    monkeypatch.setattr(ontology_api, "credential", lambda: SecretStr("offline-token"))
    ds_resp = client.post(
        "/api/v1/ontology/deepseek",
        json={
            "target": "cq",
            "documents": [{"document_sha256": doc_sha, "result_sha256": res_sha, "version": 3}],
        },
        headers={"Origin": "http://127.0.0.1:8546", "X-Authorize": "deepseek-v4-pro-once"},
    )
    assert ds_resp.status_code == 202
    fake_submit.assert_called_once()

    # 5. Revoke waiver -> immediately re-blocks downstream and records audit event
    rev_resp = client.post(base + "/waiver/revoke", json=_cmd(res_sha, 3, reason="撤销重新核查"))
    assert rev_resp.status_code == 200
    assert rev_resp.json() == {"version": 4, "review": "approved", "gate_version": 4}
    assert client.get(base).json()["waiver"] is None
    assert client.get(base + "/audit").json()[-1]["action"] == "revoke_waiver"

    req_v4 = Request(
        schema_version="1.0",
        target="terms",
        documents=(Revision(document_sha256=doc_sha, result_sha256=res_sha, version=4),),
        config_digest=fingerprint({}),
    )
    with pytest.raises(PermissionError, match="stale or unapproved revision"):
        read_release(db_path, req_v4)

    # 6. Exclude a block -> recompute -> waive -> excluded unit MUST NOT be released!
    # Also test: patching invalidates any active waiver, recomputing invalidates waiver!
    assert (
        client.post(
            base + "/waiver",
            json=_cmd(res_sha, 4, items=["empty_page: P2 无块"], purposes=["rag", "cq"], confirmed=True),
        ).status_code
        == 200
    )
    assert client.get(base).json()["waiver"] is not None
    # Patch block /pages/0/blocks/6 (2.2 排水板...) -> excluded=True invalidates waiver
    p_resp = client.post(
        base + "/patches",
        json=_cmd(
            res_sha,
            5,
            edits=[{"block_id": "/pages/0/blocks/6", "field": "excluded", "value": True}],
        ),
    )
    assert p_resp.status_code == 200
    after_patch = client.get(base).json()
    assert after_patch["waiver"] is None
    assert after_patch["version"] == 6 and after_patch["gate_version"] == 5

    # Cannot waive while stale (before recompute)
    assert (
        client.post(
            base + "/waiver",
            json=_cmd(res_sha, 6, items=["empty_page: P2 无块"], purposes=["rag", "cq"], confirmed=True),
        ).status_code
        == 422
    )

    # Recompute M5-M7
    rec = client.post(base + "/recompute", json=_cmd(res_sha, 6))
    assert rec.status_code == 202
    assert client.get(base + "/jobs/" + rec.json()["id"]).json()["status"] == "succeeded"

    # Workflow B: waive while in_review (v6->v7), then approve (v7->v8)
    assert (
        client.post(
            base + "/waiver",
            json=_cmd(res_sha, 6, items=["empty_page: P2 无块"], purposes=["rag", "cq"], confirmed=True),
        ).status_code
        == 200
    )
    assert client.post(base + "/review", json=_cmd(res_sha, 7, review="approved")).status_code == 200
    after_approve = client.get(base).json()
    assert after_approve["waiver"]["version"] == 8
    assert after_approve["waiver"]["gate_version"] == 8

    req_v8 = Request(
        schema_version="1.0",
        target="cq",
        documents=(Revision(document_sha256=doc_sha, result_sha256=res_sha, version=8),),
        config_digest=fingerprint({}),
    )
    mats_v8 = read_release(db_path, req_v8)
    # Excluded block 6 ("2.2 排水板...") MUST NOT appear in released materials!
    assert all("排水板" not in m.unit.text for m in mats_v8)
    assert any("防水板厚度" in m.unit.text for m in mats_v8)

    # Recomputing again auto-invalidates the active waiver
    rec2 = client.post(base + "/recompute", json=_cmd(res_sha, 8))
    assert rec2.status_code == 202
    assert client.get(base).json()["waiver"] is None
    with pytest.raises(PermissionError, match="stale or unapproved revision"):
        read_release(db_path, req_v8)


def test_tampered_waiver_in_heads_rejected_by_release(env):
    client, db_path, doc_sha, res_sha, _, _ = env
    base = f"/api/v1/documents/{doc_sha}"
    assert client.post(base + "/review", json=_cmd(res_sha, 0, review="in_review")).status_code == 200
    assert client.post(base + "/review", json=_cmd(res_sha, 1, review="approved")).status_code == 200

    # Forge a waiver directly in SQLite heads without any audit event
    batch = f"{doc_sha}:{res_sha}"
    with closing(sqlite3.connect(db_path)) as db, db:
        raw = db.execute("SELECT state FROM heads WHERE batch=?", (batch,)).fetchone()[0]
        state = json.loads(raw)
        state["summary"]["waiver"] = {
            "actor": "forger",
            "reason": "bypass",
            "at": "2026-12-21T00:00:00+00:00",
            "items": ["empty_page"],
            "purposes": ["terms", "rag", "cq"],
            "released": {"terms": [], "rag": [], "cq": []},
            "version": 2,
            "gate_version": 2,
            "result_sha256": res_sha,
        }
        db.execute("UPDATE heads SET state=? WHERE batch=?", (json.dumps(state), batch))

    req = Request(
        schema_version="1.0",
        target="cq",
        documents=(Revision(document_sha256=doc_sha, result_sha256=res_sha, version=2),),
        config_digest=fingerprint({}),
    )
    with pytest.raises(PermissionError, match="invalid waiver"):
        read_release(db_path, req)
