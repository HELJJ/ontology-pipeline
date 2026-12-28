"""Offline O4 pilot. Use --v4 to check the bundled records against a read-only run."""

import argparse
from pathlib import Path

from scripts import o3_samod_5cq as o3
from scripts.o3_trial import ROOT, key, read, require, save
from src.samod import build, validate

OUT = ROOT / "samod_5cq"
LOCK = {
    112: "cq-9ca41c51bd5a258b",
    111: "cq-65e09a25df01ed95",
    45: "cq-14a8fbe88f2942d9",
    101: "cq-e5c74a8fd695bdcc",
    57: "cq-3def0de2167ae3d2",
}
TABLES = ("all", "cq_registry", "expected_answers", "two_hop_traces")
PIN = "b0a98baec129cbceb92733bdc1e546c58cd048e21fcd4e8c416309c4b8d2c461"


def select(v4):
    records = {cq: {} for cq in LOCK.values()}
    for name in TABLES:
        for row in o3.review.lines(v4 / f"{name}.jsonl"):
            if row.get("cq_id") in records:
                item = records[row["cq_id"]]
                require(name not in item, "duplicate " + name)
                item[name] = row
    return list(records.values())


def verify(records):
    require(key(records) == PIN, "O3 input drift")
    answers = {}
    for spec, record in zip(o3.SELECTION, records, strict=True):
        row, reg, ans, trace = (record[t] for t in TABLES)
        n = spec["n"]
        ev = ans["evidence"]
        require(
            reg["eval_partition"] == "dev_check"
            and reg["source_grade_ceiling"] == "core"
            and row["verdict"] == ans["verdict"] == "usable"
            and row["n"] == ans["n"] == n
            and row["cq_id"]
            == LOCK[n]
            == reg["cq_id"]
            == trace["cq_id"]
            == ans["cq_id"]
            and row["trace_id"] == reg["two_hop_trace_id"] == trace["trace_id"]
            and reg["evidence_ids"] == [ev["id"]]
            and ev["id"] in trace["full_scan_ids"]
            and row["question"] == reg["question"] == ans["question"]
            and all(
                row[k] == ans[k]
                for k in ("quote_answer", "display_answer", "source_span", "quote_span")
            )
            and o3.verify_one(spec, row, ans, reg, ans, trace)["all_checks_passed"],
            f"O3 mismatch {n}",
        )
        answers[n] = ans
    return answers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v4", type=Path)
    parser.add_argument(
        "--check", action="store_true", help="verify existing artifacts without writing"
    )
    args = parser.parse_args()
    records = o3.review.lines(OUT / "sources.jsonl")
    if args.v4:
        require(select(args.v4) == records, "v4 differs from bundled five")
    answers = verify(records)
    model = (
        {"ontology": read(OUT / "model.jsonld"), "queries": read(OUT / "queries.json")}
        if args.check
        else build(answers)
    )
    results = validate(model, answers)
    if args.check:
        require(read(OUT / "results.json") == results, "stale results")
    else:
        save(OUT / "model.jsonld", model["ontology"])
        save(OUT / "queries.json", model["queries"])
        save(OUT / "results.json", results)
    for r in results:
        print(r["cq_id"], r["answer"], r["source_span"])


if __name__ == "__main__":
    main()
