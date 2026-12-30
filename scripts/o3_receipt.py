"""Read-only verification. Print aggregate costs without exposing source texts."""

import argparse
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

from src.ontology.o1_lite import read
from src.ontology.o3 import canonical, digest, guard_batch, require
from src.ontology.o3_pipeline import Candidate, Manifest, segregate
from src.ontology.o3_repair import HISTORY, check_repair_cache


def verify(folder, private=None):
    # Collapse .. lexically; a symlink anywhere in the supplied path is still forbidden.
    normalized = Path(os.path.abspath(folder))
    require(folder.resolve() == normalized, "unsafe bundle path")
    folder = normalized
    manifest = folder / "o3_manifest.json"
    require(
        manifest.resolve() == manifest
        and manifest.stat().st_nlink == 1
        and not manifest.stat().st_mode & 0o222,
        "unsafe manifest",
    )
    m = Manifest.model_validate(read(folder / "o3_manifest.json"))
    required = {
        "cq_modeling.jsonl",
        "cq_adjudication_queue.jsonl",
        "cq_gaps.jsonl",
        "o3_coverage_audit.json",
        "failures.jsonl",
        "cq_rejected.jsonl",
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
    blocked = []
    for e in queue:
        if "candidate" in e:
            require(
                e["reason"] in ("blocked", "fuzzy_needs_review")
                and e["candidate"]["review_status"] == e["reason"],
                "wrong queue",
            )
            blocked.append(e["candidate"])
    rejected = lines("cq_rejected.jsonl")
    require(
        all(q["review_status"] == "rejected_hallucination" for q in rejected),
        "invalid permanent rejection",
    )
    blocked += rejected
    failures = lines("failures.jsonl")
    failed = sum("proposal" in e for e in failures)
    require(m.failed_batches == len(failures) - failed, "failed batch accounting")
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
    require(
        len({q["cq_id"] for q in blocked}) == len(blocked)
        and {q["cq_id"]: digest(q) for q in blocked}
        == {q["cq_id"]: digest(q) for q in items if q["issues"]},
        "queue mismatch",
    )
    require(
        bool(m.reserve_count) == (m.reserve_state == "provided"),
        "reserve state mismatch",
    )
    if m.reserve_count or private:
        require(private, "private receipt required")
        path = Path(os.path.abspath(private)) / "cq_blind_test.jsonl"
        require(
            path.resolve() == path
            and path.stat().st_nlink == 1
            and not path.stat().st_mode & 0o277
            and not path.parent.stat().st_mode & 0o277
            and folder not in path.parents,
            "unsafe reserve",
        )
        data = path.read_bytes()
        held = list(map(json.loads, data.splitlines()))
        require(
            len(held) == m.reserve_count
            and sha256(data).hexdigest() == m.reserve_sha256,
            "private receipt mismatch",
        )
        segregate(items, held)
    else:
        require(m.reserve_sha256 == sha256(b"").hexdigest(), "missing reserve")
    for item in items:
        q = Candidate.model_validate(item)
        require(
            q.config_set_version == m.config_set_version
            and q.split == ("isolated" if m.state == "isolated" else "modeling")
            and bool(q.issues) == (q.review_status != "pending_review"),
            "wrong batch",
        )
        if q.doc_role != "standard":
            for quote in q.verbatim_quotes:
                for loc in quote.get("locations", []):
                    require("page" not in loc and "paragraph" in loc, "synthetic page")
    return {
        "generated": m.generated,
        "reserve_state": m.reserve_state,
        "reserve_count": m.reserve_count,
        "rejected": len(rejected),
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
    parser.add_argument("--private", type=Path)
    parser.add_argument("--also", type=Path, nargs="*", default=[])
    a = parser.parse_args()
    summary = verify(a.bundle, a.private)
    if read(a.bundle / "o3_manifest.json")["history_sha256"] is not None:
        require(
            read(a.bundle / "o3_manifest.json")["history_sha256"] == HISTORY,
            "wrong history",
        )
        check_repair_cache(a.cache)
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
