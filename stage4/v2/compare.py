"""Evaluate only after both receipts are recorded. Export counts without source text."""

import argparse
from pathlib import Path

from stage4 import review
from stage4.answer import digest, read, save
from stage4.v2.contract import (
    DEFINITION,
    TABLE_ROW,
    case_block,
    conditions,
    topics,
    verify,
)
from stage4.v2.replay import HERE, code

BLIND = "b4331a6d19b6bcbe07c8791e62d6d610231282acffe67bb34e959a87a6b99d96"
BASE = "48c70ad96a4e5a37f5552d1aaf81cf8bea0668c3c3a42f1237cdbcf421fbb6f0"


def compare(base, run, receipt):
    review.check(
        digest(base / "blind.json") == BLIND, "only frozen developer inputs allowed"
    )
    review.check(digest(run / "sealed.json") == receipt, "receipt")
    sealed = read(run / "sealed.json")
    review.check(
        sealed["blind"] == BLIND
        and sealed["raw"] == digest(run / "raw.json")
        and sealed["code"] == code(),
        "integrity",
    )
    if sealed["prompt"] is not None:
        review.check(sealed["prompt"] == digest(HERE / "prompt.txt"), "prompt")
    packets, old = review.verify(base, BASE, Path.cwd())
    new = [verify(p, a) for p, a in zip(packets, read(run / "raw.json"), strict=True)]
    review.check(new == sealed["answers"] and len(new) == 41, "sealed answers")
    adapted = [
        {
            "status": a["status"],
            "claims": [
                {"claim": x["quote"], "refs": x["refs"], "scope": x["scope"]}
                for x in a["items"]
                if x["state"] == "supported"
            ],
        }
        for a in new
    ]
    before, after = [measure(packets, arr) for arr in (old, adapted)]
    changes = []
    for n, (x, y) in enumerate(zip(before, after, strict=True), 1):
        review.check(
            x["expected"] == y["expected"] and x["replay"] and y["replay"], "drift"
        )
        changes.append(
            {
                "row": n,
                "expected": x["expected"],
                "before": x["status"],
                "after": y["status"],
                "groups_before": x["cited_full"],
                "groups_after": y["cited_full"],
            }
        )
    return {
        "baseline": BASE,
        "receipt": receipt,
        "model": sealed["model"],
        "before": counts(before),
        "after": counts(after),
        "rows": changes,
    }


def measure(packets, answers):
    result = list(review.dev(Path.cwd(), packets, answers))
    for p, a, r in zip(packets, answers, result, strict=True):
        blocks = {b["id"]: b for b in p["top5"]}
        q = p["question"]
        definition = DEFINITION.search(q)
        parallel = topics(q)
        claims = a["claims"]
        r["definition"] = bool(definition)
        r["definition_context"] = bool(
            definition
            and any(
                definition[1] in c["claim"]
                and "\n" in c["claim"]
                and "。" in c["claim"]
                for c in claims
            )
        )
        r["parallel"] = bool(parallel)
        r["parallel_claims"] = bool(parallel and len(claims) >= len(parallel))
        r["conditions"] = bool(conditions(q))
        r["conditions_present"] = bool(
            conditions(q)
            and claims
            and all(all(t in c["claim"] for t in conditions(q)) for c in claims)
        )
        r["case"] = False
        r["table"] = False
        r["header_and_row"] = False
        r["ref_count"] = sum(len(c["refs"]) for c in claims)
        for c in claims:
            ref = c["refs"][0]
            b = blocks[ref["id"]]
            r["case"] |= case_block(b)
            rows = TABLE_ROW.findall(b["text"])
            if rows and "<td" in c["claim"]:
                r["table"] = True
                r["header_and_row"] |= any(
                    rows[0] in v["quote"] and v["id"] == ref["id"] for v in c["refs"]
                ) and any(row in ref["quote"] for row in rows[1:])
        r["case_limited"] = r["case"] and all(c.get("scope") == "case" for c in claims)
    return result


def counts(rows):
    yes = [r for r in rows if r["expected"] == "answer"]
    no = [r for r in rows if r["expected"] != "answer"]
    return {
        "answerable": len(yes),
        "insufficient": len(no),
        "false_refusal": sum(r["status"] in ("clarify", "missing") for r in yes),
        "answerable_partial": sum(r["status"] == "partial" for r in yes),
        "answerable_full_status": sum(r["status"] == "answer" for r in yes),
        "leak": sum(r["status"] in ("answer", "partial") for r in no),
        "right_abstention_type": sum(r["status"] == r["expected"] for r in no),
        "answerable_cited_groups": sum(r["cited_full"] for r in yes),
        "answerable_full_status_and_groups": sum(
            r["cited_full"] and r["status"] == "answer" for r in yes
        ),
        "answerable_literal_match": sum(r["literal_match"] for r in yes),
        **{
            k: sum(r[k] for r in rows)
            for k in (
                "definition",
                "definition_context",
                "parallel",
                "parallel_claims",
                "conditions",
                "conditions_present",
                "case",
                "case_limited",
                "table",
                "header_and_row",
                "ref_count",
            )
        },
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("base", type=Path)
    cli.add_argument("run", type=Path)
    cli.add_argument("receipt")
    args = cli.parse_args()
    result = compare(**vars(args))
    print(result["before"], result["after"], sep="\n")
    save(args.run / "metrics.json", result)
