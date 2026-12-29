"""Import explicitly reviewed items from a pinned human decision file."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from src.ontology.o1_lite import read, write
from src.ontology.o2 import review_digest, time
from src.ontology.o2_seeds import PARTS
from src.ontology.o3 import digest, guard_batch, require
from src.ontology.o3_lite import identity, immutable


def record(folder, decisions, pin, out):
    for path in (
        folder / "review.json",
        folder / "registry.json",
        folder / "minimum.json",
        decisions,
    ):
        immutable(path)
    registry = read(folder / "registry.json")
    book = read(folder / "review.json")
    minimum = read(folder / "minimum.json")
    decision = read(decisions)
    require(
        sha256(decisions.read_bytes()).hexdigest() == pin
        and read(decisions) == decision,
        "decision pin mismatch",
    )
    guard_batch([book, minimum, decision])
    require(
        decision["snapshot_id"] == book["snapshot_id"]
        and decision["minimum_digest"] == digest(minimum)
        and decision["registry_digest"] == digest(registry)
        and decision["items"].keys() == minimum.keys(),
        "stale review sheet",
    )
    count = 0
    for key, item in decision["items"].items():
        if item["status"] == "pending":
            continue
        require(
            item["status"] in ("approved", "rejected", "ambiguous")
            and item["reviewer"].strip()
            and time(item["at"]) <= datetime.now(timezone.utc),
            "missing reviewer or invalid time",
        )
        entry = minimum[key]
        part = entry["part"]
        require(part in PARTS, "unknown review part")
        (row,) = [r for r in book[part] if identity(r) == key]
        require(row == entry["item"] and row["status"] == "pending", "stale item")
        row["status"] = item["status"]
        row["review"] = {
            "at": item["at"],
            "reviewer": item["reviewer"],
            "decision_sha256": pin,
        }
        row["review"]["digest"] = review_digest(book["snapshot_id"], row)
        count += 1
    require(count, "no human decisions")
    if any(
        r["status"] == "approved"
        for p in ("unit_rules", "value_normalization")
        for r in book[p]
    ):
        book["rules_version"] += 1
    out.mkdir(mode=0o700)
    write(out / "registry.json", registry)
    write(out / "review.json", book)
    return count


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("folder", "decisions", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--decision-digest", required=True)
    a = p.parse_args()
    print(record(a.folder, a.decisions, a.decision_digest, a.out))
