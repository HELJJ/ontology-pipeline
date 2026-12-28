"""Recompute decisions using only the document tree and the pinned gate code."""

import pymupdf

from src.step1_ingest.parsers.word.normalizer import ooxml_paragraphs
from src.step1_ingest.path_b_rag.chunker import p0_chunks
from src.step1_ingest.path_b_rag.contracts import RagChunk

from .fs_utils import check, digest, encode, read


def inputs(original, run, kind, source):
    if kind == "docx":
        return ["\n".join(ooxml_paragraphs(original))], None
    with pymupdf.open(original) as pdf:
        pages = [page.get_text() for page in pdf]
        if kind != "repair":
            return pages, None
        crops = run / "crops"
        for i, page in enumerate(pdf):
            if not pages[i].strip():
                cache = read(crops / f"{i + 1}.json")
                check(
                    cache["pdf"] == source
                    and cache["image"] == digest(page.get_pixmap(dpi=180).tobytes()),
                    "page cache",
                    i,
                )
                pages[i] = "\n".join(row[1] for row in cache["lines"] if row[2] > 0.85)
        if not (crops / "crop_ocr.json").exists():
            return pages, None
        ocr = {}
        for key, row in read(crops / "crop_ocr.json").items():
            page = pdf[row["page"] - 1]
            w, h = page.rect.width, page.rect.height
            a, b, c, d = row["bbox"]
            clip = pymupdf.Rect(
                max(0, a * w - 4),
                max(0, b * h - 4),
                min(w, c * w + 4),
                min(h, d * h + 4),
            )
            check(
                digest(page.get_pixmap(dpi=240, clip=clip).tobytes()) == row["image"],
                "crop cache",
                key,
            )
            ocr[key] = row["text"]
        return pages, ocr


def check_policy(doc, run, manifest, meta, artifact, report, chunks):
    source = meta["source_sha256"]
    (origin,) = (o for o in manifest["originals"] if o["source_sha256"] == source)
    rag = report["gate"]["purposes"]["rag"]
    if rag["decision"] == "pass":
        check(
            meta["kind"] == "baseline"
            and [u["id"] for c in chunks for u in c["units"]] == rag["released"],
            "strict release",
        )
        for c in chunks:
            model = RagChunk.model_validate({k: c[k] for k in RagChunk.model_fields})
            check(encode(model.export()) == encode(c), "strict export")
        return
    if rag["decision"] == "block":
        check(not chunks, "blocked chunks")
        return
    check(rag["decision"] == "review", "unrecognized gate")
    original = (
        doc / "original" / (source + (".docx" if meta["kind"] == "docx" else ".pdf"))
    )
    pages, ocr = inputs(original, run, meta["kind"], source)
    try:
        packed = p0_chunks(artifact, report, origin["filename"], pages, ocr_blocks=ocr)
    except PermissionError:
        check(not chunks, "fatal S4 policy", doc)
        return
    check(
        encode([c.export() for c in packed]) == encode(chunks),
        "S4 selection, policy or chunk mismatch",
        doc,
    )
