"""Bind the operational ledger to the M3 store without submitting commands twice."""

import json
import logging
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from src.storage.runtime import mode


def _link_evidence(archive, parsed):
    # Windows service accounts may not hold SeCreateSymbolicLinkPrivilege.
    if os.name == "nt":
        shutil.copytree(parsed, archive / "raw")
        shutil.copyfile(parsed / "_archive/result.zip", archive / "result.zip")
    else:
        (archive / "raw").symlink_to(parsed, target_is_directory=True)
        (archive / "result.zip").symlink_to(parsed / "_archive/result.zip")


def checked_sample(row, sample):
    if mode() == "legacy" or sample is None:
        return sample
    from samples import assemble

    from src.storage.fs_utils import LOCK, check, read, sha
    from src.storage.store import JsonlBackend

    source, result = row["document_id"], row["result_sha256"]
    store = JsonlBackend()
    with LOCK:
        key = store.resolve_doc_id(source_sha256=source)
        check(key, "missing document")
        matches = [
            m
            for m in store.list_runs(key)
            if (m["source_sha256"], m["result_sha256"]) == (source, result)
        ]
        check(matches, "unmapped result")
        meta = matches[0]
        run = store.doc(key) / "runs" / meta["run_id"]
        pdf = store.get_original_path(key, source)
        for name, h in meta["files"].items():
            check(sha(run / name) == h, "run drift")
        parsed = run / "parsed"
        check(sha(parsed / "_archive/result.zip") == result, "result drift")
        if meta["kind"] == "repair":
            from src.storage.fs_utils import encode
            from src.storage.o1_repair import verify_run

            check(row["prep_status"] == "ready", "repair not prepared")
            from preparation import baseline

            _, data = verify_run(store.doc(key), run.name)
            projected = baseline(dict(dict(row), pdf_path=str(pdf)), encode(data))
            check(
                projected[0] == sample[0] and projected[2:] == sample[2:],
                "repair sample mismatch",
            )
            return projected
        if meta["status"] == "pending":
            # M5–7 is a checksummed preparation BLOB, never a released run.
            check(row["prep_status"] == "ready", "candidate not prepared")
            with TemporaryDirectory() as tmp:
                import os
                import sqlite3
                from contextlib import closing
                from hashlib import sha256

                from preparation import baseline

                from src.storage.fs_utils import DATA

                dbpath = Path(os.environ["WB_DB"]).resolve()
                check(dbpath.is_relative_to(DATA), "outside isolated mirror")
                with closing(
                    sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    blob, checksum = db.execute(
                        "SELECT artifacts,checksum FROM preparations WHERE document_id=? AND result_sha256=? AND status='ready'",
                        (source, result),
                    ).fetchone()
                check(sha256(blob).hexdigest() == checksum, "preparation drift")
                archive = Path(tmp) / source
                archive.mkdir()
                _link_evidence(archive, parsed)
                projected = baseline(
                    dict(dict(row), archive_path=str(archive), pdf_path=str(pdf)), blob
                )
                equal = projected[0] == sample[0] and projected[2:] == sample[2:]
                if mode() == "dual_verify":
                    logging.getLogger(__name__).warning(
                        "dual_verify prepared %s equal=%s", source[:8], equal
                    )
                    return sample
                check(equal, "prepared sample mismatch")
                return projected
        check(meta["kind"] == "baseline", "unsupported review source")
        base = parsed / "_intermediate"
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / source
            archive.mkdir()
            _link_evidence(archive, parsed)
            projected = assemble(
                archive,
                None,
                pdf,
                source,
                "v2",
                read(base / "m5/cleaned.json"),
                read(base / "m5/cleaning_log.json"),
                read(base / "m6/structured.json"),
                read(base / "m6/semantic_units.json"),
                read(run / "quality/m7_report.json"),
            )
        projected[0].name = sample[0].name
        for old, new in zip(sample[2], projected[2], strict=True):
            new.blocks.extend(b for b in old.blocks if b.source == "docling")
        equal = projected[0] == sample[0] and projected[2:] == sample[2:]
        if mode() == "dual_verify":
            logging.getLogger(__name__).warning(
                "dual_verify sample %s equal=%s", source[:8], equal
            )
            return sample
        check(equal, "sample mismatch")
        return projected


def cursor(db):
    from src.storage.o1_journal import managed, rows

    if db.execute("pragma user_version").fetchone()[0] != 2:
        return None
    return (
        db.execute("select max(seq) from events").fetchone()[0],
        tuple(map(tuple, db.execute("select batch,state from heads order by batch"))),
        tuple(
            map(tuple, db.execute("select * from active_results order by document_id"))
        ),
        tuple(
            map(
                tuple,
                db.execute(
                    "select document_id,result_sha256 from preparations where status='ready' order by 1,2"
                ),
            )
        ),
        managed(db),
        rows(db),
    )


def bind_ledger(ledger):
    """Stop old published bytes from surviving an intervening legacy-only write."""
    # A standalone legacy deployment has no projection. A bound mirror uses
    # one write barrier in every read mode, including rollback.
    import os

    if (
        mode() == "legacy"
        and not os.getenv("ONTOLOGY_DATA_ROOT")
        and ledger.path.parent.name != "wb"
    ):
        return
    from src.storage.cutover import ledger_path
    from src.storage.fs_utils import DATA, LOCK, ROOT, atomic, check, encode, read

    if ledger.path.resolve() != ledger_path(DATA):
        check(mode() == "legacy", "noncanonical workbench ledger")
        return
    if (DATA / "phase3.json").exists():
        from src.storage.cutover import recover

        with ledger.transaction() as db, LOCK:
            recover(db)
    ledger.project_storage = True
    from src.storage.freshness import baseline, binding
    from src.storage.publication import invalidate

    with ledger.transaction() as db, LOCK:
        actual = list(
            map(tuple, db.execute("select seq,batch,event from events order by seq"))
        )
        from src.storage.fs_utils import lines

        if (ROOT / "review.pending").exists():
            check((ROOT / "ledger.pending").exists(), "detached pending review")
            from src.storage.store import JsonlBackend

            resume_projection(JsonlBackend(), actual, read(ROOT / "review.pending"))
        expected = sorted(
            (e["seq"], e["batch"], e["event"])
            for p in (ROOT / "docs").iterdir()
            for e in lines(p / "reviews.jsonl")
        )
        selected = dict(db.execute("select * from active_results"))
        marker = ROOT / "projected_active.json"
        prior = (
            read(marker)
            if marker.exists()
            else {
                x["document_id"]: x["result_sha256"]
                for x in read(ROOT / "ledger.json")["active_results"]
            }
        )
        token = ROOT / "projected_ledger.json"
        recorded = read(token) if token.exists() else baseline(ROOT)
        if (
            binding(db) != recorded
            or actual != expected
            or prior != selected
            or (ROOT / "ledger.pending").exists()
        ):
            atomic(ROOT / "ledger.pending", encode({"status": "reconcile"}))
            invalidate(ROOT)
            reconcile(db)


def commit(db, before):
    if before is None or not db.total_changes or cursor(db) == before:
        return
    from src.storage.fs_utils import LOCK, ROOT, atomic, encode
    from src.storage.publication import invalidate

    with LOCK:
        from src.storage.o1_journal import preserve, verify

        after = cursor(db)
        if after[-2] != before[-2]:
            from src.storage.fs_utils import check
            from src.storage.o1_journal import enroll

            check(
                after[:3] == before[:3] and after[-1] == before[-1],
                "mixed O1 enrollment",
            )
            enroll(db, before[-2])
        if after[-1] != before[-1]:
            from src.storage.freshness import binding
            from src.storage.fs_utils import check

            check(after[:-1] == before[:-1], "mixed O1 commit")
            preserve(db, before[-1])
            expected = binding(db)
            db.commit()
            atomic(ROOT / "projected_ledger.json", encode(expected))
            return
        verify(db)
        # A failed commit or a stopped projector leaves a durable rebuild barrier.
        atomic(ROOT / "ledger.pending", encode({"status": "reconcile"}))
        invalidate(ROOT)
        from src.storage.cutover import append

        append(db, before)
        journaled = (ROOT.parent / "phase3.json").exists() and cursor(db)[0] != before[
            0
        ]
        try:
            db.commit()
        except Exception as exc:
            if journaled:
                from fastapi import HTTPException

                raise HTTPException(
                    503,
                    "Review journaled. Verify audit after recovery before resubmitting.",
                ) from exc
            raise
        try:
            reconcile(db)
        except Exception:
            logging.getLogger(__name__).exception(
                "ledger committed, publication blocked until reconcile"
            )


def reconcile(db):
    from src.storage.fs_utils import LOCK, ROOT, atomic, check, encode, read, sha
    from src.storage.intake import parse, stage
    from src.storage.review_projector import anchor, append_history
    from src.storage.revision import revision
    from src.storage.store import JsonlBackend

    store = JsonlBackend()
    with LOCK:
        baseline = read(ROOT / "ledger.json")
        active = {
            x["document_id"]: x["result_sha256"] for x in baseline["active_results"]
        }
        for source, result, path, name, archive in db.execute("""
            SELECT a.document_id,c.result_sha256,a.pdf_path,a.name,c.archive_path
            FROM candidates c JOIN assets a USING(document_id)
            JOIN preparations p USING(document_id,result_sha256) WHERE p.status='ready'""").fetchall():
            key = store.resolve_doc_id(source_sha256=source)
            if key and any(m["result_sha256"] == result for m in store.list_runs(key)):
                continue
            check(
                sha(Path(path)) == source
                and sha(Path(archive) / "result.zip") == result,
                "candidate drift",
            )
            stage(store, Path(path), name)
            parse(
                store,
                source,
                archive=Path(archive),
                expected=store.get_current(key)["run_id"] if key else None,
                activate=not key,
            )
        for source, result in db.execute("select * from active_results").fetchall():
            key = store.resolve_doc_id(source_sha256=source)
            manifest = store.get_manifest(key)
            if active.get(source) == result:
                # The frozen workbench and offline pointers intentionally differ on 3/41/101.
                # Restore that exact baseline only if there was a later selection.
                if manifest.pop("activation_hold", None):
                    atomic(store.doc(key) / "manifest.json", encode(manifest))
                if manifest.get("workbench_previous_run"):
                    previous = manifest.pop("workbench_previous_run")
                    store.set_current(
                        key,
                        {"run_id": previous},
                        expected_prev_run_id=store.get_current(key)["run_id"],
                    )
                    atomic(store.doc(key) / "manifest.json", encode(manifest))
                continue
            (match,) = (m for m in store.list_runs(key) if m["result_sha256"] == result)
            if match["status"] == "verified":
                if source in active and "workbench_previous_run" not in manifest:
                    manifest["workbench_previous_run"] = store.get_current(key)[
                        "run_id"
                    ]
                    atomic(store.doc(key) / "manifest.json", encode(manifest))
                if manifest.pop("activation_hold", None):
                    atomic(store.doc(key) / "manifest.json", encode(manifest))
                store.set_current(
                    key,
                    {"run_id": match["run_id"]},
                    expected_prev_run_id=store.get_current(key)["run_id"],
                )
            else:
                # A prepared workbench candidate is not a verified storage run.
                manifest["activation_hold"] = result
                atomic(store.doc(key) / "manifest.json", encode(manifest))
        raw = list(
            map(tuple, db.execute("select seq,batch,event from events order by seq"))
        )
        intent = ROOT / "review.pending"
        if intent.exists():
            resume_projection(store, raw, read(intent))
        logs = {
            p.name: list(store.iter_reviews(p.name)) for p in (ROOT / "docs").iterdir()
        }
        existing = sorted(
            (e["seq"], e["batch"], e["event"]) for rows in logs.values() for e in rows
        )
        check(
            raw[: len(existing)] == existing
            and len(existing) >= len(baseline["events"]),
            "ledger prefix conflict",
        )
        for seq, batch, payload in raw[len(existing) :]:
            source, result = batch.split(":")
            key = store.resolve_doc_id(source_sha256=source)
            (meta,) = (
                m
                for m in store.list_runs(key)
                if m["source_sha256"] == source and m["result_sha256"] == result
            )
            doc = store.doc(key)
            structured = (
                doc / "runs" / meta["run_id"] / "parsed/structured_content.json"
            )
            check(
                sha(structured) == meta["files"]["parsed/structured_content.json"],
                "source drift",
            )
            event = json.loads(payload)
            pages = read(structured)["pages"]
            bindings = [
                anchor(e["block_id"], pages) for e in event["command"].get("edits", [])
            ]
            rows = logs[key]
            backup = store.backup / key / "reviews.jsonl"
            check(
                (backup.read_bytes() if backup.exists() else b"")
                == (doc / "reviews.jsonl").read_bytes(),
                "backup mismatch",
            )
            rows.append(
                {
                    "seq": seq,
                    "batch": batch,
                    "event": payload,
                    "source_sha256": source,
                    "result_sha256": result,
                    "run_id": meta["run_id"],
                    "structured_sha256": sha(structured),
                    "bindings": bindings,
                    "action": event["action"],
                    "version": event["version"],
                }
            )
            state = revision(rows, meta, structured)
            atomic(intent, encode({"key": key, "rows": rows}))
            append_history(backup, rows)
            append_history(doc / "reviews.jsonl", rows)
            manifest = store.get_manifest(key)
            manifest["reviews_sha256"] = sha(doc / "reviews.jsonl")
            atomic(doc / "manifest.json", encode(manifest))
            if (
                state.key
                and state.status == "approved"
                and not state.foreign_change
                and store.get_current(key)["run_id"] == meta["run_id"]
            ):
                store.recompute_review(key, expected_version=state.version)
            intent.unlink()
        atomic(
            ROOT / "projected_active.json",
            encode(dict(db.execute("select * from active_results"))),
        )
        from src.storage.freshness import binding

        atomic(ROOT / "projected_ledger.json", encode(binding(db)))
        (ROOT / "ledger.pending").unlink(missing_ok=True)


def resume_projection(store, raw, intent):
    """Finish only a byte-identical interrupted projection, never truncate a log."""
    import os

    from src.storage.fs_utils import ROOT, atomic, check, digest, encode, jsonl, sha
    from src.storage.revision import revision

    key, rows = intent["key"], intent["rows"]
    doc = store.doc(key)
    tail = rows[-1]
    meta = store.get_run(key, tail["run_id"])
    structured = doc / "runs" / tail["run_id"] / "parsed/structured_content.json"
    check(
        sha(structured)
        == tail["structured_sha256"]
        == meta["files"]["parsed/structured_content.json"],
        "pending source drift",
    )
    check(
        tail["batch"] == meta["source_sha256"] + ":" + meta["result_sha256"],
        "pending batch",
    )
    for row in rows:
        check(
            0 < row["seq"] <= len(raw)
            and raw[row["seq"] - 1] == (row["seq"], row["batch"], row["event"]),
            "pending event conflict",
        )
    state = revision(rows, meta, structured)
    previous, expected = jsonl(rows[:-1]), jsonl(rows)
    manifest = store.get_manifest(key)
    check(
        manifest["reviews_sha256"] in (digest(previous), digest(expected)),
        "pending manifest conflict",
    )
    for p in (store.backup / key / "reviews.jsonl", doc / "reviews.jsonl"):
        current = p.read_bytes() if p.exists() else b""
        check(
            current.startswith(previous) and expected.startswith(current),
            "pending projection conflict",
        )
        if current != expected:
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("ab") as f:
                f.write(expected[len(current) :])
                f.flush()
                os.fsync(f.fileno())
    manifest["reviews_sha256"] = digest(expected)
    atomic(doc / "manifest.json", encode(manifest))
    if (
        state.key
        and state.status == "approved"
        and not state.foreign_change
        and store.get_current(key)["run_id"] == meta["run_id"]
    ):
        store.recompute_review(key, expected_version=state.version)
    (ROOT / "review.pending").unlink()
