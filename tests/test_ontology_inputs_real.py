"""Offline O2/O3 input audit. M7 release alone never authorizes an O1 build."""

import os
from pathlib import Path

import pytest

from src.step1_ingest.path_b_rag import SectionChunker, load_chunks
from src.step1_ingest.path_b_rag.retriever import (
    MiddleJsonArchiveCache,
    assemble_citation,
)
from src.step1_ingest.processing.quality_gate import read_verified

KEY = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"


def test_standard_inputs():
    if not (trial := os.getenv("RAG_TRIAL_ROOT")):
        pytest.skip("Set RAG_TRIAL_ROOT to recheck")
    root = Path(trial)
    directory = root / "v2/m6" / KEY
    report = root / "v2/m7" / KEY / "quality_report.json"
    released = {
        purpose: read_verified(directory, report, purpose, root / "m3" / KEY)
        for purpose in ("terms", "rag", "cq")
    }
    assert {k: len(v) for k, v in released.items()} == {
        "terms": 9,
        "rag": 114,
        "cq": 82,
    }
    chunks = SectionChunker().chunk(load_chunks(directory, report))
    assert len(chunks) == 84
    cache = MiddleJsonArchiveCache(root / "m3")
    citations = [assemble_citation(c, archive_cache=cache) for c in chunks]
    assert all(c.middle_json_verified for c in citations)
    assert {u.unit_id for c in citations for u in c.units} == {
        u["id"] for u in released["rag"]
    }
    assert sum(len(c.all_sources) for c in citations) == 254


def test_local_preview():
    from scripts.preview_ontology_inputs import preview

    if not (trial := os.getenv("RAG_TRIAL_ROOT")):
        pytest.skip("Set RAG_TRIAL_ROOT to recheck")
    result = "ed15c4258c7d5d004bb872695971e9b797abdaf5a5731039e224553f73494c4c"
    root = Path(trial)
    report = preview(root, KEY, result, "危险范围")
    assert report["mode"] == "offline_m7_preview"
    assert len(report["terms"]) == 9
    assert report["joint_units"] == 82 and report["chunks"] == 80
    assert report["terms"][0]["unit_id"] in report["hits"][0]["units"]
    assert {s["page"] for s in report["hits"][0]["sources"]} == {4}
    with pytest.raises(PermissionError, match="archive changed"):
        preview(root, KEY, KEY, "危险范围")
