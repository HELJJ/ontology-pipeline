"""Independent O1 log, mirror and high-water marks. No seed from a live DB."""

import json
import re

from .fs_utils import DATA, atomic, check, digest, encode


def paths(base):
    return (
        base / "ontology-data/operations/o1-log",
        base / "backups/o1-log",
        base.parent / ("o1-checkpoints-" + base.name),
    )


def rows(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='o1_events'"
    ).fetchone():
        return ()
    return tuple(
        map(tuple, db.execute("SELECT source,seq,event FROM o1_events ORDER BY rowid"))
    )


def _chain(records):
    prev = digest(encode([]))
    last = {}
    for i, row in enumerate(records, 1):
        s, n, raw = row
        e = json.loads(raw)
        seq, link = last.get(s, (0, None))
        check(
            re.fullmatch("[a-f0-9]{64}", s)
            and n == seq + 1 == e["seq"]
            and e["cut"]["source"] == s
            and raw == encode(e).decode()
            and e["previous"] == link,
            "O1 chain gap",
        )
        last[s] = (n, digest(raw.encode()))
        prev = digest(encode([prev, row]))
        yield {"count": i, "digest": prev, "heads": dict(last)}


def _file(p):
    check(
        p.resolve() == p and p.is_file() and p.stat().st_nlink == 1,
        "unsafe O1 journal",
        p,
    )
    return p.read_bytes()


def _names(folder):
    check(folder.resolve() == folder and folder.is_dir(), "missing O1 journal", folder)
    entries = sorted(folder.iterdir())
    check(
        all(p.name == f"{i:020}.json" for i, p in enumerate(entries, 1)),
        "O1 journal gap",
    )
    return entries


def read_log(base):
    dirs = paths(base)
    if not any(d.exists() for d in dirs):
        return ()
    log, backup, marks = map(_names, dirs)
    check(len(log) == len(backup) == len(marks), "O1 incomplete commit")
    records = []
    for p, q in zip(log, backup, strict=True):
        raw = _file(p)
        check(raw == _file(q), "O1 backup divergence")
        row = json.loads(raw)
        check(raw == encode(row), "O1 noncanonical record")
        records.append(tuple(row))
    for mark, expected in zip(marks, _chain(records), strict=True):
        check(_file(mark) == encode(expected), "O1 high water mismatch")
    return tuple(records)


def verify(db, base=DATA):
    check(rows(db) == read_log(base), "O1 rollback or unjournaled decision")


def _create(p, b):
    check(not p.exists() and not p.is_symlink(), "O1 immutable path")
    atomic(p, b)
    check(_file(p) == b, "O1 journal write")


def preserve(db, prior, base=DATA):
    records = rows(db)
    tail = records[len(prior) :]
    check(
        read_log(base) == prior
        and records[: len(prior)] == prior
        and tail
        and (
            len(tail) == 1
            or all(
                r[0] == tail[0][0] and json.loads(r[2])["action"] == "inherit"
                for r in tail
            )
        ),
        "O1 journal prefix",
    )
    marks = list(_chain(records))
    for n in range(len(prior), len(records)):
        name = f"{n + 1:020}.json"
        for folder in paths(base):
            check(folder.resolve() == folder, "O1 redirected journal")
            _create(
                folder / name,
                encode(marks[n] if folder == paths(base)[2] else records[n]),
            )
    verify(db, base)


def restore(db, base=DATA, *, explicit=False):
    """Normal startup never blesses a rolled-back DB. Maintenance only replays an exact prefix."""
    check(db.in_transaction, "O1 recovery requires transaction")
    if explicit:
        log, backup, marks = paths(base)
        checkpoints = _names(marks)
        copies = _names(backup)
        check(len(copies) == len(checkpoints), "O1 backup incomplete")
        for p, mark in zip(copies, checkpoints, strict=True):
            if not (log / p.name).exists():
                _create(log / p.name, _file(p))
    archive = read_log(base)
    current = rows(db)
    if current == archive:
        return
    check(
        explicit and archive[: len(current)] == current,
        "O1 rollback requires audited restore",
    )
    from src.ontology.o1 import install

    install(db)
    db.executemany("INSERT INTO o1_events VALUES(?,?,?)", archive[len(current) :])
    verify(db, base)
