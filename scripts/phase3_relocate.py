"""Rebind paths inside a stopped physical deployment copy, before first cutover."""

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path, PurePosixPath, PureWindowsPath

from src.storage.cutover import lease
from src.storage.fs_utils import DATA, LOCK, ROOT, atomic, check, encode, sha


def main(old):
    wb = DATA / "wb"
    check(
        os.getenv("ONTOLOGY_DATA_ROOT") == str(ROOT)
        and old.rstrip("/\\")
        and not (DATA / "phase3.json").exists()
        and wb.resolve() == wb
        and (ROOT / "ledger.json").is_file(),
        "expected a pre-cutover copy",
    )
    with lease(DATA), LOCK:
        atomic(DATA / "stopped.json", encode("relocating"))
        relocate_copy(wb, old)


def relocate_copy(wb, old):
    """Caller owns an offline physical copy, including the two SQLite files."""
    check(
        wb.resolve() == wb and wb.is_dir() and old.rstrip("/\\"), "invalid deployment"
    )
    prefix = old.replace("\\", "/").rstrip("/") + "/"

    source = PurePosixPath(old) if old.startswith("/") else PureWindowsPath(old)
    uri = (
        "file://"
        + ("" if old.startswith("/") else "/")
        + source.as_posix().rstrip("/")
        + "/storage/ontology/exports/"
    )

    def convert(value):
        if isinstance(value, str) and value.startswith(uri):
            target = wb / "storage/ontology/exports" / value[len(uri) :]
            check(
                target.resolve() == target
                and target.is_file()
                and target.is_relative_to(wb / "storage/ontology/exports"),
                "invalid export",
            )
            return target.as_uri()
        if isinstance(value, dict):
            return {k: convert(v) for k, v in value.items()}
        if isinstance(value, list):
            return [convert(x) for x in value]
        if isinstance(value, str):
            normalized = value.replace("\\", "/").removeprefix("//?/")
            if not normalized.startswith(prefix):
                return value
            target = wb / normalized[len(prefix) :]
            check(
                target.resolve() == target and target.is_relative_to(wb), "unsafe path"
            )
            return str(target)
        return value

    for p in wb.rglob("*"):
        check(
            not p.is_symlink()
            and p.resolve() == p
            and (p.is_dir() or p.stat().st_nlink == 1),
            p,
        )

    with (
        closing(
            sqlite3.connect((wb / "demo.sqlite").as_uri() + "?mode=rw", uri=True)
        ) as db,
        db,
    ):
        db.execute("begin immediate")
        sql = db.execute(
            "select sql from sqlite_master where name='immutable_candidate'"
        ).fetchone()[0]
        db.execute("drop trigger immutable_candidate")
        for table, col, key, tail in [
            ("assets", "pdf_path", "document_id", ""),
            ("candidates", "archive_path", "result_sha256", "result.zip"),
        ]:
            for path, expected in db.execute(
                f"select {col},{key} from {table}"
            ).fetchall():
                new = Path(convert(path))
                check(new.is_relative_to(wb) and sha(new / tail) == expected, new)
                db.execute(
                    f"update {table} set {col}=? where {col}=?", (str(new), path)
                )
        db.execute(sql)
    builds = wb / "storage/ontology/builds.sqlite"
    with closing(sqlite3.connect(builds.as_uri() + "?mode=rw", uri=True)) as db, db:
        for key, body in db.execute("select id,snapshot from builds").fetchall():
            data = json.loads(body)
            updated = convert(data)
            if data != updated:
                db.execute(
                    "update builds set snapshot=? where id=?",
                    (json.dumps(updated, ensure_ascii=False), key),
                )
    for p in (wb / "trials").glob("*/m1.json"):
        atomic(p, encode(convert(json.loads(p.read_bytes()))))


if __name__ == "__main__":
    main(sys.argv[1])
