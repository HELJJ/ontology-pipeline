"""Offline, single-owner cutover. Operates on an explicit, stopped deployment only."""

import argparse
import os
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from src.storage.cutover import events, journal, lease, ledger_path, recover, verify_log
from src.storage.freshness import check_authority, verify
from src.storage.fs_utils import (
    DATA,
    LOCK,
    ROOT,
    atomic,
    check,
    digest,
    encode,
    guard,
    inventory,
    read,
    sha,
)
from src.storage.publication import invalidate, publish
from src.storage.publication import snapshot as published

MARKER = DATA / "phase3.json"
FENCE = DATA / "stopped.json"
OLD = DATA / "wb/demo.sqlite"
NEW = ROOT / "operations/workbench.sqlite"
PARTS = ("wb", "ontology-data", "backups", "phase3.json", "release")


def db_open(path, access="ro"):
    check(path.is_file() and path.resolve() == path and path.stat().st_nlink == 1, path)
    return closing(
        sqlite3.connect(path.as_uri() + "?mode=" + access, uri=True, timeout=1)
    )


def audit(path):
    builds = DATA / "wb/storage/ontology/builds.sqlite"
    if builds.exists():
        with db_open(builds) as db:
            check(
                db.execute("pragma integrity_check").fetchone() == ("ok",),
                "build integrity",
            )
            check(
                not db.execute(
                    "select 1 from builds where json_extract(snapshot,'$.state.status') in ('running','queued')"
                ).fetchone(),
                "drain ontology builds",
            )
    with db_open(path) as db:
        db.execute("BEGIN")
        check(
            db.execute("pragma integrity_check").fetchall() == [("ok",)]
            and not db.execute("pragma foreign_key_check").fetchall(),
            "sqlite integrity",
        )
        check_authority(db)
        check(
            not db.execute(
                "select 1 from parse_tasks where status not in ('succeeded','failed','cancelled')"
            ).fetchone()
            and not db.execute(
                "select 1 from jobs where json_extract(job,'$.status') in ('queued','running')"
            ).fetchone()
            and not db.execute(
                "select 1 from preparations where status in ('queued','pending','running')"
            ).fetchone(),
            "drain workers",
        )
        for table, col, key, suffix in (
            ("assets", "pdf_path", "document_id", ""),
            ("candidates", "archive_path", "result_sha256", "result.zip"),
        ):
            for name, expected in db.execute(f"select {col},{key} from {table}"):
                p = Path(name) / suffix
                check(
                    p.resolve().is_relative_to(DATA)
                    and p.resolve() == p
                    and sha(p) == expected,
                    p,
                )
        for blob, checksum in db.execute(
            "select artifacts,checksum from preparations where status='ready'"
        ):
            check(digest(blob) == checksum, "preparation digest")
        rows = events(db)
        check(
            [r[0] for r in rows] == list(range(1, len(rows) + 1)),
            "noncontiguous history",
        )
        print(
            path,
            {
                t: db.execute("select count(*) from " + t).fetchone()[0]
                for t in (
                    "assets",
                    "candidates",
                    "active_results",
                    "heads",
                    "events",
                    "batches",
                    "batch_items",
                    "jobs",
                    "preparations",
                )
            },
            digest(encode(rows)),
        )
        return rows


def files(base):
    result = {}
    for name in PARTS:
        root = base / name
        for p in [root, *root.rglob("*")]:
            check(not p.is_symlink() and p.resolve() == p, p)
            if p.is_file():
                check(
                    p.stat().st_nlink == 1
                    and not p.name.endswith(("-wal", "-shm", "-journal")),
                    p,
                )
                result[p.relative_to(base).as_posix()] = sha(p)
    return result


def snapshot(destination):
    check(
        destination.is_absolute()
        and destination.resolve() == destination
        and not destination.is_relative_to(DATA)
        and not destination.exists(),
        destination,
    )
    destination.mkdir(mode=0o700)
    before = files(DATA)
    for name in PARTS:
        p = DATA / name
        if p.is_dir():
            shutil.copytree(p, destination / name)
        elif p.exists():
            shutil.copy2(p, destination / name)
    check(files(destination) == before == files(DATA), "source changed during backup")
    atomic(destination / "checks.json", encode({"root": str(DATA), "files": before}))
    print("backup", destination, len(before), digest(encode(before)))
    return before


def validate(source):
    record = read(source / "checks.json")
    check(
        record["root"] == str(DATA) and files(source) == record["files"], "backup drift"
    )
    return record["files"]


def restore(source):
    expected = validate(source)
    check(all(not (DATA / p).exists() for p in PARTS), "restore to empty original path")
    atomic(FENCE, encode("restoring"))
    for name in PARTS:
        p = source / name
        if p.is_dir():
            shutil.copytree(p, DATA / name)
        elif p.exists():
            shutil.copy2(p, DATA / name)
    check(files(DATA) == expected, "restore drift")
    audit(ledger_path(DATA))
    print("restored", len(expected), digest(encode(expected)))


def sync():
    from storage_bridge import reconcile

    path = ledger_path(DATA)
    if MARKER.exists():
        with db_open(path, "rw") as db, db:
            db.execute("begin immediate")
            recover(db)
    audit(path)
    with db_open(path) as db:
        db.execute("begin")
        verify_log(db)
        atomic(ROOT / "ledger.pending", encode({"status": "reconcile"}))
        invalidate(ROOT)
        reconcile(db)
    verify(ROOT, logs=True)
    publish(ROOT)
    print("published", inventory(ROOT / "indexes"))


def switch(target):
    src = ledger_path(DATA)
    dst = NEW if target == "v2" else DATA / "wb/rollback.sqlite"
    check(src != dst and (MARKER.exists() or target == "v2"), "invalid transition")
    verify(ROOT, logs=True)
    rows = audit(src)
    if not MARKER.exists():
        seed = journal(DATA) / "seed.json"
        check(not seed.exists(), "journal exists")
        atomic(
            seed,
            encode(
                {"events": rows, "count": len(rows), "digest": digest(encode(rows))}
            ),
        )
    with db_open(src) as db:
        stage = dst.with_suffix(".staging")
        check(not stage.exists() and not dst.is_symlink(), "staging conflict")
        with closing(sqlite3.connect(stage)) as out:
            db.backup(out)
        check(audit(stage) == rows, "copy drift")
        os.replace(stage, dst)
    atomic(MARKER, encode(target))
    verify(ROOT, logs=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "op",
        choices=[
            "freeze",
            "backup",
            "restore",
            "sync",
            "switch",
            "rollback",
            "resume",
            "archive",
            "verify",
        ],
    )
    parser.add_argument("paths", type=Path, nargs="*")
    args = parser.parse_args()
    check(os.getenv("ONTOLOGY_DATA_ROOT") == str(ROOT), "explicit binding required")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/workbench-api"))
    start = time.monotonic()
    with lease(DATA), LOCK:
        guard()
        if args.op == "freeze":
            atomic(FENCE, encode("stopped"))
            audit(ledger_path(DATA))
        elif args.op == "restore":
            (source,) = args.paths
            restore(source)
        elif args.op == "verify":
            audit(ledger_path(DATA))
            verify(ROOT, logs=True)
        else:
            check(FENCE.is_file(), "freeze first")
            if args.op == "backup":
                a, b = args.paths
                check(snapshot(a) == snapshot(b), "backup divergence")
            elif args.op == "sync":
                sync()
            elif args.op in ("switch", "rollback"):
                a, b = args.paths
                check(
                    a.resolve() != b.resolve() and not a.samefile(b),
                    "two independent backups required",
                )
                check(
                    validate(a) == validate(b) == files(DATA),
                    "fresh matching backups required",
                )
                switch("v2" if args.op == "switch" else "legacy")
            elif args.op == "archive":
                check(
                    read(MARKER) == "v2"
                    and OLD.is_file()
                    and OLD.resolve() == OLD
                    and OLD.stat().st_nlink == 1,
                    "archive refused",
                )
                verify(ROOT, logs=True)
                OLD.chmod(0o400)
                print("archived", sha(OLD))
            elif args.op == "resume":
                published(ROOT)
                audit(ledger_path(DATA))
                verify(ROOT, logs=True)
                check(
                    not (ROOT / "ledger.pending").exists()
                    and inventory(ROOT / "indexes")
                    == read(ROOT / "publication.json")["files"],
                    "not published",
                )
                FENCE.unlink()
    print(args.op, round(time.monotonic() - start, 3), "s")


if __name__ == "__main__":
    main()
