"""Build the same bytes for dry run, publication and offline comparison."""

from collections import defaultdict

from src.step1_ingest.path_b_rag.chunker import SectionChunker
from src.step1_ingest.path_b_rag.contracts import TrialChunk, load_chunks
from src.step1_ingest.processing.quality_gate import fingerprint

from .compat_legacy import A, R, T
from .fs_utils import (
    LEGACY,
    atomic,
    check,
    digest,
    encode,
    jsonl,
    lines,
    put,
    read,
    rows,
)


def references():
    ref = defaultdict(list)
    for p, kind in [
        (T / "固定严格对照.csv", "strict"),
        (R / "regression/切块.csv", "base"),
        (A / "新增试切.csv", "extra"),
    ]:
        for r in rows(p):
            for u in (r.get("单元序列") or r["单元ID"]).split():
                ref[kind, r["编号"]].append(
                    (
                        r.get("切块ID") or r["块ID"],
                        u,
                        r.get("报告摘要"),
                        r.get("策略摘要"),
                    )
                )
    return ref


def sources(d):
    n = d["编号"]
    s = d["SHA256"]
    base = d["base"]
    if n.isdigit():
        yield (
            "baseline",
            base / "m3" / s,
            base / "v2/m6" / s,
            R / "rebuild/replay" / f"{n}.json",
        )
        if n in ("3", "41"):
            w = R / n
            yield "repair", w / s, w, w / "m7.json"
        for m in sorted((LEGACY / "wb_upload_storage/results").glob("*/" + s)):
            yield "candidate", m, None, None
    else:
        yield "docx", base / s, base, base / "m7.json"


def chunks_for(d, kind, m, a, q, ref):
    n = d["编号"]
    if kind != "baseline":
        cs = read(a / "trial.json")
        key = "extra"
    elif d["原门禁"] == "pass":
        doc = load_chunks(a, q, doc_dir=m)
        packer = SectionChunker(overlap_chars=0)
        packed = packer.chunk(doc)
        packer.audit(doc, packed)
        cs = [c.export() for c in packed]
        key = "strict"
    else:
        p = R / "rebuild" / f"r2-{n}.jsonl"
        cs = lines(p) if p.exists() else []
        key = "base"
        check(len(cs) == int(d["切块"]), n)
    if key != "strict":
        for c in cs:
            check(
                TrialChunk.model_validate(
                    {k: c[k] for k in TrialChunk.model_fields}
                ).export()
                == c,
                n,
            )
    actual = [
        (
            c["chunk_id"],
            u["id"],
            c["report_digest"] if key != "strict" else None,
            c.get("policy_digest"),
        )
        for c in cs
        for u in c["units"]
    ]
    check(actual == ref[key, n], n, key, len(actual), len(ref[key, n]))
    return cs


def validate(meta, report, artifact, cs):
    s = meta["source_sha256"]
    r = meta["result_sha256"]
    n = meta["number"]
    for x in (report, artifact, *cs):
        check(x["document_sha256"] == s and x["result_sha256"] == r, n, "owner")
    gate = report["gate"]
    rag = gate["purposes"]["rag"]
    check(
        report["source_verified"] is True
        and gate["semantic_digest"] == fingerprint(artifact),
        n,
        "semantic",
    )
    units = {u["id"]: u for u in artifact["units"]}
    check(len(units) == len(artifact["units"]), n, "duplicates")
    for u in units.values():
        for src in u["sources"]:
            e = src["evidence"]
            check(
                e["document_sha256"] == s and e["result_sha256"] == r,
                n,
                "evidence owner",
            )
    for c in cs:
        strict = c["decision"] == "pass"
        check(
            c["report_digest"] == fingerprint(report)
            and c["semantic_digest"] == gate["semantic_digest"]
            and report["status"] != "FAILED",
            n,
            "digest",
        )
        check(
            (strict and rag["decision"] == "pass")
            or (
                rag["decision"] == "review"
                and c["decision"] == "trial"
                and c["incomplete"]
                and c["policy_digest"]
            ),
            n,
            "decision",
        )
        for u in c["units"]:
            check(
                u == units[u["id"]]
                and u["id"] in rag["released" if strict else "scope"]
                and u["sources"],
                n,
                "unit",
                u["id"],
            )
            for src in u["sources"]:
                e = src["evidence"]
                check(
                    src["physical_page"] == e["page_idx"] + 1 and len(e["bbox"]) == 4,
                    n,
                    "location",
                )
    return rag["decision"]


def build(d, kind, m, a, q, ref, hashes):
    n = d["编号"]
    s = d["SHA256"]
    r = hashes[m / "result.zip"]
    rid = kind[0] + r[:12]
    meta = dict(
        number=n,
        doc_id=d["doc_id"],
        source_sha256=s,
        result_sha256=r,
        run_id=rid,
        kind=kind,
        status="verified" if a else "pending",
    )
    files = {}
    copies = {}

    def copy(p, k):
        b = p.read_bytes()
        check(digest(b) == hashes[p], p)
        files[k] = b
        copies[k] = str(p.relative_to(LEGACY))

    check(read(m / "record.json")["sha256"] == s, n)
    for p in m.rglob("*"):
        if not p.is_file():
            continue
        if p.name in ("original.pdf", "original.docx"):
            check(hashes[p] == s, n)
        rel = p.relative_to(m)
        k = (
            str(rel.relative_to("raw"))
            if rel.parts[0] == "raw"
            else "_archive/" + str(rel)
        )
        copy(p, "parsed/" + ("document.md" if k == "markdown.md" else k))
    for k in ("middle_json.json", "structured_content.json"):
        check("parsed/" + k in files, n, k)
    us = []
    cs = []
    issues = []
    if a:
        artifact = read(a / "semantic_units.json")
        report = read(q)
        cs = chunks_for(d, kind, m, a, q, ref)
        meta["decision"] = validate(meta, report, artifact, cs)
        us = artifact["units"]
        issues = report["issues"]
        meta["scope"] = len(report["gate"]["purposes"]["rag"]["scope"])
        copy(q, "quality/gate.json")
        if kind == "baseline":
            check(meta["decision"] == d["原门禁"], n)
            for level in ("m5", "m6", "m7"):
                for p in (d["base"] / "v2" / level / s).iterdir():
                    if p.is_file():
                        copy(p, "parsed/_intermediate/" + level + "/" + p.name)
            old = d["base"] / "v2/m7" / s / "quality_report.json"
            check(
                read(old)["document_sha256"] == s and read(old)["result_sha256"] == r, n
            )
            copy(old, "quality/m7_report.json")
        else:
            audit = read(a / "audit.json")
            check(audit["source"] == s and audit["derived"] == r, n)
            copy(q, "quality/m7_report.json")
            for p in a.iterdir():
                if p.is_file():
                    copy(
                        p,
                        (
                            "crops/"
                            if p.stem.isdigit() or p.stem == "crop_ocr"
                            else "parsed/_intermediate/"
                        )
                        + p.name,
                    )
    if "parsed/document.md" not in files:
        pages = read(m / "raw/structured_content.json")["pages"]
        files["parsed/document.md"] = "\n\n".join(
            str(b.get("content", "")) for page in pages for b in page["blocks"]
        ).encode()
    files.update(
        {
            "units.jsonl": jsonl(us),
            "chunks.jsonl": jsonl(cs),
            "quality/issues.jsonl": jsonl(issues),
        }
    )
    meta.update(
        units=len(us),
        ready=sum(u["status"] == "ready" for u in us),
        chunks=len(cs),
        selected=sum(len(c["units"]) for c in cs),
        copies=copies,
        files={k: digest(b) for k, b in files.items()},
    )
    return meta, files


def publish_run(doc, meta, files):
    run = doc / "runs" / meta["run_id"]
    if (run / "run.json").exists():
        check(read(run / "run.json") == meta, run)
        for k, b in files.items():
            check((run / k).read_bytes() == b, run, k)
        return
    run.mkdir(parents=True, exist_ok=True)
    (run / "crops").mkdir(exist_ok=True)
    try:
        for k, b in files.items():
            put(run / k, b)
        put(run / "run.json", encode(meta))
    except Exception as exc:
        if not (run / "run.json").exists():
            atomic(
                run / "run.json", encode(dict(meta, status="failed", error=str(exc)))
            )
        raise
