"""Offline O2/O3 input audit. M7 release alone never authorizes an O1 build."""

import json
import os
from hashlib import sha256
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
    baseline = load_chunks(directory, report)
    packer = SectionChunker()
    chunks = packer.chunk(baseline)
    stats = packer.audit(baseline, chunks)
    # Since 628b843 layout-only gaps and sibling clauses can share a chunk.
    # Pin every boundary, source block and unit in release order.
    assert (len(chunks), stats.overlap_units) == (49, 0)
    groups = [[u.id for u in c.units] for c in chunks]
    assert (
        sha256(json.dumps(groups).encode()).hexdigest()
        == "900f2699e9c46d9966e34d12e919dd387b8fc24b8e6122e0aa420784510e1987"
    )
    cache = MiddleJsonArchiveCache(root / "m3")
    citations = [assemble_citation(c, archive_cache=cache) for c in chunks]
    assert all(c.middle_json_verified for c in citations)
    assert {u.unit_id for c in citations for u in c.units} == {
        u["id"] for u in released["rag"]
    }
    trace = [
        [u.unit_id, [s.block for s in u.sources]] for c in citations for u in c.units
    ]
    assert trace == [
        [u["id"], [s["block"] for s in u["sources"]]] for u in released["rag"]
    ]
    assert (
        sha256(json.dumps(trace).encode()).hexdigest()
        == "7aaf18045a94eb7d57e30a7077943fc6619f6e797d1f0125a5d2e782a8a632c1"
    )
    assert sum(len(c.all_sources) for c in citations) == 252


def test_local_preview():
    from scripts.preview_ontology_inputs import preview

    if not (trial := os.getenv("RAG_TRIAL_ROOT")):
        pytest.skip("Set RAG_TRIAL_ROOT to recheck")
    result = "ed15c4258c7d5d004bb872695971e9b797abdaf5a5731039e224553f73494c4c"
    root = Path(trial)
    report = preview(root, KEY, result, "危险范围")
    assert report["mode"] == "offline_m7_preview"
    assert len(report["terms"]) == 9
    assert report["joint_units"] == 82 and report["chunks"] == 46
    assert report["terms"][0]["unit_id"] in report["hits"][0]["units"]
    assert report["terms"][0]["pages"] == [4]
    hit = report["hits"][0]
    assert (
        sha256(json.dumps(hit["units"]).encode()).hexdigest()
        == "1d63460872d3c99407132d328fe6e0a1e5b507950c1f9a0ba4f410d072e919b5"
    )
    directory = root / "v2/m6" / KEY
    units = read_verified(
        directory, root / "v2/m7" / KEY / "quality_report.json", "cq", root / "m3" / KEY
    )
    matched = [u for u in units if u["id"] in hit["units"]]
    assert [u["number"] for u in matched] == ["3", *[f"3.{i}" for i in range(1, 10)]]
    assert hit["sources"] == [
        {"page": s["physical_page"], "block": s["block"]}
        for u in matched
        for s in u["sources"]
    ]
    assert len(hit["sources"]) == 31 and {s["page"] for s in hit["sources"]} == {4, 5}
    assert [s["physical_page"] for s in matched[5]["sources"]] == [4, 4, 4, 5]
    with pytest.raises(PermissionError, match="archive changed"):
        preview(root, KEY, KEY, "危险范围")
