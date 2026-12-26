"""Build a local revision from verified M3 evidence. Never write to the trial tree."""

import sys
from hashlib import sha256
from pathlib import Path

from samples import check, source_dir

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.common.schemas import Section
from src.step1_ingest.parsers.pdf.normalizer import normalize
from src.step1_ingest.processing.quality_checker import check_quality
from src.step1_ingest.processing.quality_gate import fingerprint, inspect_units
from src.step1_ingest.processing.semantic_units import project
from src.step1_ingest.processing.structure_builder import analyze, ref
from src.step1_ingest.processing.text_cleaner import clean_with_log

from structure_revision import revise


def rebuild(sample, overlay, root=None):
    summary, pdf, *_ = sample
    root = root or source_dir(summary.id, summary.result_sha256)
    pdf_bytes = pdf.read_bytes()
    check(sha256(pdf_bytes).hexdigest() == summary.id)
    original = normalize(root)
    check(
        original.document_sha256 == summary.id
        and original.result_sha256 == summary.result_sha256
    )
    revised = original.model_copy(deep=True)
    revised.sections = []
    excluded = set()
    for page in revised.pages:
        for b in page.blocks:
            key = ref(b.evidence)
            fields = overlay.get(key, {})
            if fields.get("excluded"):
                excluded.add(key)
            for field in ("content", "type", "level"):
                if field in fields:
                    setattr(b, field, fields[field])
            if b.type in {"doc_title", "paragraph_title"}:
                revised.sections.append(
                    Section(title=b.content, level=b.level, evidence=b.evidence)
                )

    cleaned, log = clean_with_log(revised, "v2")
    structured, review = analyze(cleaned)
    units = project(structured, review)
    units["cleaner_mode"] = "v2"
    # Keep physical coverage and evidence even for an excluded part of a merged unit.
    for unit in units["units"]:
        if any(s["block"] in excluded for s in unit["sources"]):
            unit["status"] = "excluded"

    # check_gate replays the unedited ZIP. Here the authorized input is ZIP + overlay.
    # Keep both M7 source checks against the *original*, including numeric/negation drift.
    report = check_quality(structured, root)
    check(not any(i["code"] == "source_unreadable" for i in report["issues"]))
    bindings = {k: v["structure"] for k, v in overlay.items() if "structure" in v}
    extra = {}
    if bindings and report["source_verified"] and report["status"] != "FAILED":
        report, extra["structure"] = revise(
            pdf_bytes, original, structured, units, report, bindings, review
        )
    report["gate"] = {
        "version": "1.0",
        "cleaner_mode": "v2",
        "document_digest": fingerprint(structured.model_dump(mode="json")),
        "semantic_digest": fingerprint(units),
        **inspect_units(structured, units, report, original, log, review=review),
    }
    return {
        **extra,
        "overlay": overlay,
        "cleaned": cleaned.model_dump(mode="json"),
        "log": log,
        "structured": structured.model_dump(mode="json"),
        "review": review,
        "units": units,
        "report": report,
    }
