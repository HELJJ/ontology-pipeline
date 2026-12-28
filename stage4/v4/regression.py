"""Structural differences only. No key, review records or semantic grading."""

import argparse
from pathlib import Path

from stage4.answer import digest, read, save
from stage4.v2.contract import require
from stage4.v4 import replay

V3 = "e11cb566fc421cf5c5b2bbdaa3d5c8ed4a6a070fde63c055e4e93564883a59de"


def load_run(path, receipt, impl):
    seal = path / "sealed.json"
    require(digest(seal) == receipt, "receipt")
    metadata = read(seal)
    raw = path / "raw.json"
    require(
        metadata["blind"] == replay.prior.BLIND
        and metadata["code"] == impl.code()
        and metadata["raw"] == digest(raw),
        "integrity",
    )
    return read(raw)


def inspect(packet, answer):
    blocks = packet["top5"]
    ids = [b["id"] for b in blocks]
    ranks = []
    for item in answer["items"]:
        if item["state"] != "supported":
            continue
        require(item["quote"] in item["refs"][0]["quote"], "excerpt")
        for r in item["refs"]:
            rank = ids.index(r["id"])
            require(r == replay.prior.ref(blocks[rank], r["quote"]), "location")
            ranks.append(rank + 1)
    return ranks


def diff(blind, previous, run, receipt):
    require(digest(blind) == replay.prior.BLIND, "frozen input")
    packets = read(blind)
    before = load_run(previous, V3, replay.prior)
    after = load_run(run, receipt, replay)
    changes = []
    identical = []
    references = [0, 0]
    for i, (p, a, b) in enumerate(zip(packets, before, after, strict=True), 1):
        require(replay.extract(p) == b, "non-reproducible row")
        ranks = [inspect(p, x) for x in (a, b)]
        for j, ids in enumerate(ranks):
            references[j] += len(ids)
        if a == b:
            identical.append(i)
        else:
            changes.append(
                {"row": i, "states": [a["status"], b["status"]], "ranks": ranks}
            )
    return {
        "v3": V3,
        "v4": receipt,
        "references": references,
        "changed": changes,
        "unchanged": identical,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("blind", "previous", "run"):
        parser.add_argument(name, type=Path)
    parser.add_argument("receipt")
    args = parser.parse_args()
    result = diff(**vars(args))
    save(args.run / "diff.json", result)
    print(result)
