"""Compare sealed v2 and v3 on the unchanged developer denominators."""

import argparse
from pathlib import Path

from stage4.answer import digest, read, save
from stage4.v2 import compare as v2
from stage4.v2.contract import require
from stage4.v3.replay import BLIND, code, extract, ref

PREVIOUS = "ad7c23b8309c2c58f823faa0c352c92fc64c59d5adcaa80ff897c0ea31d48c2c"


def verify(packet, answer):
    blocks = {b["id"]: b for b in packet["top5"]}
    for item in answer["items"]:
        if item["state"] == "supported":
            refs = item["refs"]
            require(item["quote"] in refs[0]["quote"], "claim")
            for r in refs:
                require(r == ref(blocks[r["id"]], r["quote"]), "reference")
    require(answer == extract(packet), "replay mismatch")


def adapt(a):
    return {
        "status": a["status"],
        "claims": [
            {"claim": x["quote"], "refs": x["refs"], "scope": x["scope"]}
            for x in a["items"]
            if x["state"] == "supported"
        ],
    }


def compare(base, previous, run, receipt):
    require(
        digest(base / "blind.json") == BLIND and digest(run / "sealed.json") == receipt,
        "receipt",
    )
    sealed = read(run / "sealed.json")
    require(
        sealed["blind"] == BLIND
        and sealed["code"] == code()
        and sealed["raw"] == digest(run / "raw.json"),
        "integrity",
    )
    packets = read(base / "blind.json")
    answers = read(run / "raw.json")
    for packet, answer in zip(packets, answers, strict=True):
        verify(packet, answer)
    prior = v2.compare(base, previous, PREVIOUS)
    old = read(previous / "sealed.json")["answers"]
    scores = [v2.measure(packets, [adapt(a) for a in arr]) for arr in (old, answers)]
    before, after = map(v2.counts, scores)
    require(before == prior["after"], "previous metrics")
    rows = []
    for n, (x, y, a, b, p) in enumerate(
        zip(*scores, old, answers, packets, strict=True), 1
    ):
        require(
            x["expected"] == y["expected"] and x["replay"] and y["replay"],
            "input drift",
        )
        if a == b:
            continue
        ids = [v["id"] for v in p["top5"]]
        ranks = [
            [ids.index(r["id"]) + 1 for i in z["items"] for r in i.get("refs", [])]
            for z in (a, b)
        ]
        rows.append(
            {
                "row": n,
                "expected": x["expected"],
                "status": [x["status"], y["status"]],
                "groups": [x["cited_full"], y["cited_full"]],
                "ranks": ranks,
            }
        )
    return {
        "previous": PREVIOUS,
        "receipt": receipt,
        "before": before,
        "after": after,
        "changes": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("base", "previous", "run"):
        parser.add_argument(name, type=Path)
    parser.add_argument("receipt")
    args = parser.parse_args()
    result = compare(**vars(args))
    save(args.run / "metrics.json", result)
    print(result)
