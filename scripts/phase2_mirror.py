"""Rebase the copied Windows paths in a disposable Linux mirror."""

import sqlite3
from pathlib import Path, PureWindowsPath

from src.storage.fs_utils import DATA, atomic, check, encode, read, sha


def prepare(wb):
    def local(raw):
        parts = PureWindowsPath(raw).parts
        path = wb.joinpath(*parts[parts.index("wb-upload") + 1 :])
        check(path.resolve().is_relative_to(wb) and path.exists(), path)
        return str(path)

    for p in (wb / "trials").glob("*/m1.json"):
        d = read(p)
        for item in d["documents"]:
            for entry in item["sources"]:
                entry["path"] = local(entry["path"])
        atomic(p, encode(d))
    with sqlite3.connect(wb / "demo.sqlite") as db:
        db.execute("BEGIN IMMEDIATE")
        sql = db.execute(
            "SELECT sql FROM sqlite_master WHERE name='immutable_candidate'"
        ).fetchone()[0]
        db.execute("DROP TRIGGER immutable_candidate")
        for table, col in (("assets", "pdf_path"), ("candidates", "archive_path")):
            for rowid, path in db.execute(
                f"SELECT rowid,{col} FROM {table}"
            ).fetchall():
                db.execute(
                    f"UPDATE {table} SET {col}=? WHERE rowid=?", (local(path), rowid)
                )
        db.execute(sql)
        for key, pdf in db.execute("select document_id,pdf_path from assets"):
            check(sha(Path(pdf)) == key, key)
        check(db.execute("pragma integrity_check").fetchone() == ("ok",), "db")
    exports(wb)
    print("relocated", wb)


def exports(wb):
    root = wb / "storage/ontology"
    with sqlite3.connect(root / "builds.sqlite") as db:
        db.execute(
            "update builds set snapshot=replace(snapshot,?,?)",
            (
                "file:///C:/OntologyWorkbench/wb-upload/storage/ontology/exports/",
                (root / "exports").as_uri() + "/",
            ),
        )


if __name__ == "__main__":
    prepare(DATA / "wb")
