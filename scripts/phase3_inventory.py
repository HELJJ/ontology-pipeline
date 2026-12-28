"""Read-only workbench and original-file high water marks. No API or model calls."""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def measure(ledger):
    result = {}
    with closing(
        sqlite3.connect(ledger.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("pragma query_only=on")
        db.execute("begin")
        for table in (
            "assets",
            "candidates",
            "active_results",
            "activations",
            "heads",
            "events",
            "batches",
            "batch_items",
            "jobs",
            "parse_tasks",
            "attempts",
            "preparations",
        ):
            h = hashlib.sha256()
            count = 0
            for row in db.execute(f"select * from {table} order by rowid"):

                def canonical(value):
                    if isinstance(value, bytes):
                        return {"blob": hashlib.sha256(value).hexdigest()}
                    return value

                payload = [canonical(v) for v in row]
                if table in ("assets", "candidates"):
                    # Derive the path column from schema, never include host paths.
                    name = "pdf_path" if table == "assets" else "archive_path"
                    col = next(
                        r[0]
                        for r in db.execute(f"pragma table_info({table})")
                        if r[1] == name
                    )
                    p = Path(row[col])
                    if table == "candidates":
                        p = p / "result.zip"
                    expected = row[0] if table == "assets" else row[1]
                    if sha(p) != expected:
                        raise ValueError(f"file drift {expected}")
                    payload[col] = expected
                h.update(
                    (
                        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                        + "\n"
                    ).encode()
                )
                count += 1
            result[table] = [count, h.hexdigest()]
        result["seq"] = db.execute("select max(seq) from events").fetchone()[0]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--originals", type=Path)
    parser.add_argument("--store", type=Path)
    args = parser.parse_args()
    ledger = measure(args.ledger)
    print(json.dumps(ledger, sort_keys=True))
    if args.compare:
        peer = measure(args.compare)
        different = [k for k, v in ledger.items() if peer.get(k) != v]
        if different:
            raise ValueError(("ledger delta", different))
        print("ledger match")
    if args.originals:
        if (
            not args.store
            or not (args.store / "docs").is_dir()
            or not args.originals.is_dir()
        ):
            parser.error("supply both the original directory and a populated store")
        expected = set()
        for p in (args.store / "docs").glob("*/original/*"):
            if p.is_file() and p.suffix.lower() in {".pdf", ".docx"}:
                if sha(p) != p.stem:
                    raise ValueError("store drift")
                expected.add(p.stem)
        if not expected:
            raise ValueError("empty store")
        counts = Counter()
        real = {}
        for p in sorted(args.originals.iterdir()):
            if p.is_file() and p.suffix.lower() in {".pdf", ".docx"}:
                if p.name.startswith("~$"):
                    counts["office_temp"] += 1
                    continue
                counts[p.suffix.lower()] += 1
                real[sha(p)] = p.suffix.lower()
        print(
            json.dumps(
                {
                    "files": counts,
                    "unique": len(real),
                    "stored": len(expected),
                    "additional": {s: real[s] for s in sorted(real.keys() - expected)},
                    "missing": sorted(expected - real.keys()),
                }
            )
        )
        if not expected.issubset(real):
            raise ValueError("missing originals")


if __name__ == "__main__":
    main()
