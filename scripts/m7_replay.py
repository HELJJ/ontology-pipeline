"""Rebuild the independent batch snapshot, writing only beneath ignored local data."""

import json
from pathlib import Path

from scripts.m7_inventory import read, rows
from src.common.schemas import Document
from src.step1_ingest.processing.quality_gate import check_gate

CACHE = Path("data/m7-batch2-sandbox/replay")


def replay(r):
    root = Path(r["归档根"])
    sha = r["SHA256"]
    m6 = root / "v2/m6" / sha
    doc = Document.model_validate(read(m6 / "structured.json"))
    report = check_gate(doc, root / "m3" / sha, read(m6 / "semantic_units.json"))
    if (
        report["gate"]["purposes"]["rag"]["decision"] != r["最终"]
        or report["document_sha256"] != sha
    ):
        raise ValueError(r["编号"])
    (CACHE / (r["编号"] + ".json")).write_text(
        json.dumps(report, ensure_ascii=False), encoding="utf8"
    )
    return r["编号"]


if __name__ == "__main__":
    CACHE.mkdir(parents=True, exist_ok=True)
    print(list(map(replay, rows)))
