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


def managed(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='o1_managed'"
    ).fetchone():
        return ()
    return tuple(
        r[0] for r in db.execute("SELECT source FROM o1_managed ORDER BY rowid")
    )


def registration_paths(base):
    return tuple(d / "managed" for d in paths(base))


def registrations(base, *, mirror=False):
    dirs = registration_paths(base)
    if not any(d.exists() or d.is_symlink() for d in dirs):
        return ()
    if mirror:
        dirs = (dirs[1], dirs[1], dirs[2])
    entries = []
    prev = digest(encode([]))
    for n, (a, b, c) in enumerate(zip(*map(_names, dirs), strict=True), 1):
        frame = _file(a)
        source = json.loads(frame)
        check(
            isinstance(source, str)
            and re.fullmatch("[a-f0-9]{64}", source)
            and source not in entries
            and frame == _file(b) == encode(source),
            "O1 registration conflict",
        )
        prev = digest(encode([prev, source]))
        check(
            _file(c) == encode([n, source, prev]), "O1 registration high water mismatch"
        )
        entries.append(source)
    return tuple(entries)


def enroll(db, prior, base=DATA):
    current = managed(db)
    check(
        registrations(base) == prior == current[:-1]
        and len(current) == len(prior) + 1
        and rows(db) == read_log(base)
        and all(r[0] in prior for r in rows(db)),
        "O1 registration prefix",
    )
    prev = digest(encode([]))
    for source in current:
        check(re.fullmatch("[a-f0-9]{64}", source), "O1 registration source")
        prev = digest(encode([prev, source]))
    for folder in paths(base):
        check(folder.resolve() == folder, "O1 redirected journal")
        folder.mkdir(parents=True, exist_ok=True)
    for i, d in enumerate(registration_paths(base)):
        check(d.resolve() == d, "O1 redirected registration")
        _create(
            d / f"{len(current):020}.json",
            encode(current[-1] if i < 2 else [len(current), current[-1], prev]),
        )
    verify(db, base)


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
    entries = sorted(
        p
        for p in folder.iterdir()
        if not (
            folder.name != "managed"
            and p.name == "managed"
            and p.is_dir()
            and not p.is_symlink()
        )
    )
    check(
        all(p.name == f"{i:020}.json" for i, p in enumerate(entries, 1)),
        "O1 journal gap",
    )
    return entries


def read_log(base, *, mirror=False):
    dirs = paths(base)
    if not any(d.exists() for d in dirs):
        return ()
    if mirror:
        dirs = (dirs[1], dirs[1], dirs[2])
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
    enrolled = registrations(base)
    check(
        managed(db) == enrolled and all(r[0] in enrolled for r in rows(db)),
        "O1 registration rollback or missing source",
    )
    check(rows(db) == read_log(base), "O1 rollback or unjournaled decision")


def _create(p, b):
    check(not p.exists() and not p.is_symlink(), "O1 immutable path")
    atomic(p, b)
    check(_file(p) == b, "O1 journal write")


def preserve(db, prior, base=DATA):
    records = rows(db)
    enrolled = registrations(base)
    check(
        managed(db) == enrolled and all(r[0] in enrolled for r in records),
        "O1 unregistered event",
    )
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
        verified = registrations(base, mirror=True)
        records = read_log(base, mirror=True)
        check(
            all(r[0] in verified for r in records)
            and managed(db) == verified[: len(managed(db))]
            and rows(db) == records[: len(rows(db))],
            "O1 conflicting restore prefix",
        )
        for dirs in (registration_paths(base), paths(base)):
            if not any(d.exists() for d in dirs):
                continue
            log, backup, marks = dirs
            copies, checkpoints = _names(backup), _names(marks)
            check(len(copies) == len(checkpoints), "O1 backup incomplete")
            check(log.resolve() == log, "O1 redirected log")
            for p in copies:
                if not (log / p.name).exists():
                    _create(log / p.name, _file(p))
    enrolled = registrations(base)
    existing = managed(db)
    check(
        existing == enrolled or (explicit and existing == enrolled[: len(existing)]),
        "O1 registration rollback",
    )
    archive = read_log(base)
    check(all(r[0] in enrolled for r in archive), "O1 missing source")
    current = rows(db)
    if current == archive and existing == enrolled:
        verify(db, base)
        return
    check(
        explicit and archive[: len(current)] == current,
        "O1 rollback requires audited restore",
    )
    from src.ontology.o1 import install

    install(db)
    db.executemany(
        "INSERT INTO o1_managed VALUES(?)", [(s,) for s in enrolled[len(existing) :]]
    )
    db.executemany("INSERT INTO o1_events VALUES(?,?,?)", archive[len(current) :])
    verify(db, base)
