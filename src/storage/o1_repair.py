"""Verify PDF runs independently of any waiver or trial chunk."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from src.step1_ingest.processing.quality_gate import (
    analyze,
    check_gate,
    clean_with_log,
    normalize,
    project,
)

from .fs_utils import check, digest, encode, inventory, lines, put, read, sha
from .policy import inputs
from .repair_transform import transform


def _run(doc, rid):
    check(re.fullmatch("[br][0-9a-f]{12}", rid), "run ID")
    run = doc / "runs" / rid
    m = read(run / "run.json")
    manifest = read(doc / "manifest.json")
    check(
        doc.resolve() == doc
        and doc.name == manifest["doc_id"] == m["doc_id"]
        and sha(run / "run.json") == manifest["runs"][rid]
        and m["status"] == "verified"
        and m["primary"]
        and m["kind"] in ("repair", "baseline")
        and rid == m["run_id"] == m["kind"][0] + m["result_sha256"][:12],
        "run binding",
    )
    check(
        all(
            p.resolve() == p
            and not p.is_symlink()
            and (p.is_dir() or p.stat().st_nlink == 1)
            for p in [run, *run.rglob("*")]
        ),
        "linked evidence",
    )
    files = inventory(run)
    files.pop("run.json")
    check(
        files == m["files"]
        and files["parsed/_archive/result.zip"] == m["result_sha256"],
        "artifact drift",
    )
    return run, m


def _archive(run, archive):
    parsed = run / "parsed"
    for name in ("record.json", "result.zip"):
        put(archive / name, (parsed / "_archive" / name).read_bytes())
    with ZipFile(archive / "result.zip") as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        check(len(set(names)) == len(names), "duplicate ZIP member")
        for n in names:
            check(
                n in ("structured_content.json", "middle_json.json", "markdown.md")
                or re.fullmatch(r"images/[\w.-]+", n),
                "ZIP path",
            )
            data = z.read(n)
            check(
                (parsed / ("document.md" if n == "markdown.md" else n)).read_bytes()
                == data,
                "raw drift",
                n,
            )
            put(archive / "raw" / n, data)
    check(
        inventory(archive / "raw") == {n: sha(archive / "raw" / n) for n in names},
        "archive extras",
    )


def verify_run(doc, rid, destination=None):
    run, m = _run(doc, rid)
    source = m["source_sha256"]
    check(re.fullmatch("[0-9a-f]{64}", source), "source")
    original = doc / "original" / (source + ".pdf")
    check(
        original.resolve() == original
        and original.stat().st_nlink == 1
        and sha(original) == source,
        "original",
    )
    pages, _ = inputs(original, run, m["kind"], source)
    base = run / "parsed/_intermediate"
    with TemporaryDirectory() as t:
        archive = Path(t) / source
        _archive(run, archive)
        put(archive / "original.pdf", original.read_bytes())
        if m["kind"] == "repair":
            parent, p = _run(doc, m["parent_run_id"])
            check(
                p["kind"] == "baseline" and p["source_sha256"] == source,
                "repair parent",
            )
            prior = Path(t) / "parent" / source
            _archive(parent, prior)
            put(prior / "original.pdf", original.read_bytes())
            check(
                normalize(prior).result_sha256 == p["result_sha256"], "parent archive"
            )
            cover = read(run / "crops/1.json")
            check(sha(run / "crops/1.png") == cover["image"], "cover")
            names = ("middle_json.json", "structured_content.json")
            pair = [read(prior / "raw" / n) for n in names]
            audit = transform(*pair, source, p["result_sha256"], cover)
            if m.get("ontology_only"):
                from .o1_derive import upgrade

                _, previous = _run(doc, m["previous_repair"])
                check(
                    previous["kind"] == "repair"
                    and not previous.get("ontology_only")
                    and previous["parent_run_id"] == p["run_id"],
                    "repair chain",
                )
                verify_run(doc, m["previous_repair"])
                upgrade(
                    pair,
                    pages,
                    audit,
                    previous["result_sha256"],
                    glyphs=m.get("glyph_policy") == "unique-pdf-v1",
                )
            audit["derived"] = m["result_sha256"]
            check(audit == read(base / "audit.json"), "repair audit")
            check(
                pair == [read(archive / "raw" / n) for n in names]
                and inventory(prior / "raw/images")
                == inventory(archive / "raw/images"),
                "unexplained repair",
            )
            check(
                read(archive / "record.json")
                == dict(
                    read(prior / "record.json"),
                    task_id="offline-derived",
                    file_id=source,
                ),
                "repair record",
            )
        raw = normalize(archive)
        cleaned, log = clean_with_log(raw, "v2")
        structured, review = analyze(cleaned)
        units = project(structured, review, checked_rows=m.get("ontology_only", False))
        units["cleaner_mode"] = "v2"
        report = check_gate(
            structured, archive, units, "v2", checked_rows=m.get("ontology_only", False)
        )
        data = {
            "cleaned": cleaned.model_dump(mode="json"),
            "log": log,
            "structured": structured.model_dump(mode="json"),
            "review": review,
            "units": units,
            "report": report,
        }
        if m["kind"] == "repair":
            for n, v in (
                ("m4", raw.model_dump(mode="json")),
                ("m5", log),
                ("m7", report),
            ):
                check(
                    encode(read(base / (n + ".json"))) == encode(v), "replay drift", n
                )
        else:
            base = base / "m6"
        for n, v in (("structured", data["structured"]), ("semantic_units", units)):
            check(read(base / (n + ".json")) == v, "projection drift", n)
        check(
            report["source_verified"]
            and report["pages"] == len(pages)
            and report["document_sha256"] == source
            and report["result_sha256"] == m["result_sha256"]
            and report
            == read(run / "quality/gate.json")
            == read(run / "quality/m7_report.json")
            and units["units"] == lines(run / "units.jsonl"),
            "full gate drift",
        )
        if destination:
            check(
                destination.name == source and destination.resolve() == destination,
                "archive path",
            )
            for name in inventory(archive):
                put(destination / name, (archive / name).read_bytes())
            check(inventory(destination) == inventory(archive), "candidate drift")
        return m, data


def register(db, doc, rid, archives):
    """Caller owns Ledger.transaction and storage lock, never selects a version."""
    from ledger import Ledger

    run, m = _run(doc, rid)
    s, r = m["source_sha256"], m["result_sha256"]
    check(m["kind"] == "repair", "repair only")
    parent = read(run / "parsed/_intermediate/audit.json")["parent"]
    row = db.execute(
        "SELECT a.pdf_path,a.pages,c.archive_path FROM candidates c JOIN assets a USING(document_id) WHERE document_id=? AND result_sha256=?",
        (s, parent),
    ).fetchone()
    check(
        row and sha(Path(row[0])) == s and sha(Path(row[2]) / "result.zip") == parent,
        "unregistered parent",
    )
    check(
        re.fullmatch("[0-9a-f]{64}", r) and re.fullmatch("[0-9a-f]{64}", s),
        "candidate identity",
    )
    archive = archives / rid / s
    _, data = verify_run(doc, rid, archive)
    check(
        row[1] == data["report"]["pages"] and data["report"]["status"] != "FAILED",
        "unverified repair",
    )
    blob = encode(data)
    if Ledger.add_candidate(db, s, r, archive):
        db.execute(
            "INSERT INTO preparations(document_id,result_sha256,status,artifacts,checksum) VALUES(?,?,'ready',?,?)",
            (s, r, blob, digest(blob)),
        )
    current = db.execute(
        "SELECT archive_path,status,artifacts,checksum FROM candidates JOIN preparations USING(document_id,result_sha256) WHERE document_id=? AND result_sha256=?",
        (s, r),
    ).fetchone()
    check(
        tuple(current) == (str(archive), "ready", blob, digest(blob)),
        "registration conflict",
    )
    return r
