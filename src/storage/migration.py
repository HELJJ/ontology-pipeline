import argparse
import csv
import io
import json
from collections import defaultdict

from .audit import leaks, regression, totals
from .compat_legacy import plan, sync
from .fs_utils import (
    BACKUP,
    LEGACY,
    LOCK,
    ROOT,
    check,
    digest,
    encode,
    guard,
    jsonl,
    put,
    read,
    sha,
)
from .indexer import indexes, rebuild
from .jsonl_backend import build, publish_run, references, sources
from .publication import snapshot
from .review_projector import append_history, project


def execute(mode):
    guard()
    hashes, times, db = sync()
    check(__debug__, "optimized mode not supported")
    docs, ms = plan(hashes)
    owner = ROOT / "migration.json"
    token = encode(dict(schema=1, sync=hashes[LEGACY / "sync_manifest.json"]))
    if owner.exists():
        check(owner.read_bytes() == token, owner)
    else:
        check(
            mode != "verify" and not any(ROOT.iterdir()) and not BACKUP.exists(),
            "nonempty or unowned target",
        )
        if mode == "apply":
            put(owner, token)

    def emit(p, b):
        if mode == "apply":
            put(p, b)
        if mode != "dry":
            check(p.read_bytes() == b, p)

    runs = {}
    current = {}
    positions = defaultdict(set)
    ref = references()
    for m in ms.values():
        m["runs"] = {}
    for n, d in docs.items():
        doc = ROOT / "docs" / d["doc_id"]
        s = d["SHA256"]
        m = ms[d["主件"]]
        original = d["file"].read_bytes()
        check(
            digest(original) == s
            and d["file"].suffix.lower() == (".pdf" if n.isdigit() else ".docx"),
            s,
        )
        emit(doc / "original" / (s + d["file"].suffix.lower()), original)
        parent = baseline = None
        for args in sources(d):
            kind, archive, _, _ = args
            meta, files = build(d, *args, ref, hashes)
            rid = meta["run_id"]
            r = meta["result_sha256"]
            meta["primary"] = d["主件"] == n
            if kind in ("repair", "candidate"):
                check(parent and baseline, n)
                meta["parent_run_id"] = parent
                if kind == "repair":
                    check(read(archive.parent / "audit.json")["parent"] == baseline, n)
            else:
                parent = rid
                baseline = r
            if meta["primary"] and kind != "candidate":
                current[d["doc_id"]] = rid
            check((s, r) not in runs and rid not in m["runs"], rid)
            runs[s, r] = meta, archive
            m["runs"][rid] = digest(encode(meta))
            for c in files["chunks.jsonl"].splitlines():
                for u in json.loads(c)["units"]:
                    positions[kind, n].update(
                        (z["physical_page"], z["evidence"]["block_idx"])
                        for z in u["sources"]
                    )
            if mode == "apply":
                publish_run(doc, meta, files)
            if mode != "dry":
                run = doc / "runs" / rid
                check(
                    (run / "run.json").read_bytes() == encode(meta)
                    and (run / "crops").is_dir(),
                    run,
                )
                check(
                    {str(p.relative_to(run)) for p in run.rglob("*") if p.is_file()}
                    == set(files) | {"run.json"},
                    run,
                )
                for k, b in files.items():
                    check((run / k).read_bytes() == b, run, k)
    histories = project(db, runs)
    for t in ("active_results", "candidates", "activations"):
        for row in db[t]:
            check((row["document_id"], row["result_sha256"]) in runs, t)
    counts = {k: len(v) for k, v in db.items()}
    check(
        {x["document_id"] for x in db["assets"]}
        == {x["document_id"] for x in db["active_results"]},
        "assets",
    )
    check(len(runs) == 143 and len(histories) == 6, "run and event ownership")
    check(
        sum(
            len(e["bindings"])
            for history in histories.values()
            for e in history
            if e["source_sha256"].startswith("f554ea94")
        )
        == 20,
        "overlay",
    )
    check(
        sum(bool(json.loads(x["state"])["summary"].get("waiver")) for x in db["heads"])
        == 1,
        "waiver",
    )
    check(
        counts
        == dict(
            assets=8, active_results=8, candidates=9, heads=6, events=26, activations=2
        ),
        counts,
    )
    stats = totals([x[0] for x in runs.values()])
    stats.update(
        docs=len(ms),
        runs=len(runs),
        originals=len(docs),
        sqlite=counts,
        legacy_files=len(hashes) - 1,
    )
    audit = leaks(positions, {n for n, d in docs.items() if d.get("原门禁") == "block"})
    print(json.dumps([stats, audit], ensure_ascii=False), flush=True)
    if mode == "dry":
        check(
            all(p.stat().st_mtime_ns == t for p, t in times.items()), "source changed"
        )
        return
    emit(ROOT / "ledger.json", encode(db))
    emit(BACKUP / "ledger.json", encode(db))
    for m in ms.values():
        key = m["doc_id"]
        doc = ROOT / "docs" / key
        events = histories.get(key, [])
        for p in (BACKUP / key / "reviews.jsonl", doc / "reviews.jsonl"):
            if mode == "apply":
                append_history(p, events)
            check(p.read_bytes() == jsonl(events), p)
        m["reviews_sha256"] = digest(jsonl(events))
        emit(doc / "manifest.json", encode(m))
        check({p.name for p in (doc / "runs").iterdir()} == set(m["runs"]), doc)
        check(
            {p.stem for p in (doc / "original").iterdir()}
            == {o["source_sha256"] for o in m["originals"]}
            and len(list((doc / "original").iterdir())) == len(m["originals"]),
            doc,
        )
    check({p.name for p in (ROOT / "docs").iterdir()} == set(current), "extra docs")
    for key, rid in current.items():
        path = ROOT / "docs" / key / "current.json"
        if mode == "apply" and not path.exists():
            indexes(ROOT, only=key, pointer=dict(run_id=rid))
        emit(path, encode(dict(run_id=rid)))
    if mode == "apply" and not (ROOT / "indexes").exists():
        rebuild(ROOT)
    expected = indexes(ROOT)
    check(snapshot(ROOT) == expected, 'unpublished or stale indexes')
    audit.update(regression(ROOT, expected))
    check(sync()[:2] == (hashes, times), "legacy changed")
    audit.update(
        sync_sha256=sha(LEGACY / "sync_manifest.json"),
        max_path=max(len(str(p)) for p in (ROOT / "docs").rglob("*")),
        max_doc_id=max(map(len, current)),
    )
    check(audit["max_path"] <= 180 and audit["max_doc_id"] <= 64, "path budget")
    print(json.dumps(audit, ensure_ascii=False))
    report = ROOT / "reports" / ("phase01-" + audit["sync_sha256"][:10])
    buf = io.StringIO()
    fields = "doc_id number run_id kind source_sha256 result_sha256 status decision units ready selected chunks primary".split()
    writer = csv.DictWriter(buf, fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(x[0] for x in runs.values())
    for k, b in [
        ("coverage.csv", buf.getvalue().encode("utf-8-sig")),
        ("quality_summary.json", encode(stats)),
        ("regression.json", encode(audit)),
    ]:
        emit(report / k, b)
    check(audit["bm25_pass"], "retrieval thresholds", audit["bm25"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    check(args.apply != args.dry_run, "choose exactly one mode")
    with LOCK:
        execute("apply" if args.apply else "dry")
