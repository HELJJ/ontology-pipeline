"""Local PDF preflight. No parser service, OCR or LLM calls."""

import argparse
import json
import re
import tempfile
from collections import Counter
from pathlib import Path

import pymupdf

from .file_scanner import DEFAULT_ROOTS, check_unchanged, fingerprint, scan_files

OUTPUT = Path("data/outputs/step1_index/pdf_preflight.json")
MIN_CHARS = 30
MIN_IMAGE_RATIO = 0.60
SAMPLE_LIMIT = 9
VERIFY_DPI = 36


def parsed_hashes(records: Path | None) -> set[str]:
    successful = set()
    if records is None:
        return successful
    with records.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(
                row.get("parse_status"), str
            ):
                raise TypeError(f"{records}:{number}: missing parse_status")
            if row["parse_status"] == "success":
                digest = row.get("sha256")
                if not isinstance(digest, str) or not re.fullmatch(
                    "[0-9a-fA-F]{64}", digest
                ):
                    raise ValueError(f"{records}:{number}: invalid sha256")
                successful.add(digest.lower())
    return successful


def page_evidence(page: pymupdf.Page) -> dict:
    chars = sum(c.isalnum() for c in page.get_text("text"))
    bounds = page.rect * page.derotation_matrix
    area = bounds.get_area()
    if area <= 0:
        raise ValueError("Invalid page dimensions")
    largest = max(
        (
            (pymupdf.Rect(img["bbox"]) & bounds).get_area()
            for img in page.get_image_info()
        ),
        default=0,
    )
    ratio = largest / area
    if ratio >= MIN_IMAGE_RATIO:
        kind = "scanned" if chars < MIN_CHARS else "uncertain"
    else:
        kind = "electronic" if chars >= MIN_CHARS else "uncertain"
    return {"page": page.number + 1, "chars": chars, "image_ratio": ratio, "kind": kind}


def _verify_recovery(pdf: pymupdf.Document, result: dict, stage: str) -> None:
    """Validate in memory only. Keep progress if a page raises an exception."""
    checks = {
        "stage": stage,
        "reason": pymupdf.TOOLS.mupdf_warnings() or "MuPDF reported automatic repair",
        "dpi": VERIFY_DPI,
        "loaded": 0,
        "content_read": 0,
        "rendered": 0,
        "pages_without_text": 0,
        "verified": False,
    }
    result["recovery"] = checks
    result["read_status"] = "failed"
    if (
        pdf.needs_pass
        or pdf.is_encrypted
        or not (pdf.permissions & pymupdf.PDF_PERM_COPY)
    ):
        result.update(access_status="unknown", extraction_allowed=None)
        raise ValueError("Cannot confirm extraction permission after recovery")
    count = result["page_count"]
    if count < 1 or pdf.page_count != count:
        raise ValueError("Invalid or unstable page count after recovery")
    result["samples"].clear()
    indexes = set(_sample_indexes(count))
    for index in range(count):
        checks["failed_page"] = index + 1
        page = pdf.load_page(index)
        checks["loaded"] += 1
        evidence = page_evidence(page)
        checks["content_read"] += 1
        checks["pages_without_text"] += int(evidence["chars"] == 0)
        if index in indexes:
            result["samples"].append(evidence)
        bitmap = page.get_pixmap(dpi=VERIFY_DPI, colorspace=pymupdf.csGRAY, alpha=False)
        if bitmap.width <= 0 or bitmap.height <= 0:
            raise ValueError("Invalid rendered page dimensions")
        checks["rendered"] += 1
        # MuPDF can recover from stream errors without raising a Python exception.
        warnings = pymupdf.TOOLS.mupdf_warnings()
        if warnings:
            raise ValueError(f"Page {index + 1} diagnostics: {warnings}")
    del checks["failed_page"]
    if pdf.page_count != count or len(result["samples"]) != len(indexes):
        raise ValueError("Inconsistent page count after verification")
    checks["verified"] = True
    result["read_status"] = "sampled"


def _sample_indexes(count: int) -> list[int]:
    size = min(SAMPLE_LIMIT, count)
    return [round(i * (count - 1) / max(1, size - 1)) for i in range(size)]


def inspect_pdf(path: Path) -> dict:
    result = {
        "preflight_level": "BLOCKED",
        "recovery": None,
        "page_count": None,
        "encrypted": None,
        "needs_password": None,
        "extraction_allowed": None,
        "access_status": "unknown",
        "read_status": "not_checked",
        "kind": "uncertain",
        "samples": [],
    }
    try:
        # Flush deferred repeat counts as well as clearing the shared warning buffer.
        pymupdf.TOOLS.mupdf_warnings()
        with pymupdf.open(str(path)) as pdf:
            if not pdf.is_pdf:
                return dict(result, preflight_status="damaged", error="Not PDF")
            result["needs_password"] = bool(pdf.needs_pass)
            if result["needs_password"]:
                result.update(encrypted=True, access_status="password_required")
                return dict(
                    result, preflight_status="encrypted", error="Password required"
                )
            if pdf.metadata and "encryption" in pdf.metadata:
                result["encrypted"] = bool(pdf.metadata["encryption"])
            count = result["page_count"] = pdf.page_count
            # Accessibility permission alone does not grant general extraction.
            permissions = pdf.permissions
            if (
                result["encrypted"] is None
                or not isinstance(permissions, int)
                or not permissions
                or pdf.is_encrypted
            ):
                return dict(
                    result, preflight_status="read_error", error="Unknown permissions"
                )
            result["extraction_allowed"] = bool(permissions & pymupdf.PDF_PERM_COPY)
            if not result["extraction_allowed"]:
                result["access_status"] = "restricted"
                return dict(
                    result,
                    preflight_status="encrypted"
                    if result["encrypted"]
                    else "read_error",
                    error="Extraction restricted",
                )
            result["access_status"] = "allowed"
            if pdf.is_repaired:
                _verify_recovery(pdf, result, "open")
            elif count < 1:
                return dict(result, preflight_status="damaged", error="No pages")
            else:
                result["read_status"] = "failed"
                for index in _sample_indexes(count):
                    result["samples"].append(page_evidence(pdf[index]))
                    if pdf.is_repaired:
                        _verify_recovery(pdf, result, "sampling")
                        break
                result["read_status"] = "sampled"
    except pymupdf.FileDataError as exc:
        return dict(result, preflight_status="damaged", error=str(exc))
    except Exception as exc:  # noqa: BLE001
        # MuPDF can raise different exceptions while decoding individual pages.
        return dict(
            result, preflight_status="read_error", error=f"{type(exc).__name__}: {exc}"
        )

    kinds = {page["kind"] for page in result["samples"]} - {"uncertain"}
    if len(kinds) == 2:
        result["kind"] = "mixed"
    elif kinds:
        result["kind"] = kinds.pop()
    level = "WARNING" if result["recovery"] else "PASS"
    return dict(result, preflight_status="success", preflight_level=level)


def preflight(paths=DEFAULT_ROOTS, records: Path | None = None) -> dict:
    successful = parsed_hashes(records)
    documents = {}
    errors = []
    sources = scan_files(paths)
    for source in sources:
        origin = {"path": str(source.path), "category": source.category}
        if source.error:
            errors.append(dict(origin, preflight_level="BLOCKED", error=source.error))
            continue
        try:
            size, digest, snapshot = fingerprint(source.path)
            if digest in documents:
                documents[digest]["sources"].append(origin)
                continue
            details = inspect_pdf(source.path)
            check_unchanged(source.path, snapshot)
        except OSError as exc:
            errors.append(dict(origin, preflight_level="BLOCKED", error=str(exc)))
            continue
        parsed = digest in successful
        ready = details["preflight_status"] == "success"
        documents[digest] = dict(
            doc_id=f"sha256:{digest}",
            sha256=digest,
            size_bytes=size,
            sources=[origin],
            **details,
            parse_status="success" if parsed else "unknown",
            needs_parse=ready and not parsed,
            decision="blocked"
            if not ready
            else "already_parsed"
            if parsed
            else "parse",
        )

    rows = list(documents.values())
    hashed = len(sources) - len(errors)
    stats = {
        "hashed_sources": hashed,
        "source_errors": len(errors),
        "unique_documents": len(rows),
        "known_pages": sum(r["page_count"] or 0 for r in rows),
        "unknown_page_counts": sum(r["page_count"] is None for r in rows),
        "preflight_success_pages": sum(
            r["page_count"] for r in rows if r["preflight_status"] == "success"
        ),
        "duplicate_sources": hashed - len(rows),
        "by_category": dict(Counter(o["category"] for r in rows for o in r["sources"])),
        "by_preflight_status": dict(Counter(r["preflight_status"] for r in rows)),
        "by_preflight_level": dict(Counter(r["preflight_level"] for r in rows)),
        "known_pages_by_level": {
            level: sum(
                r["page_count"] or 0 for r in rows if r["preflight_level"] == level
            )
            for level in ("PASS", "WARNING", "BLOCKED")
        },
        "by_access_status": dict(Counter(r["access_status"] for r in rows)),
        "by_read_status": dict(Counter(r["read_status"] for r in rows)),
        "encrypted_documents": sum(r["encrypted"] is True for r in rows),
        "encrypted_preflight_success": sum(
            r["encrypted"] is True and r["preflight_status"] == "success" for r in rows
        ),
        "by_kind": dict(
            Counter(r["kind"] for r in rows if r["preflight_status"] == "success")
        ),
        "by_decision": dict(Counter(r["decision"] for r in rows)),
        "needs_parse": sum(r["needs_parse"] for r in rows),
    }
    return {
        "schema": "pdf-preflight-v1",
        "stats": stats,
        "documents": rows,
        "source_errors": errors,
    }


def write_report(report: dict, output: Path) -> None:
    if output.exists():
        with output.open(encoding="utf8") as previous:
            old = json.load(previous)
            if not isinstance(old, dict) or old.get("schema") != report["schema"]:
                raise ValueError(f"Refusing to overwrite an unrelated file: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        temp = Path(folder) / output.name
        with temp.open("w", encoding="utf8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        temp.replace(output)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Encrypted PDFs are sampled only when no password is required "
        "and copying is permitted. PASS and WARNING are eligible for parsing. "
        "WARNING requires full verification after automatic recovery. "
        "BLOCKED or source errors return exit code 1. See by_preflight_level in JSON stats.",
    )
    parser.add_argument("paths", nargs="*", type=Path, help="PDF files or directories")
    parser.add_argument("--records", type=Path, help="Existing parse history (JSONL)")
    parser.add_argument(
        "--output", type=Path, default=OUTPUT, help=f"JSON report (default {OUTPUT})"
    )
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json" or (
        args.records and args.output.resolve() == args.records.resolve()
    ):
        parser.error("Output must be a separate .json report")
    try:
        report = preflight(args.paths or DEFAULT_ROOTS, args.records)
        write_report(report, args.output)
    except (OSError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    stats = report["stats"]
    print(json.dumps(stats, sort_keys=True))
    return int(bool(stats["source_errors"] or stats["by_decision"].get("blocked")))


if __name__ == "__main__":
    raise SystemExit(main())
