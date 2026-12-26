"""Enable exactly the visually reviewed batch in the local sandbox only."""

import csv
import json
from pathlib import Path

from scripts.m7_trial import OUT, read, rows, run
from src.step1_ingest.path_b_rag.contracts import TrialChunk
from src.step1_ingest.processing.quality_gate import fingerprint

EXPECTED = "0ace3227cda4216c718313c1ea2a7138cc69804fb28d1d9bd3064e3af6a88b84"
AUDIT = Path("data/m7-batch2")


def records(name):
    with (AUDIT / (name + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def verify(chunks):
    if fingerprint(chunks) != EXPECTED:
        raise ValueError("Batch changed; repeat visual review")
    seen = set()
    ids = set()
    for raw in chunks:
        c = TrialChunk.model_validate({k: raw[k] for k in TrialChunk.model_fields})
        if c.export() != raw or c.chunk_id in ids or c.text != c.embed_text:
            raise ValueError("Altered trial export")
        ids.add(c.chunk_id)
        for j, u in enumerate(c.units):
            if u.id in seen or (j and u.order != c.units[j - 1].order + 1):
                raise ValueError("Overlap or gap")
            seen.add(u.id)
    if seen != {r["单元ID"] for r in records("单元判定") if r["判定"] == "准入"}:
        raise ValueError("Coverage mismatch")
    if ids != {r["切块ID"] for r in records("切块清单")}:
        raise ValueError("Manifest mismatch")
    samples = records("原图抽查")
    if len(samples) != 19 or any(
        s["切块ID"] not in ids or s["结论"] != "相符" for s in samples
    ):
        raise ValueError("Review incomplete")
    return len(seen), len(ids)


def enable():
    run()
    chunks = []
    for row in rows:
        n = row["编号"]
        data = (OUT / f"{n}.jsonl").read_text(encoding="utf8").splitlines()
        if data and row["最终"] != "review":
            raise ValueError(n)
        chunks.extend(json.loads(x) for x in data)
    print(verify(chunks))
    dest = OUT.parent / "local-partial.json"
    temp = dest.with_suffix(".pending")
    temp.write_text(json.dumps(chunks, ensure_ascii=False), encoding="utf8")
    verify(read(temp))
    temp.replace(dest)
    print(dest, verify(read(dest)), EXPECTED)


if __name__ == "__main__":
    enable()
