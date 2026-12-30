"""Read-only verification. Print aggregate costs without exposing source texts."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from src.ontology.o1_lite import read
from src.ontology.o3 import canonical, digest, guard_batch, require
from src.ontology.o3_pipeline import Candidate, Manifest


def verify(folder):
    m = Manifest.model_validate(read(folder / "o3_manifest.json"))
    required = {
        "cq_modeling.jsonl",
        "cq_adjudication_queue.jsonl",
        "cq_gaps.jsonl",
        "o3_coverage_audit.json",
        "failures.jsonl",
    }
    if m.state == "isolated":
        required.add("isolated_candidates.jsonl")
    require(
        set(m.files) == required
        and {p.name for p in folder.iterdir()} == required | {"o3_manifest.json"},
        "unexpected bundle",
    )
    for name, pin in m.files.items():
        path = folder / name
        require(
            path.resolve() == path.absolute()
            and path.stat().st_nlink == 1
            and not path.stat().st_mode & 0o222
            and sha256(path.read_bytes()).hexdigest() == pin,
            "changed file",
        )

    def lines(name):
        values = list(map(json.loads, (folder / name).read_bytes().splitlines()))
        guard_batch(values)
        return values

    modeling = lines("cq_modeling.jsonl")
    queue = lines("cq_adjudication_queue.jsonl")
    blocked = [e["candidate"] for e in queue if e["reason"] == "blocked"]
    failed = sum("proposal" in e for e in lines("failures.jsonl"))
    if m.state == "isolated":
        require(not modeling and m.config_set_version is None, "isolated modeling leak")
        items = lines("isolated_candidates.jsonl")
    else:
        require(
            m.config_set_version and all(not q["issues"] for q in modeling),
            "invalid modeling",
        )
        items = modeling + blocked
    require(
        len({q["cq_id"] for q in items}) == len(items) == m.generated - failed
        and sum(not q["issues"] for q in items) == m.program_passed
        and m.generated == m.blocked + m.program_passed
        and len(blocked) + failed == m.blocked,
        "accounting",
    )
    for item in items:
        q = Candidate.model_validate(item)
        require(
            q.config_set_version == m.config_set_version
            and q.split == ("isolated" if m.state == "isolated" else "modeling")
            and bool(q.issues) == (q.review_status == "blocked"),
            "wrong batch",
        )
        if q.doc_role != "standard":
            for quote in q.verbatim_quotes:
                for loc in quote.get("locations", []):
                    require("page" not in loc and "paragraph" in loc, "synthetic page")
    return {
        "generated": m.generated,
        "passed": m.program_passed,
        "blocked": m.blocked,
        "failed_batches": m.failed_batches,
        "gaps": Counter(x["hop2"]["status"] for x in lines("cq_gaps.jsonl")),
        "pairs": sum(e["reason"] == "semantic_pair" for e in queue),
        "files": m.files,
    }


def cost(events):
    unique = {}
    for e in events:
        for r in e["responses"]:
            require(unique.setdefault(r["id"], r) == r, "inconsistent response")
    usage = {
        k: sum(r[k] for r in unique.values()) for k in ("input", "cached", "output")
    }
    peak = (
        usage["cached"] * 0.30
        + (usage["input"] - usage["cached"]) * 9
        + usage["output"] * 27
    ) / 1e6
    return {
        "responses": len(unique),
        "usage": usage,
        "estimated_cny": [peak / 2, peak],
        "response_digest": digest(unique),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--also", type=Path, nargs="*", default=[])
    a = parser.parse_args()
    summary = verify(a.bundle)
    calls = read(a.bundle / "o3_coverage_audit.json")["calls"]
    events = []
    for e in calls:
        require(len(e["key"]) == 64 and e["key"].isalnum(), "invalid key")
        entry = read(a.cache / e["key"])
        require(
            entry["key"] == e["key"] and entry["checksum"] == digest(entry["value"]),
            "cache integrity",
        )
        events.append(entry["event"])
    summary["original_model_usage"] = cost(events)
    summary["replay_usage"] = cost(calls)
    if a.also:
        for path in a.also:
            obj = read(path)
            events.extend(obj if isinstance(obj, list) else obj["calls"])
        events.extend(
            read(p)["event"]
            for p in a.cache.iterdir()
            if len(p.name) == 64 and not p.suffix
        )
        summary["all_experiments"] = cost(events)
    print(canonical(summary))


if __name__ == "__main__":
    main()
