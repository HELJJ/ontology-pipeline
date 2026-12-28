import csv
import hashlib
import json
import os
import tempfile
from pathlib import Path

from filelock import FileLock

DATA = Path(
    os.getenv("ONTOLOGY_DATA_ROOT", "/code/ontology-pipeline/p2-b/ontology-data")
).parent
if (
    not DATA.is_absolute()
    or not (
        (DATA.parent == Path("/code/ontology-pipeline") and DATA.name.startswith("p2-"))
        or (
            os.getenv("WB_PHASE3_ROOT") == str(DATA)
            and DATA.name.startswith("workbench-")
            and DATA.is_dir()
        )
    )
    or DATA.resolve() != DATA
    or os.getenv("ONTOLOGY_DATA_ROOT", str(DATA / "ontology-data"))
    != str(DATA / "ontology-data")
):
    raise ValueError(
        "expected an explicitly bound workbench root or isolated p2 mirror"
    )
ROOT = DATA / "ontology-data"
LEGACY = DATA.parent / "data/legacy"
BACKUP = DATA / "backups/storage-phase01"
LOCK = FileLock(str(DATA / ".storage-phase01.lock"))


def check(ok, *msg):
    if not ok:
        raise ValueError(msg)


def digest(b):
    return hashlib.sha256(b).hexdigest()


def sha(p):
    return digest(p.read_bytes())


def read(p):
    return json.loads(p.read_bytes())


def rows(p):
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def lines(p):
    return [json.loads(b) for b in p.read_bytes().splitlines()]


def encode(x):
    return (
        json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode()


def jsonl(xs):
    return b"".join(map(encode, xs))


def atomic(p, b):
    p.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=p.parent, delete=False) as f:
        f.write(b)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, p)
    if os.name == "posix":
        fd = os.open(p.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def put(p, b):
    if p.exists():
        check(
            not p.is_symlink() and p.stat().st_nlink == 1 and p.read_bytes() == b,
            "immutable mismatch",
            p,
        )
    else:
        atomic(p, b)


def inventory(base):
    return {
        p.relative_to(base).as_posix(): sha(p)
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }


def guard():
    for p in (DATA, ROOT, BACKUP, LEGACY):
        check(p.resolve() == p, p)
    for b in (ROOT, BACKUP):
        if b.exists():
            for p in b.rglob("*"):
                check(not p.is_symlink() and (p.is_dir() or p.stat().st_nlink == 1), p)
