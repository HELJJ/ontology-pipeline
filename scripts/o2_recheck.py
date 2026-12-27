"""Offline verification against pinned PDFs and a fresh O2 replay. No repository writes."""

import argparse
import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import ZipFile

from src.ontology.scope.archive import PILOT
from src.ontology.scope.review_bridge import run
from src.step1_ingest.processing.quality_gate import (
    analyze,
    check_gate,
    clean_with_log,
    normalize,
    project,
)


def verify(root, previous, cache, word_dir):
    idx = json.loads((root / "index.json").read_bytes())
    with TemporaryDirectory() as tmp:
        replay = Path(tmp) / "replay"
        run(
            cache,
            replay,
            when=datetime.fromisoformat(idx["generated_at"]),
            previous=previous,
        )
        second = json.loads((replay / "index.json").read_bytes())
        for fmt in ("csv", "xlsx"):
            a = root / idx["exports"][fmt]
            b = replay / second["exports"][fmt]
            if fmt == "xlsx":
                a, b = a.parent, b.parent
            if (a / "batch.json").read_bytes() != (b / "batch.json").read_bytes():
                raise ValueError("review snapshot mismatch")
        if {**second, "exports": idx["exports"]} != idx:
            raise ValueError("index mismatch")

        def files(base):
            return {
                p.relative_to(base).as_posix(): sha256(p.read_bytes()).hexdigest()
                for p in base.rglob("*")
                if p.is_file()
                and p.name != "index.json"
                and "reviews" not in p.relative_to(base).parts
                and p.suffix != ".lock"
            }

        manifest = files(replay)
        if manifest != files(root):
            raise ValueError("replay mismatch")
    reports = {}
    word_checks = {}
    for d, opened in zip(PILOT, idx["opened_archives"], strict=True):
        if d["document_id"] != opened["document_sha256"]:
            raise ValueError("unexpected archive")
        if d["parser"] != "MinerU":
            original = word_dir / d["name"]
            if sha256(original.read_bytes()).hexdigest() != d["document_id"]:
                raise ValueError("original Word digest mismatch")
            with ZipFile(original) as package:
                xml = ElementTree.fromstring(package.read("word/document.xml"))
            paragraphs = [
                "".join(
                    t.text or "" for t in para.iter() if t.tag.endswith("}t")
                ).strip()
                for para in xml.iter()
                if para.tag.endswith("}p")
            ]
            quotes = [
                e["quote"]
                for e in map(
                    json.loads, (root / "ir/evidence.jsonl").read_bytes().splitlines()
                )
                if e["document_sha256"] == d["document_id"]
            ]
            if len(quotes) != d["count"] or any(
                not any(q in para for para in paragraphs) for q in quotes
            ):
                raise ValueError("Word source mismatch")
            word_checks[d["doc"]] = {
                "hash": d["document_id"],
                "quotes_matched": len(quotes),
                "paragraphs": len(paragraphs),
                "identical_sequence": paragraphs == quotes,
            }
            continue
        folder = Path(opened["path"]).parent
        if (
            sha256((folder / "original.pdf").read_bytes()).hexdigest()
            != d["document_id"]
        ):
            raise ValueError("original PDF digest mismatch")
        doc, review = analyze(clean_with_log(normalize(folder), "v2")[0])
        data = project(doc, review)
        data["cleaner_mode"] = "v2"
        q = check_gate(doc, folder, data, "v2")
        if not q["source_verified"] or q["result_sha256"] != d["result_sha256"]:
            raise ValueError("M7 source mismatch")
        sections = {r["block"]: r["number"] for r in review["sections"]}
        tables = {}
        for row in (root / "ir/evidence.jsonl").read_bytes().splitlines():
            e = json.loads(row)
            if e["document_sha256"] != d["document_id"] or e["unit_kind"] != "table":
                continue
            ref = e["locator"]["block_path"]
            number = sections.get(review["membership"][ref]["section"])
            path = e["section_path"][-1]
            # A numbered clause may sit inside a broader O2 section.
            if (
                number
                and number != path.split()[0]
                and not number.startswith(path.split()[0] + ".")
            ):
                raise ValueError((ref, number, path))
            tables[ref] = [number, path]
        reports[d["doc"]] = {
            "original_status": d["M7"],
            "recheck": q["status"],
            "issues": q["counts"],
            "risks": q["gate"]["risk_counts"],
            "purposes": {
                k: {"decision": v["decision"], "reasons": v["reasons"]}
                for k, v in q["gate"]["purposes"].items()
            },
            "tables": tables,
        }
    return {
        "replay": manifest,
        "matched_batches": 2,
        "pdf_recheck": reports,
        "word_recheck": word_checks,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("root", "previous", "cache", "word_dir"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(**vars(args)), ensure_ascii=False, indent=2))
