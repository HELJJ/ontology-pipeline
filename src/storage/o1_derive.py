"""Derive an immutable checked-rowspan candidate from an existing verified repair."""

import re
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from src.step1_ingest.processing.quality_gate import (
    analyze,
    check_gate,
    clean_with_log,
    normalize,
    project,
)
from src.step1_ingest.processing.rowspan_proof import VERSION, proven

from .fs_utils import atomic, check, digest, encode, jsonl, put, read, sha
from .jsonl_backend import publish_run, validate
from .policy import inputs


def restore_glyphs(pair, pages, audit):
    """Only one-to-one typographic changes, uniquely corroborated by PDF text."""
    middle, raw = pair

    def fold(s):
        return s.translate(str.maketrans({"“": '"', "”": '"', "．": "."}))

    changes = []
    for i, page in enumerate(raw["pages"]):
        text = re.sub(r"\s+", "", pages[i])
        for j, block in enumerate(page["blocks"]):
            if block["type"] != "table":
                continue
            html = block["content"]
            offsets = [
                m.start()
                for m in re.finditer(r"<[^>]*>|[^\s]", html)
                if not m[0].startswith("<")
            ]
            plain = "".join(html[k] for k in offsets)
            if not plain or plain in text or fold(text).count(fold(plain)) != 1:
                continue
            start = fold(text).index(fold(plain))
            orig = text[start : start + len(plain)]
            (body,) = [
                x
                for x in middle["pages"][i]["blocks"][j]["content"]
                if x["type"] == "table_body"
            ]
            check(body["content"] == html, "glyph source")
            chars = list(html)
            for n, (a, b) in enumerate(zip(plain, orig, strict=True)):
                if a != b:
                    check(
                        (a, b) in [('"', "“"), ('"', "”"), (".", "．")],
                        "unapproved glyph substitution",
                    )
                    chars[offsets[n]] = b
                    changes.append(
                        {
                            "page": i + 1,
                            "block": j,
                            "html_offset": offsets[n],
                            "pdf_nonspace_offset": start + n,
                            "before": a,
                            "after": b,
                            "page_text_sha256": digest(text.encode()),
                        }
                    )
            block["content"] = body["content"] = "".join(chars)
    audit["glyphs"] = changes


def upgrade(pair, pages, audit, prior, *, glyphs=False):
    middle, raw = pair
    if glyphs:
        restore_glyphs(pair, pages, audit)
    proof = []
    for i, page in enumerate(raw["pages"][:-1]):
        tables = [(j, b) for j, b in enumerate(page["blocks"]) if b["type"] == "table"]
        following = [
            (j, b)
            for j, b in enumerate(raw["pages"][i + 1]["blocks"])
            if b["type"] == "table"
        ]
        if not tables or not following:
            continue
        j, left = tables[-1]
        k, right = following[0]
        if not right.get("continues_prev") or not proven(
            left["content"], right["content"]
        ):
            continue
        for idx, pos, block in ((i, j, left), (i + 1, k, right)):
            (caption,) = block["captions"]
            check(not block["footnotes"], "table annotations")
            (body,) = [
                v
                for v in middle["pages"][idx]["blocks"][pos]["content"]
                if v["type"] == "table_body"
            ]
            check(block["content"] == body["content"], "table rendering")
            original = re.sub(r"\s+", "", pages[idx])
            text = caption["content"] + re.sub("<[^>]*>", "", block["content"])
            compact = re.sub(r"\s+", "", text)
            if compact not in original:
                check(compact.replace(":", "：") in original, "PDF table text mismatch")
                body["content"] = block["content"] = block["content"].replace(":", "：")
                audit["edits"].append(
                    [idx + 1, pos, "restore fullwidth colon from PDF"]
                )
            proof.append([idx, pos, caption["content"], digest(original.encode())])
    check(proof, "no complete PDF row proof")
    audit.update(replayed_repair=prior, rowspan_proof=proof)
    for obj in pair:
        obj["metadata"]["producer"]["version"] += VERSION


def derive(doc, rid, *, glyphs=True):
    from .o1_repair import verify_run

    old, _ = verify_run(doc, rid)
    run = doc / "runs" / rid
    parsed = run / "parsed"
    s = old["source_sha256"]
    original = doc / "original" / (s + ".pdf")
    pages, _ = inputs(original, run, "repair", s)
    audit = read(parsed / "_intermediate/audit.json")
    check("rowspan_proof" not in audit, "already derived")
    names = ("middle_json.json", "structured_content.json")
    pair = [read(parsed / n) for n in names]
    upgrade(pair, pages, audit, old["result_sha256"], glyphs=glyphs)
    raw = {n: encode(v) for n, v in zip(names, pair, strict=True)}
    raw.update(
        {f"images/{p.name}": p.read_bytes() for p in (parsed / "images").iterdir()}
    )
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for n, b in sorted(raw.items()):
            # No compressor, host OS or clock differences in the result identity.
            info = ZipInfo(n)
            info.create_system = 3
            info.external_attr = 0o600 << 16
            z.writestr(info, b)
    r = digest(buf.getvalue())
    audit["derived"] = r
    archive = {
        "result.zip": buf.getvalue(),
        "record.json": (parsed / "_archive/record.json").read_bytes(),
        "original.pdf": original.read_bytes(),
    }
    with TemporaryDirectory() as tmp:
        a = Path(tmp) / s
        for n, b in archive.items():
            put(a / n, b)
        for n, b in raw.items():
            put(a / "raw" / n, b)
        m4 = normalize(a)
        clean, log = clean_with_log(m4, "v2")
        st, review = analyze(clean)
        artifact = project(st, review, checked_rows=True)
        artifact["cleaner_mode"] = "v2"
        report = check_gate(st, a, artifact, checked_rows=True)
    check(
        report["source_verified"]
        and report["status"] != "FAILED"
        and any(
            e["decision"] == "join"
            and "verified_local_rowspan_and_sequence" in e["reasons"]
            for e in artifact["relations"]
        ),
        "unverified continuation",
        report["gate"]["risk_counts"],
    )
    files = {"parsed/" + n: b for n, b in raw.items()}
    files.update({"parsed/_archive/" + n: b for n, b in archive.items()})
    files.update(
        {n: (run / n).read_bytes() for n in old["files"] if n.startswith("crops/")}
    )
    for name, obj in (
        ("m4", m4.model_dump(mode="json")),
        ("m5", log),
        ("structured", st.model_dump(mode="json")),
        ("semantic_units", artifact),
        ("m7", report),
        ("audit", audit),
    ):
        files[f"parsed/_intermediate/{name}.json"] = encode(obj)
    files.update(
        {
            "quality/gate.json": encode(report),
            "quality/m7_report.json": encode(report),
            "quality/issues.jsonl": jsonl(report["issues"]),
            "units.jsonl": jsonl(artifact["units"]),
            "chunks.jsonl": b"",
        }
    )
    meta = dict(
        old,
        result_sha256=r,
        run_id="r" + r[:12],
        decision="block",
        chunks=0,
        selected=0,
        copies={},
        units=len(artifact["units"]),
        ready=sum(u["status"] == "ready" for u in artifact["units"]),
        files={k: digest(v) for k, v in files.items()},
        ontology_only=True,
        previous_repair=rid,
    )
    if glyphs:
        meta["glyph_policy"] = "unique-pdf-v1"
    validate(meta, report, artifact, [])
    manifest = read(doc / "manifest.json")
    if meta["run_id"] in manifest["runs"]:
        existing, _ = verify_run(doc, meta["run_id"])
        check(existing == meta, "immutable run mismatch")
        return meta["run_id"]
    publish_run(doc, meta, files)
    manifest["runs"][meta["run_id"]] = sha(doc / "runs" / meta["run_id"] / "run.json")
    atomic(doc / "manifest.json", encode(manifest))
    verify_run(doc, meta["run_id"])
    return meta["run_id"]
