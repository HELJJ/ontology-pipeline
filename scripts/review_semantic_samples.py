"""Exercise M6 on additional real physical-layout packages without M3 receipts."""

import argparse
import json
from collections import Counter
from pathlib import Path

from scripts.review_cleaner_samples import samples
from src.common.schemas import Document, Page, PrintedCandidate, Section
from src.step1_ingest.parsers.pdf.normalizer import _relations
from src.step1_ingest.processing.semantic_units import build_semantic_units
from src.step1_ingest.processing.text_cleaner import clean_document


def physical_samples(benchmark, acceptance):
    seen = {
        p.parent.parent.name
        for p in (acceptance / "m3").glob("*/normalized/document.json")
    }
    reports = {
        r["sha256"]: r
        for r in json.loads((acceptance / "m1.json").read_bytes())["documents"]
    }
    for name, items in samples(benchmark, seen):
        middle = json.loads(
            (benchmark / "runs" / name / "mineru/middle_json.json").read_bytes()
        )
        meta = middle["metadata"]
        if meta["document"]["page_count_kind"] != "physical":
            continue
        blocks = list(items)
        evidence = blocks[0].evidence
        record = reports[evidence.document_sha256]
        layout = middle["extensions"]["docvortex_layout"]["pages"]
        pages = [
            Page(physical_page=i + 1, blocks=[], **size)
            for i, size in enumerate(layout)
        ]
        for b in blocks:
            p = pages[b.evidence.page_idx]
            p.blocks.append(b)
            if b.type == "page_number":
                p.printed_candidates.append(
                    PrintedCandidate(text=b.content, evidence=b.evidence)
                )
        yield (
            name,
            Document(
                schema_version="1.0",
                document_sha256=evidence.document_sha256,
                result_sha256=evidence.result_sha256,
                page_count=record["page_count"],
                producer_version=meta["producer"]["version"],
                parse_mode=middle["extensions"]["mineru"]["parse_mode"],
                preflight_level=record["preflight_level"],
                pages=pages,
                sections=[
                    Section(title=b.content, level=b.level, evidence=b.evidence)
                    for b in blocks
                    if b.type in {"doc_title", "paragraph_title"}
                ],
                continuations=_relations(pages),
            ),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("benchmark", type=Path)
    parser.add_argument("acceptance", type=Path)
    args = parser.parse_args()
    for name, doc in physical_samples(args.benchmark, args.acceptance):
        for mode in ("legacy", "v2"):
            cleaned = clean_document(doc, mode)
            data = build_semantic_units(cleaned)
            print(
                name,
                mode,
                len(doc.pages),
                sum(len(p.blocks) for p in doc.pages),
                Counter(u["status"] for u in data["units"]),
            )
            for e in data["relations"]:
                if e["decision"] == "join":
                    print(e["previous"], e["current"], e["reasons"][-1])
