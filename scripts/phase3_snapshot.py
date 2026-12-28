"""Cold or online snapshot of a Windows standalone workbench into an empty private directory."""

import argparse
import hashlib
import json
import shutil
import sqlite3
import time
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path

APP = "wb-upload"
LEDGER = f"{APP}/demo.sqlite"
BUILDS = f"{APP}/storage/ontology/builds.sqlite"
LEASE = f"{APP}/storage/ontology/worker.sqlite"
DBS = (LEDGER, BUILDS, LEASE)
LAUNCH = ("server.py", "control.py", "启动工作台.cmd", "停止工作台.cmd")


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def valid(p):
    check(p.is_file() and not p.is_symlink() and p.resolve() == p, p)
    return p


def ordinary(root):
    for name in LAUNCH:
        yield name, valid(root / name)
    for p in sorted((root / APP).rglob("*")):
        check(not p.is_symlink() and p.resolve() == p, p)
        if p.is_dir():
            continue
        name = p.relative_to(root).as_posix()
        if name in DBS or any(
            name == db + suffix for db in DBS for suffix in ("-wal", "-shm", "-journal")
        ):
            continue
        check(
            name == "wb-upload/env/Lib/site-packages/certifi/cacert.pem"
            or not name.lower().endswith(
                (".sqlite", ".sqlite3", ".db", ".dpapi", ".key", ".pfx", ".pem")
            )
            and not p.name.lower().startswith(".env"),
            "unexpected database or credential: " + name,
        )
        yield name, valid(p)


def signature(root):
    return {name: sha(p) for name, p in ordinary(root)}


def version(db):
    return db.execute("pragma data_version").fetchone()[0]


def readers(stack, source):
    result = {}
    for name in DBS:
        p = valid(source / name)
        db = stack.enter_context(
            closing(sqlite3.connect(p.as_uri() + "?mode=ro", uri=True, timeout=1))
        )
        db.execute("pragma query_only=on")
        check(
            db.execute("pragma journal_mode").fetchone()[0] == "delete",
            "require rollback journal",
        )
        result[name] = db
    return result


def data(dbs):
    db = dbs[LEDGER]
    check(
        not db.execute(
            "select 1 from parse_tasks where status not in ('succeeded','cancelled','failed')"
        ).fetchone(),
        "parse in progress",
    )
    check(
        not db.execute(
            "select 1 from jobs where json_extract(job,'$.status') in ('queued','running')"
        ).fetchone(),
        "review running",
    )
    check(
        not db.execute(
            "select 1 from preparations where status in ('queued','pending','running')"
        ).fetchone(),
        "preparing",
    )
    builds = [
        (k, json.loads(raw)["state"]["status"])
        for k, raw in dbs[BUILDS].execute("select id,snapshot from builds order by id")
    ]
    check(all(s not in ("queued", "running") for _, s in builds), "build in progress")
    check(
        not dbs[LEASE].execute("select 1 from sqlite_master").fetchone(),
        "unexpected lease schema",
    )
    events = db.execute("select seq,batch,event from events order by seq").fetchall()
    check([r[0] for r in events] == list(range(1, len(events) + 1)), "event gap")
    return {
        "seq": len(events),
        "events_sha256": hashlib.sha256(
            (
                json.dumps(events, ensure_ascii=False, separators=(",", ":")) + "\n"
            ).encode()
        ).hexdigest(),
        "builds": [list(x) for x in builds],
        "counts": {
            t: db.execute(f"select count(*) from {t}").fetchone()[0]
            for t in (
                "assets",
                "candidates",
                "active_results",
                "heads",
                "batches",
                "jobs",
                "preparations",
            )
        },
    }


def verify(root):
    m = json.loads(valid(root / "snapshot.json").read_bytes())
    for p in root.rglob("*"):
        check(not p.is_symlink() and p.resolve() == p, p)
        if not p.is_dir():
            check(p.is_file() and p.stat().st_nlink == 1, p)
    check(
        m["files"]
        == {
            p.relative_to(root).as_posix(): sha(valid(p))
            for p in root.rglob("*")
            if p.is_file() and p != root / "snapshot.json"
        },
        "snapshot content changed",
    )
    with ExitStack() as stack:
        dbs = readers(stack, root)
        for db in dbs.values():
            check(
                db.execute("pragma integrity_check").fetchall() == [("ok",)]
                and not db.execute("pragma foreign_key_check").fetchall(),
                "integrity",
            )
        check(data(dbs) == m["watermark"], "watermark mismatch")
        for table, col, digest, suffix in (
            ("assets", "pdf_path", "document_id", ""),
            ("candidates", "archive_path", "result_sha256", "result.zip"),
        ):
            for path, h in dbs[LEDGER].execute(f"select {col},{digest} from {table}"):
                rel = Path(path.replace(chr(92), "/").removeprefix("//?/")).relative_to(
                    Path(m["source"]) / APP
                )
                check(
                    ".." not in rel.parts
                    and sha(valid(root / APP / rel / suffix)) == h,
                    "missing source",
                )
        for raw, h in dbs[LEDGER].execute(
            "select artifacts,checksum from preparations where status='ready'"
        ):
            check(hashlib.sha256(raw).hexdigest() == h, "preparation")
    print(
        root,
        m["point_utc"],
        m["watermark"],
        len(m["files"]),
        sha(root / "snapshot.json"),
    )


def capture(source, out):
    check(
        not out.is_relative_to(source) and not source.is_relative_to(out),
        "separate roots required",
    )
    out.mkdir(mode=0o700)
    with ExitStack() as stack:
        dbs = readers(stack, source)
        before = [version(db) for db in dbs.values()]
        for name, p in ordinary(source):
            dst = out / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dst)
        begin = time.monotonic()
        for db in dbs.values():
            db.execute("begin")
            db.execute("select count(*) from sqlite_master").fetchone()
        point = now()
        watermark = data(dbs)
        for name, db in dbs.items():
            (out / name).parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(out / name)) as dst:
                db.backup(dst)
        for db in dbs.values():
            db.rollback()
        print(
            "overlapping read transactions seconds", round(time.monotonic() - begin, 4)
        )
        files = signature(out)
        check(files == signature(source), "changed side files")
        check(
            before == [version(db) for db in dbs.values()],
            "concurrent commit, discard candidate",
        )
    files.update({name: sha(out / name) for name in DBS})
    meta = {
        "source": str(source),
        "point_utc": point,
        "watermark": watermark,
        "files": files,
    }
    with (out / "snapshot.json").open("x", encoding="utf8") as f:
        json.dump(meta, f, sort_keys=True, ensure_ascii=False)
    verify(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("op", choices=["capture", "verify", "restore"])
    parser.add_argument("source", type=Path)
    parser.add_argument("dest", type=Path, nargs="?")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    start = time.monotonic()
    if args.op == "verify":
        verify(source)
    else:
        check(
            args.dest and args.dest.is_absolute() and args.dest.resolve() == args.dest,
            "use a fresh absolute path",
        )
        out = args.dest
        check(not out.exists() and not out.is_relative_to(source), out)
        if args.op == "capture":
            capture(source, out)
        else:
            verify(source)
            shutil.copytree(source, out)
            verify(out)
    print(args.op, round(time.monotonic() - start, 3), "s")


if __name__ == "__main__":
    main()
