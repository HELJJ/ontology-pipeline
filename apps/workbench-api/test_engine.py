"""Offline verification against WB_TRIALS and WB_BENCH. Never submit a task."""

import os
import shutil
from pathlib import Path

import pytest
import samples
from fastapi import HTTPException
from mineru_engine import MinerUEngine, _finish, normalize
from mineru_engine_docling import comparison
from pydantic import ValidationError
from upload import ParseRequest, engines


@pytest.fixture(params=list(samples.sources()) or [None])
def trial(request):
    if not request.param:
        pytest.skip("requires WB_TRIALS")
    return request.param


def test_route(trial, tmp_path):
    base, key, pdf = trial
    level = samples.read(base / "m3" / key / "record.json")["preflight_level"]
    engine = MinerUEngine(tmp_path)
    for choice in ("auto", "mineru"):
        route = engine.decide(pdf, ParseRequest(document_id=key, engine=choice))
        assert route.requested == choice and route.engine == "mineru"
        assert route.scope == "document" and route.policy == "pdf-v1"
        assert f"M1 {level}" in route.reason and pdf.name not in route.reason
    assert engine.recover(key) is None
    assert not engine.receipts.exists()
    assert [item.engine for item in engines() if item.selectable] == ["mineru"]
    with pytest.raises(ValidationError):
        ParseRequest(document_id=key, engine="docling")


def test_restart_from_existing_receipt(trial, tmp_path):
    base, key, pdf = trial
    record = samples.read(base / "m3" / key / "record.json")
    engine = MinerUEngine(tmp_path)
    marker = engine._reserve(key)
    restarted = MinerUEngine(tmp_path)
    assert restarted.recover(key) is None
    with pytest.raises(HTTPException) as conflict:
        restarted._reserve(key)
    assert conflict.value.status_code == 409
    engine._remember(marker, record, pdf)
    assert restarted.recover(key) == record["task_id"]


@pytest.mark.parametrize("level", ["WARNING", "BLOCKED"])
def test_m1_evidence(tmp_path, level):
    for root in samples.roots():
        if not (root / "m1.json").exists():
            continue
        for doc in samples.read(root / "m1.json")["documents"]:
            pdf = Path(doc["sources"][0]["path"])
            if doc["preflight_level"] != level or not pdf.is_file():
                continue
            request = ParseRequest(document_id=doc["sha256"])
            engine = MinerUEngine(tmp_path)
            if level == "WARNING":
                result = engine.decide(pdf, request)
                assert "WARNING" in result.reason and result.engine == "mineru"
            else:
                with pytest.raises(HTTPException) as error:
                    engine.decide(pdf, request)
                assert error.value.status_code == 422
            return
    pytest.skip("requires matching real M1 input")


def test_archive_to_gate(tmp_path, trial):
    # mineru_engine adds the pipeline root to the workbench import path.
    from src.step1_ingest.processing.quality_checker import check_quality
    from src.step1_ingest.processing.quality_gate import inspect_units
    from src.step1_ingest.processing.semantic_units import project
    from src.step1_ingest.processing.structure_builder import analyze
    from src.step1_ingest.processing.text_cleaner import clean_with_log

    base, key, pdf = trial
    archive = base / "m3" / key
    root = tmp_path / key
    root.mkdir()
    shutil.copyfile(archive / "result.zip", root / "result.zip")
    result = _finish(root, samples.read(archive / "record.json"), pdf)
    assert result.readable and result.document_id == key
    for name in ("markdown.md", "middle_json.json", "structured_content.json"):
        assert (root / "raw" / name).read_bytes() == (
            archive / "raw" / name
        ).read_bytes()
    assert (
        samples.read(root / "manifest.json")["references"]
        == samples.read(archive / "manifest.json")["references"]
    )
    original = normalize(root)
    cleaned, log = clean_with_log(original, "v2")
    structured, review = analyze(cleaned)
    units = project(structured, review)
    units["cleaner_mode"] = "v2"
    report = check_quality(structured, root)
    gate = inspect_units(structured, units, report, original, log, review=review)
    expected = samples.read(base / "v2/m7" / key / "quality_report.json")
    assert report["source_verified"]
    assert (result.pages, result.blocks, result.result_sha256) == (
        expected["pages"],
        expected["blocks"],
        expected["result_sha256"],
    )
    old_failed = [i for i in expected["issues"] if i["severity"] == "FAILED"]
    relaxed_blank = (
        old_failed
        and all(i["code"] == "empty_page" for i in old_failed)
        and all(i["severity"] != "FAILED" for i in report["issues"])
        and any(
            i["code"] in {"verified_blank_page", "verified_non_body_page"}
            for i in report["issues"]
        )
    )
    if relaxed_blank:
        assert report["status"] == "WARNING"
        assert all("empty_page" not in p["reasons"] for p in gate["purposes"].values())
    else:
        assert report["status"] == expected["status"]
        assert gate["purposes"] == expected["gate"]["purposes"]


def test_docling_comparison(trial):
    base, key, pdf = trial
    if not (bench := os.getenv("WB_BENCH")):
        pytest.skip("requires WB_BENCH")
    (run,) = [
        f.parent.parent
        for f in Path(bench).glob("runs/*/docling/meta.json")
        if samples.read(f)["file_name"] == pdf.name
    ]
    pages = comparison(run, pdf, base / "m3" / key)
    blocks = [b for page in pages for b in page]
    assert blocks and all(
        b.source == "docling" and b.middle_path is None for b in blocks
    )
    assert len(blocks) == sum(
        len(item["prov"])
        for group in ("texts", "tables", "pictures")
        for item in samples.read(run / "docling/output.json")[group]
    )
