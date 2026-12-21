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
    assert {k: len(v) for k, v in released.items()} == {"terms": 9, "rag": 114, "cq": 82}
    chunks = SectionChunker().chunk(load_chunks(directory, report))
    assert len(chunks) == 84
    cache = MiddleJsonArchiveCache(root / "m3")
    citations = [assemble_citation(c, archive_cache=cache) for c in chunks]
    assert all(c.middle_json_verified for c in citations)
    assert {u.unit_id for c in citations for u in c.units} == {
        u["id"] for u in released["rag"]
    }
    assert sum(len(c.all_sources) for c in citations) == 254
