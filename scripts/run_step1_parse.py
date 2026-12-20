"""Acceptance run on the two authorized PDFs. See INTEGRATION.md."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from src.common.schemas import Document
from src.step1_ingest.parser_client import MinerUClient, ParseError, inspect
from src.step1_ingest.parsers.pdf.normalizer import write_document
from src.step1_ingest.parsers.pdf.preflight import preflight, write_report
from src.step1_ingest.processing.semantic_units import read_units
from src.step1_ingest.processing.text_cleaner import configured_mode
from src.step1_ingest.storage.__main__ import publish

CORPUS = Path(r"E:\ontology\知识库文档")
ORIGIN = "http://10.13.14.230:5002"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/acceptance"
M2 = ROOT / "data/parsed/mineru"
SAMPLES = (
    (
        "超长隧洞钻爆法快速开挖施工关键技术研究_郭少军.pdf",
        "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14",
        "PASS",
        4,
    ),
    (
        "GB+21009-2007矿用炮孔钻机.pdf",
        "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33",
        "WARNING",
        13,
    ),
)
RESTRICTED = (
    "铁路隧道防排水材料 第2部分：止水带.pdf",
    "279c4abdec4fa7615a660e6fdeea6844849f0ba9e4f3635f9055e1c1ee67caf5",
    "BLOCKED",
    16,
)


def check(ok, message):
    if not ok:
        raise ValueError(message)


@contextmanager
def timed(times, key):
    start = time.monotonic()
    try:
        yield
    finally:
        times[key] = round(time.monotonic() - start, 3)
        print(key, times[key], "s", flush=True)


def load(path):
    return json.loads(path.read_bytes())


def save(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
    try:
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def scan():
    report = preflight([CORPUS])
    write_report(report, OUT / "m1.json")
    print(report["stats"])
    check(not report["source_errors"], "Incomplete scan")
    docs = {d["sha256"]: d for d in report["documents"]}
    for name, sha, level, pages in (*SAMPLES, RESTRICTED):
        d = docs[sha]
        check(
            any(Path(s["path"]) == CORPUS / name for s in d["sources"])
            and (d["preflight_level"], d["page_count"]) == (level, pages),
            f"M1 mismatch: {name}",
        )
    try:
        inspect(CORPUS / RESTRICTED[0])
    except ParseError as e:
        check("BLOCKED: restricted" in str(e), str(e))
    else:
        raise ValueError("Restricted source not blocked")
    return report["stats"]


def get(path):
    with httpx.Client(
        base_url=ORIGIN, trust_env=False, follow_redirects=False, timeout=30
    ) as client:
        return client.get(path).raise_for_status().json()


def probe():
    health = get("/v1/health")
    paths = get("/openapi.json")["paths"]
    props = paths["/v1/tasks"]["post"]["requestBody"]["content"]["application/json"][
        "schema"
    ]["properties"]
    check(
        health["status"] == "ok"
        and "auto" in props["ocr_mode"]["enum"]
        and any(t["id"] == "standard" for t in get("/v1/tiers")["data"])
        and "get" in paths["/v1/files/{file_id}"],
        "Incompatible MinerU service",
    )
    print(health)


def verified_digest(path, source, online, *, receipt_root=None):
    record = load(source / "record.json")
    current = inspect(path)
    check(
        current["sha256"] == source.name
        and all(record[k] == v for k, v in current.items()),
        "Source changed",
    )
    job, file = record["task_id"], record["file_id"]
    check(
        all(re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", x) for x in (job, file)),
        "Unexpected ID",
    )
    receipt = (receipt_root or OUT) / f"{source.name}.receipt.json"
    if online:
        data = {
            "record": record,
            "task": get(f"/v1/tasks/{job}"),
            "output": get(f"/v1/files/{file}"),
        }
    else:
        data = load(receipt)
    task, meta = data["task"], data["output"]
    (item,) = task["files"]
    check(
        data["record"] == record
        and task["task_id"] == job
        and task["status"] == item["status"] == "completed"
        and task["output_formats"] == ["default"]
        and item["parse"]["tier"] == "standard"
        and item["file_id"] == file == meta["id"]
        and item["file_name"] == path.name
        and item["bytes"] == current["size_bytes"]
        and meta["purpose"] == "parse_output"
        and meta["bytes"] == (source / "result.zip").stat().st_size,
        "Task identity mismatch",
    )
    digest = meta["sha256sum"]
    check(
        hashlib.sha256((source / "result.zip").read_bytes()).hexdigest() == digest,
        "Remote ZIP mismatch",
    )
    if online:
        if receipt.exists():
            check(load(receipt) == data, "Conflicting receipt")
        else:
            save(receipt, data)
    return digest


def process(module, source, out, *args):
    subprocess.run(
        [
            sys.executable,
            "-m",
            f"src.step1_ingest.processing.{module}",
            source,
            "--output-dir",
            out,
            *args,
        ],
        check=True,
        cwd=ROOT,
    )


def cleaner_root(cleaner_mode):
    """Share M1–M4, keep the original layout for legacy consumers."""
    if cleaner_mode == "legacy":
        return OUT
    check(cleaner_mode == "v2", "Unknown cleaner mode")
    dest = OUT / "v2"
    check(dest.resolve() == dest, "Redirected V2 output root")
    return dest


def downstream(source, digest, times, cleaner_mode=None):
    cleaner_mode = cleaner_mode or configured_mode()
    output = cleaner_root(cleaner_mode)
    key = source.name
    root = OUT / "m3" / key
    m5, m6, m7 = (output / stage / key for stage in ("m5", "m6", "m7"))
    with timed(times, "M3"):
        archive = publish(source, root.parent, digest)
    with timed(times, "M4"):
        normalized = write_document(root)
    with timed(times, "M5"):
        process("text_cleaner", normalized, m5, "--cleaner-mode", cleaner_mode)
    with timed(times, "M6"):
        process(
            "structure_builder", m5 / "cleaned.json", m6, "--cleaner-mode", cleaner_mode
        )
    with timed(times, "M7"):
        process(
            "quality_checker",
            m6 / "structured.json",
            m7,
            "--doc-dir",
            root,
            "--cleaner-mode",
            cleaner_mode,
        )
    qc = load(m7 / "quality_report.json")
    check(
        qc["source_verified"] and qc["result_sha256"] == digest, "Unverified evidence"
    )
    doc = Document.model_validate_json((m6 / "structured.json").read_bytes())
    blocks = [b for p in doc.pages for b in p.blocks]
    assets = {b.image_source for b in blocks if b.image_source}
    check(
        assets
        == {
            p.relative_to(root / "raw").as_posix()
            for p in (root / "raw/images").rglob("*.webp")
        },
        "Asset mismatch",
    )
    entries = load(m5 / "cleaning_log.json")["entries"]
    return {
        "gate": {
            k: qc["gate"][k]
            for k in ("raw_count", "group_count", "risk_counts", "purposes")
        },
        "rag_units": len(read_units(m6, m7 / "quality_report.json", "rag")),
        "task": load(source / "record.json")["task_id"],
        "zip_sha256": digest,
        "archive": archive["status"],
        "seconds": times,
        "pages": qc["pages"],
        "blocks": qc["blocks"],
        "assets": len(assets),
        "formulas": Counter(f.kind for b in blocks for f in b.formulas),
        "edits": sum(len(e["changes"]) for e in entries),
        "sections": len(doc.sections),
        "status": qc["status"],
        "counts": qc["counts"],
        "issues": Counter(i["code"] for i in qc["issues"]),
    }


def run(mode, cleaner_mode=None):
    cleaner_mode = cleaner_mode or configured_mode()
    cleaner_root(cleaner_mode)
    times = {}
    with timed(times, "M1"):
        stats = scan()
    if mode != "offline":
        probe()
        os.environ["PARSER_MINERU_URL"] = ORIGIN
        client = MinerUClient()
        client.timeout = 3600
    results = {}
    for name, key, _, _ in SAMPLES:
        path = CORPUS / name
        source = M2 / key
        elapsed = {}
        if not source.exists():
            check(
                not (OUT / f"{key}.receipt.json").exists()
                and not (OUT / "m3" / key).exists(),
                "M2 missing for a previously archived job. Restore local outputs first.",
            )
        if not source.exists() and mode != "offline":
            resume = mode == "resume" or source.with_suffix(".pending").exists()
            with timed(elapsed, "M2-resume" if resume else "M2"):
                client.parse(path, resume_only=resume, expected_sha256=key)
        else:
            print("Rechecking existing M2", key, flush=True)
        with timed(elapsed, "verify"):
            digest = verified_digest(path, source, mode != "offline")
        results[key] = downstream(source, digest, elapsed, cleaner_mode)
        results[key]["m2_action"] = next(
            (k for k in elapsed if k.startswith("M2")), "existing"
        )
    return {
        "mode": mode,
        "cleaner_mode": cleaner_mode,
        "seconds": times,
        "stats": stats,
        "documents": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["live", "resume", "offline"])
    parser.add_argument("--cleaner-mode", choices=["legacy", "v2"])
    args = parser.parse_args()
    mode = args.mode
    check(OUT.resolve() == OUT and M2.resolve() == M2, "Redirected output root")
    OUT.mkdir(parents=True, exist_ok=True)
    lock = OUT / "run.lock"
    lock.touch(exist_ok=False)
    try:
        cleaner_mode = args.cleaner_mode or configured_mode()
        summary = cleaner_root(cleaner_mode) / f"{mode}.json"
        summary.unlink(missing_ok=True)
        result = run(mode, cleaner_mode)
        save(summary, result)
        print(summary)
    finally:
        lock.unlink()
