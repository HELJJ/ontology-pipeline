"""Local M7 diagnostics only. Never creates a build, review event or remote call."""

import argparse
import json
from pathlib import Path

from src.ontology.contracts import Unit
from src.ontology.release import digest, require
from src.ontology.terms import grounded_term
from src.step1_ingest.path_b_rag import SectionChunker, load_chunks
from src.step1_ingest.path_b_rag.retriever import (
    MiddleJsonArchiveCache,
    assemble_citation,
)
from src.step1_ingest.path_b_rag.vector_store import bm25
from src.step1_ingest.processing.quality_gate import read_verified


def preview(root: Path, document: str, result: str, query: str):
    if any(
        len(k) != 64 or any(c not in "0123456789abcdef" for c in k)
        for k in (document, result)
    ):
        raise ValueError("expected SHA-256 identifiers")
    archive = root / "m3" / document
    directory = root / "v2/m6" / document
    report = root / "v2/m7" / document / "quality_report.json"
    require(digest(archive / "result.zip") == result, "archive changed")
    before = digest(report)
    purposes = {
        purpose: read_verified(directory, report, purpose, archive)
        for purpose in ("terms", "rag", "cq")
    }
    metadata = json.loads(report.read_bytes())
    require(
        metadata["document_sha256"] == document and metadata["result_sha256"] == result,
        "wrong archive",
    )
    require(
        all(metadata["gate"]["purposes"][p]["decision"] == "pass" for p in purposes),
        "missing M7 release",
    )
    terms = []
    for row in purposes["terms"]:
        unit = Unit.model_validate_json(json.dumps(row))
        labels, definition = grounded_term(unit)
        terms.append(
            {
                "label": labels[0],
                "aliases": labels[1:],
                "definition": definition,
                "unit_id": unit.id,
                "pages": sorted({s.physical_page for s in unit.sources}),
            }
        )
    cq = {u["id"] for u in purposes["cq"]}
    joint = [
        c
        for c in load_chunks(directory, report, doc_dir=archive)
        if c.units[0].id in cq
    ]
    require(joint, "no dual-purpose units")
    chunker = SectionChunker()
    chunks = chunker.chunk(joint)
    chunker.audit(joint, chunks)
    cache = MiddleJsonArchiveCache(root / "m3")
    hits = []
    for hit in bm25(query, chunks, limit=10):
        citation = assemble_citation(hit.chunk, archive_cache=cache)
        require(citation.middle_json_verified, "unverified citation")
        hits.append(
            {
                "text": hit.chunk.text,
                "embed_text": hit.chunk.embed_text,
                "document_title": hit.chunk.document_title,
                "section_titles": hit.chunk.section_titles,
                "low_weight": hit.chunk.low_weight,
                "score": hit.score,
                "units": [u.unit_id for u in citation.units],
                "sources": [
                    {"page": s.physical_page, "block": s.block}
                    for s in citation.all_sources
                ],
            }
        )
    require(
        before == digest(report) and digest(archive / "result.zip") == result,
        "snapshot changed",
    )
    return {
        "mode": "offline_m7_preview",
        "document": document,
        "result": result,
        "report_sha256": before,
        "release_counts": {k: len(v) for k, v in purposes.items()},
        "terms": terms,
        "joint_units": len(joint),
        "chunks": len(chunks),
        "query": query,
        "hits": hits,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("document")
    parser.add_argument("result")
    parser.add_argument("query")
    args = parser.parse_args()
    print(json.dumps(preview(**vars(args)), ensure_ascii=False, indent=2))
