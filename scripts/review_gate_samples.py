"""Serial, isolated M7 acceptance on the four preflight-approved PDFs."""

import argparse
import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.run_step1_parse import (
    CORPUS,
    ORIGIN,
    RESTRICTED,
    ROOT,
    MinerUClient,
    ParseError,
    check,
    inspect,
    load,
    probe,
    process,
    publish,
    save,
    verified_digest,
    write_document,
)
from src.step1_ingest.parsers.pdf.preflight import preflight, write_report
from src.step1_ingest.processing.semantic_units import read_units

BATCH = ROOT / "data/m7-expansion"
APPROVED = {
    "S02": ("2c5e3fc3ab0c6aa9305748a90550aa240db4aac39befe8db33cd981c292e34a0", 6),
    "S04": ("cc4aa4ac5046f7225314e9d6d65b7c16b2e4bb31057dd08fa4204b924551b79d", 16),
    "S05": ("e81c6da167101f7c8871dc9728951f73517a113c3d2b279e5f1cb3e958d5ef05", 16),
    "S06": ("3d8c1cde0aa9cc90be76ecbe1a0cf6d709eb6e7bbfd1c20cbca58a146ad752c4", 12),
}


def evaluate(key, mode):
    root = BATCH / "m3" / key
    normalized = write_document(root)
    out = BATCH / "v2" if mode == "v2" else BATCH
    m5, m6, m7 = (out / stage / key for stage in ("m5", "m6", "m7"))
    process("text_cleaner", normalized, m5, "--cleaner-mode", mode)
    process("structure_builder", m5 / "cleaned.json", m6, "--cleaner-mode", mode)
    command = [
        sys.executable,
        "-m",
        "src.step1_ingest.processing.quality_checker",
        m6 / "structured.json",
        "--doc-dir",
        root,
        "--cleaner-mode",
        mode,
        "--purpose",
        "rag",
    ]
    # A blocked result also exits 1. Require a fresh report even on failure.
    m7.mkdir(parents=True, exist_ok=True)
    path = m7 / "quality_report.json"
    with tempfile.TemporaryDirectory(dir=m7) as tmp:
        result = subprocess.run([*command, "--output-dir", tmp], check=False, cwd=ROOT)
        report = load(Path(tmp) / path.name)

    gate = report["gate"]
    check(
        report["source_verified"]
        and report["result_sha256"]
        == load(BATCH / f"{key}.receipt.json")["output"]["sha256sum"],
        "Evidence mismatch",
    )
    check(
        result.returncode
        == {"pass": 0, "review": 2, "block": 1}[gate["purposes"]["rag"]["decision"]],
        "Unexpected RAG exit",
    )
    save(path, report)
    for purpose, decision in gate["purposes"].items():
        try:
            released = read_units(m6, path, purpose)
        except ValueError:
            if report["status"] != "FAILED" or decision["decision"] != "block":
                raise
            released = []
        check([u["id"] for u in released] == decision["released"], "Reader mismatch")
    return {
        "rag_exit": result.returncode,
        "document_sha256": key,
        "result_sha256": report["result_sha256"],
        "legacy_counts": report["counts"],
        **{
            field: gate[field]
            for field in (
                "cleaner_mode",
                "raw_count",
                "group_count",
                "risk_counts",
                "purposes",
                "checked_units",
            )
        },
    }


def archive(mode):
    check(BATCH.resolve() == BATCH, "Redirected output")
    BATCH.mkdir(exist_ok=True)
    report = preflight([CORPUS])
    check(not report["source_errors"], "Incomplete scan")
    write_report(report, BATCH / "m1.json")
    docs = {d["sha256"]: d for d in report["documents"]}
    try:
        inspect(CORPUS / RESTRICTED[0])
    except ParseError as exc:
        check("BLOCKED: restricted" in str(exc), str(exc))
    else:
        raise ValueError("Restricted sample not blocked")
    if mode != "offline":
        probe()
        os.environ["PARSER_MINERU_URL"] = ORIGIN
        client = MinerUClient()
        client.timeout = 3600
    summary = {}
    for name, (key, pages) in APPROVED.items():
        doc = docs[key]
        (item,) = doc["sources"]
        path = Path(item["path"])
        check(
            path.parent == CORPUS
            and not path.is_symlink()
            and doc["page_count"] == pages
            and doc["preflight_level"] == "PASS"
            and inspect(path)["sha256"] == key,
            "M1 mismatch",
        )
        source = BATCH / "m2" / key
        receipt = BATCH / f"{key}.receipt.json"
        print(name, mode, flush=True)
        if not source.exists():
            check(
                mode != "offline"
                and not receipt.exists()
                and not (BATCH / "m3" / key).exists(),
                "Missing M2",
            )
            client.parse(
                path,
                expected_sha256=key,
                output_root=source.parent,
                resume_only=mode == "resume" or source.with_suffix(".pending").exists(),
            )
        digest = verified_digest(
            path, source, not receipt.exists() and mode != "offline", receipt_root=BATCH
        )
        print(name, digest, publish(source, BATCH / "m3", digest)["status"], flush=True)
        if mode == "offline":
            # Optional independent proof for blockless physical pages. No change
            # to the M3 manifest, ZIP or raw views.
            pages_view = load(source / "structured_content.json")["pages"]
            if any(not page["blocks"] for page in pages_view):
                original = BATCH / "m3" / key / "original.pdf"
                payload = path.read_bytes()
                check(hashlib.sha256(payload).hexdigest() == key, "Source changed")
                if original.exists():
                    check(
                        not original.is_symlink() and original.read_bytes() == payload,
                        "Conflicting original",
                    )
                else:
                    with original.open("xb") as stream:
                        stream.write(payload)
            summary[name] = [evaluate(key, m) for m in ("legacy", "v2")]
    if mode == "offline":
        save(BATCH / "summary.json", summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["live", "resume", "offline"])
    archive(parser.parse_args().mode)
