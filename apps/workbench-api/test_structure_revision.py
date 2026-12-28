"""Opt-in replay uses the original PDF and M3 receipt, never a live ledger."""

import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

import pymupdf
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import main
from models import Structure
from rebuild import rebuild
from samples import assemble
from structure_revision import verify_pdf


def test_binding_accepts_pointers_only():
    edit = {"field": "structure", "block_id": "/pages/0/blocks/1"}
    binding = {"kind": "term", "following": ["/pages/0/blocks/2", "/pages/0/blocks/3"]}
    assert Structure(**edit, value=binding).value.kind == "term"
    for bad in [
        dict(binding, text="injected"),
        dict(binding, kind="ignore"),
        dict(binding, following=["../other"]),
    ]:
        with pytest.raises(ValidationError):
            Structure(**edit, value=bad)
    with pytest.raises(ValueError):
        verify_pdf(b"different", SimpleNamespace(document_sha256="0" * 64), {}, [])


def read(path):
    return json.loads(path.read_bytes())


def test_pdf_proof_checks_the_bound_location():
    with pymupdf.open() as doc:
        page = doc.new_page(width=300, height=300)
        page.insert_text((30, 55), "Alpha")
        page.insert_text((30, 155), "Beta")
        data = doc.tobytes()
    original = SimpleNamespace(document_sha256=sha256(data).hexdigest(), pages=[None])
    ev = SimpleNamespace(
        page_idx=0, bbox=(0.05, 0.1, 0.55, 0.25), model_dump=lambda **kw: {}
    )
    b = SimpleNamespace(evidence=ev, content="Alpha", model_dump=lambda **kw: {})
    assert (
        verify_pdf(data, original, {"a": b}, ["a"])["a"]["pdf_text"].strip() == "Alpha"
    )
    b.content = "Beta"
    with pytest.raises(ValueError):
        verify_pdf(data, original, {"a": b}, ["a"])


@pytest.fixture
def case(tmp_path):
    if "WB_STRUCTURE_CASE" not in os.environ:
        pytest.skip("requires local PDF, M3 and revision case")
    path = Path(os.environ["WB_STRUCTURE_CASE"])
    m1 = read(path / "acceptance/m1.json")["documents"][0]
    pdf = Path(m1["sources"][0]["path"])
    trial = tmp_path / "trial"
    root = copytree(path / "acceptance/m3" / m1["sha256"], trial / "m3" / m1["sha256"])
    (trial / "m1.json").write_text(json.dumps({"documents": [m1]}), encoding="utf8")
    prior = read(path / "verified.json")
    patch = read(path / "patch-v2.json")
    summary = SimpleNamespace(id=m1["sha256"], result_sha256=patch["result_sha256"])
    original = rebuild((summary, pdf), {}, root)
    for stage, name, key in [
        ("m5", "cleaned", "cleaned"),
        ("m5", "cleaning_log", "log"),
        ("m6", "structured", "structured"),
        ("m6", "semantic_units", "units"),
        ("m7", "quality_report", "report"),
    ]:
        directory = trial / "v2" / stage / summary.id
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (name + ".json")).write_text(
            json.dumps(original[key]), encoding="utf8"
        )
    sample = assemble(
        root,
        None,
        pdf,
        summary.id,
        "v2",
        *(original[k] for k in ("cleaned", "log", "structured", "units", "report")),
    )
    assert json.loads(json.dumps(rebuild(sample, prior["overlay"], root))) == prior
    return path, root, sample, prior, patch


def test_real_structure_controls(case):
    _, root, sample, prior, patch = case
    overlay = {
        **prior["overlay"],
        **{e["block_id"]: {"structure": e["value"]} for e in patch["edits"]},
    }
    # An actual change to a normalized source type must still fail M7.
    key = next(e["block_id"] for e in patch["edits"] if e["value"]["kind"] == "cover")
    wrong = {**overlay, key: {**overlay[key], "type": "header"}}
    failed = rebuild(sample, wrong, root)["report"]
    assert not failed["source_verified"] and failed["status"] == "FAILED"
    assert "source_mismatch" in {i["code"] for i in failed["issues"]}
    assert all(p["decision"] == "block" for p in failed["gate"]["purposes"].values())
    term = next(e for e in patch["edits"] if e["value"]["kind"] == "term")
    a = term["block_id"]
    rev = dict(term["value"], following=list(reversed(term["value"]["following"])))
    with pytest.raises(ValueError):
        rebuild(sample, {**overlay, a: {"structure": rev}}, root)
    with pytest.raises(ValueError):
        rebuild(sample, {**overlay, a: {**overlay[a], "excluded": True}}, root)
    changed = {**overlay, a: {**overlay[a], "content": "9.9"}}
    with pytest.raises(ValueError):
        rebuild(sample, changed, root)
    # A verified footer is no authority to dismiss another footer or boundary.
    folio = next(e["block_id"] for e in patch["edits"] if e["value"]["kind"] == "folio")
    partial = rebuild(sample, {**prior["overlay"], folio: overlay[folio]}, root)
    assert len(partial["report"]["issues"]) == len(prior["report"]["issues"]) - 1
    assert partial["report"]["gate"]["purposes"]["terms"]["decision"] == "block"
    clause = next(e for e in patch["edits"] if e["value"]["kind"] == "clause")
    incomplete = dict(clause["value"], following=clause["value"]["following"][:-1])
    with pytest.raises(ValueError):
        rebuild(
            sample, {**overlay, clause["block_id"]: {"structure": incomplete}}, root
        )


def test_real_structure_api(case, tmp_path, monkeypatch):
    path, root, sample, prior, patch = case
    s = sample[0]
    monkeypatch.setenv("WB_HOME", str(tmp_path))
    monkeypatch.setenv("WB_DB", str(tmp_path / "ledger.sqlite"))
    monkeypatch.setenv("WB_TRIALS", str(root.parents[1]))
    monkeypatch.setattr(main, "docs", {s.id: sample})
    url = "/api/v1/documents/" + s.id

    def command(version):
        return {
            "result_sha256": s.result_sha256,
            "actor": "Automated regression",
            "reason": "Replay evidence",
            "base_version": version,
        }

    def recompute(version):
        response = api.post(url + "/recompute", json=command(version))
        assert response.status_code == 202
        job = api.get(url + "/jobs/" + response.json()["id"]).json()
        assert job["status"] == "succeeded" and job["version"] == version
        ledger = main.app.state.ledger
        with ledger.transaction() as db:
            return ledger._current_artifacts(db, sample, ledger.state(sample, db))

    with TestClient(main.app) as api:
        initial = read(path / "audit.json")[0]["command"]
        assert api.post(url + "/patches", json=initial).status_code == 200
        assert recompute(1) == prior
        assert api.post(url + "/patches", json=patch).status_code == 200
        assert api.post(url + "/patches", json=patch).status_code == 409
        assert all(not v["released"] for v in api.get(url).json()["gate"].values())
        out = recompute(2)
        result = api.get(url).json()
        assert result["version"] == result["gate_version"] == 2
        assert result["quality"] == "PASS" and result["waiver"] is None
        assert result["review"] == "in_review" and api.get(url + "/issues").json() == []
        assert api.get(url + "/preview").status_code == 200
        assert api.get(url + "/pages/1").status_code == 200
        assert (
            out["report"]["gate"]["group_count"] == 0
            and out["report"]["source_verified"]
        )
        assert all(
            v["decision"] == "pass" and v["released"] for v in result["gate"].values()
        )
        assert out["structure"]["resolved"] == prior["report"]["issues"]
        assert out["structure"]["revision"] == 2
        assert out["structured"] == prior["structured"]
        assert all(
            mapping["patch"]["reason"] == patch["reason"]
            and mapping["patch"]["version"] == 2
            for mapping in out["structure"]["bindings"]
        )
        assert set(out["structure"]["proof"]) == {
            k for e in patch["edits"] for k in [e["block_id"], *e["value"]["following"]]
        }

        def coverage(x):
            return Counter(
                json.dumps(src["evidence"], sort_keys=True)
                for u in x["units"]["units"]
                for src in u["sources"]
            )

        assert coverage(out) == coverage(prior)
        terms = [u for u in out["units"]["units"] if u["role"] == "term"]
        assert len(terms) == sum(e["value"]["kind"] == "term" for e in patch["edits"])
        for u in terms:
            assert u["section"] in {s["block"] for s in out["review"]["sections"]}
            assert all(
                out["review"]["membership"][src["block"]]["section"] == u["section"]
                for src in u["sources"]
            )
            assert u["status"] == "ready" and u["term"]
            assert u["text"] == "\n".join(
                [u["number"], *u["term"]["names"], u["term"]["definition"]]
            )
            assert u["id"] in result["gate"]["terms"]["released"]
        audit = api.get(url + "/audit").json()
        main.app.state.versions.restore()
        assert api.get(url).json() == result
        rollback = dict(command(2), edits=audit[-2]["before"])
        assert api.post(url + "/patches", json=rollback).status_code == 200
        assert recompute(3) == prior
        assert api.get(url).json()["quality"] == prior["report"]["status"]
        assert sha256(sample[1].read_bytes()).hexdigest() == s.id
        assert sha256((root / "result.zip").read_bytes()).hexdigest() == s.result_sha256
        if dest := os.getenv("WB_STRUCTURE_EXPORT"):
            for name, obj in {
                "result": result,
                "audit": audit,
                "artifacts": out,
                "rollback": rollback,
                "restored": api.get(url).json(),
                "history": api.get(url + "/audit").json(),
            }.items():
                (Path(dest) / (name + ".json")).write_text(
                    json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8"
                )
