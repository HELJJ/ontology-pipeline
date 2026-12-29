"""Stage one original, then commit a verified M3–M7 run with compare-and-swap."""

import shutil
import tempfile
import zipfile
from pathlib import Path

import pymupdf

from src.step1_ingest.parsers.word.normalizer import materialize_docx, ooxml_paragraphs
from src.step1_ingest.path_b_rag.chunker import p0_chunks
from src.step1_ingest.processing.quality_gate import (
    analyze,
    check_gate,
    clean_with_log,
    normalize,
    project,
)

from .fs_utils import LOCK, atomic, check, digest, encode, guard, jsonl, put, read, sha
from .jsonl_backend import publish_run, validate
from .naming import lineage, name
from .policy import inputs
from .publication import invalidate
from .revision import _strict


def stage(store, path, filename=None, *, code="", supersedes=None):
    filename = filename or path.name
    check(
        filename == Path(filename).name and not set(filename).intersection("/\\:\0"),
        "filename",
    )
    ext = Path(filename).suffix.lower()
    check(ext in {".pdf", ".docx"}, "unsupported format")
    source = sha(path)
    with LOCK:
        guard()
        (store.root / "docs").mkdir(parents=True, exist_ok=True)
        existing = store.resolve_doc_id(source_sha256=source)
        if existing:
            return existing, store.get_original_path(existing, source)
        folder = store.root / "incoming" / source
        target = folder / ("original" + ext)
        if (folder / "request.json").exists():
            request = read(folder / "request.json")
            check(
                sha(target) == source
                and (not code or request["code"] == code)
                and (not supersedes or request.get("supersedes") == supersedes),
                "staging drift",
            )
            return request["doc_id"], target
        if ext == ".docx":
            check(
                not filename.startswith("~$") and zipfile.is_zipfile(path), "not a DOCX"
            )
            check(ooxml_paragraphs(path), "empty DOCX")
        else:
            with pymupdf.open(path) as pdf:
                check(pdf.is_pdf and not pdf.needs_pass and len(pdf), "invalid PDF")
                check(pdf.permissions & pymupdf.PDF_PERM_COPY, "restricted PDF")
        key = name({"文件名": filename, "主号": code})
        if store.doc(key).exists():
            key = key[:40] + "_" + source[:12]
        check(not store.doc(key).exists(), "name collision")
        manifest = {
            "doc_id": key,
            "code": code,
            "title": Path(filename).stem,
            "supersedes": None,
            "superseded_by": None,
            "runs": {},
            "reviews_sha256": digest(b""),
            "originals": [
                {
                    "number": "new-" + source,
                    "source_sha256": source,
                    "filename": filename,
                    "is_primary": True,
                    "relation": "primary",
                }
            ],
        }
        if supersedes:
            prior = store.get_manifest(supersedes)
            check(
                not prior.get("superseded_by") and prior["code"] and code,
                "edition conflict",
            )
            lineage([prior, manifest])
            check(manifest["supersedes"] == supersedes, "unconfirmed lineage")
        put(target, path.read_bytes())
        check(sha(target) == source, "source changed")
        put(folder / "request.json", encode(manifest))
        return key, target


def parse(
    store, source, *, archive=None, comparison=None, expected=None, activate=True
):
    """MinerU accepts only verified M3 archives. Docling is comparison evidence."""
    check(len(source) == 64 and all(c in "0123456789abcdef" for c in source), "digest")
    with LOCK, tempfile.TemporaryDirectory() as tmp:
        guard()
        key = store.resolve_doc_id(source_sha256=source)
        fresh = key is None
        if fresh:
            folder = store.root / "incoming" / source
            manifest = read(folder / "request.json")
            key = manifest["doc_id"]
            check(not store.doc(key).exists(), "concurrent name collision")
            (original,) = folder.glob("original.*")
        else:
            manifest = store.get_manifest(key)
            original = store.get_original_path(key, source)
        (origin,) = (
            o
            for o in manifest["originals"]
            if o["source_sha256"] == source and o["is_primary"]
        )
        filename = origin["filename"]
        check(sha(original) == source, "source drift")
        check(not archive or not archive.is_symlink(), "redirected archive")
        word = original.suffix == ".docx"
        named = Path(tmp) / filename
        check(named.parent == Path(tmp), "unsafe original name")
        shutil.copyfile(original, named)
        if word:
            check(archive is None and comparison is None, "OOXML only")
            archive, _ = materialize_docx(named, Path(tmp) / "word")
        check(
            archive
            and archive.name == source
            and not any(p.is_symlink() for p in archive.rglob("*")),
            "M3 archive",
        )
        if not word:
            check(
                read(archive / "record.json").get("task_id") != "offline-derived"
                and "offline_parent"
                not in read(archive / "raw/structured_content.json").get(
                    "extensions", {}
                ),
                "derived archives require verified repair registration",
            )
        doc = normalize(archive)
        result = sha(archive / "result.zip")
        check(
            doc.document_sha256 == source and doc.result_sha256 == result,
            "wrong result",
        )
        if not word:
            with pymupdf.open(original) as pdf:
                check(len(pdf) == doc.page_count, "page count")
        cleaned, log = clean_with_log(doc, "v2")
        structured, review = analyze(cleaned)
        units = project(structured, review)
        units["cleaner_mode"] = "v2"
        report = check_gate(structured, archive, units)
        kind = "docx" if word else "baseline"
        rid = kind[0] + result[:12]
        meta = {
            "number": origin["number"],
            "doc_id": key,
            "source_sha256": source,
            "result_sha256": result,
            "run_id": rid,
            "kind": kind,
            "primary": True,
            "incremental": True,
            "status": "verified",
        }
        data = {
            "units": units,
            "report": report,
            "structured": structured.model_dump(mode="json"),
        }
        decision = report["gate"]["purposes"]["rag"]["decision"]
        chunks = []
        if decision == "pass":
            check(not word, "unpaginated strict release")
            chunks = _strict(data)
        elif decision == "review":
            pages, _ = inputs(original, None, kind, source)
            try:
                chunks = [c.export() for c in p0_chunks(units, report, filename, pages)]
            except PermissionError:
                pass  # S4 fatal. Rechecked by check_policy on every publication.
        validate(meta, report, units, chunks)
        base = "parsed/_intermediate/"
        files = {
            "parsed/_archive/" + n: (archive / n).read_bytes()
            for n in ("result.zip", "record.json")
        }
        for p in (archive / "raw").rglob("*"):
            if p.is_file():
                rel = p.relative_to(archive / "raw").as_posix()
                check(not rel.startswith("_"), "reserved archive path")
                files["parsed/" + ("document.md" if rel == "markdown.md" else rel)] = (
                    p.read_bytes()
                )
        files.setdefault(
            "parsed/document.md",
            "\n\n".join(u["text"] for u in units["units"]).encode(),
        )
        if comparison:
            from mineru_engine_docling import comparison as compare

            blocks = compare(comparison, named, archive)
            files["comparison/docling.json"] = encode(
                [[b.model_dump(mode="json") for b in page] for page in blocks]
            )
        files.update(
            {
                base + ("" if word else "m6/") + "semantic_units.json": encode(units),
                base + ("" if word else "m6/") + "structured.json": encode(
                    data["structured"]
                ),
                base + "m5/cleaned.json": encode(cleaned.model_dump(mode="json")),
                base + "m5/cleaning_log.json": encode(log),
                "units.jsonl": jsonl(units["units"]),
                "chunks.jsonl": jsonl(chunks),
                "quality/gate.json": encode(report),
                "quality/m7_report.json": encode(report),
                "quality/issues.jsonl": jsonl(report["issues"]),
            }
        )
        meta.update(
            files={k: digest(b) for k, b in files.items()},
            decision=decision,
            chunks=len(chunks),
            units=len(units["units"]),
        )
        target = store.doc(key)
        if not fresh and rid in manifest["runs"]:
            prior = store.get_run(key, rid)
            check(
                prior["result_sha256"] == result and prior["source_sha256"] == source,
                "run collision",
            )
            if prior.get("incremental"):
                check(prior == meta, "same result, different derivation")
            if activate and store.get_current(key)["run_id"] != rid:
                store.set_current(key, {"run_id": rid}, expected_prev_run_id=expected)
            return prior
        check(
            expected == (None if fresh else store.get_current(key)["run_id"]),
            "pointer conflict",
        )
        check(not fresh or activate, "first run requires current")
        predecessor = manifest.get("supersedes") if fresh else None
        if predecessor:
            older = store.get_manifest(predecessor)
            check(not older.get("superseded_by"), "edition conflict")
        invalidate(store.root)
        with tempfile.TemporaryDirectory(dir=store.root) as stage_dir:
            dest = Path(stage_dir) / key if fresh else target
            if fresh:
                put(
                    dest / "original" / (source + original.suffix),
                    original.read_bytes(),
                )
                put(dest / "reviews.jsonl", b"")
            publish_run(dest, meta, files)
            manifest["runs"][rid] = sha(dest / "runs" / rid / "run.json")
            atomic(dest / "manifest.json", encode(manifest))
            if activate:
                atomic(dest / "current.json", encode({"run_id": rid}))
            if fresh:
                dest.rename(target)
            if predecessor:
                older["superseded_by"] = key
                atomic(store.doc(predecessor) / "manifest.json", encode(older))
        return meta
