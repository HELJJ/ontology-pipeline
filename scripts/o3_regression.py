"""Read the prior diagnostic only after discovery. Never feed it into generation."""

import argparse
import hashlib
import json
from pathlib import Path

from src.ontology.o3 import guard_batch, require

PRIOR = "ed91967a519e1cb54e162f2dae73d1672eccbbc572a78039d14c3873ce071e7f"


def compare(before, now):
    require(hashlib.sha256(before).hexdigest() == PRIOR, "unexpected prior snapshot")
    old = json.loads(before)
    require(
        now["dataset"] == "diagnostic_only"
        and now["status"] == "blocked"
        and not now["formal_attempted"],
        "not an isolated diagnostic",
    )
    guard_batch([old["current_candidates"], now["current_candidates"]])

    def key(q):
        ev = q["evidence"]
        return (
            ev["document_sha256"],
            ev["result_sha256"],
            ev["unit_id"],
            *ev.get("origin_span", ev["span"]),
        )

    remaining = {key(q): q for q in now["current_candidates"]}
    require(
        len(remaining) == len(now["current_candidates"]), "ambiguous source identity"
    )
    changes = []
    for i, prior in enumerate(old["current_candidates"], 1):
        q = remaining.pop(key(prior), None)
        require(q is not None, f"unaccounted prior candidate {i}")
        a, b = prior["evidence"], q["evidence"]
        require(
            a["unit_id"] == b["unit_id"] and a["origin_span"] == b["origin_span"],
            "origin drift",
        )
        changes.append(
            {
                "ordinal": i,
                "before": prior,
                "after": q,
                "disposition": q["status"],
                "changed": [
                    k
                    for k in (
                        "question",
                        "question_type",
                        "expected_answer",
                        "status",
                        "evidence",
                    )
                    if prior.get(k) != q.get(k)
                ],
                "gaps": q.get("gaps", []),
            }
        )
    require(len(changes) == 259, "incomplete prior snapshot")
    remapped = {c["before"]["candidate_id"]: c["after"] for c in changes}
    fresh = list(now["current_gaps"])
    gaps = []
    for i, g in enumerate(old["current_gaps"], 1):
        after = remapped.get(g.get("candidate_id"))
        found = next(
            (
                p
                for p in fresh
                if p["unit_id"] == g["unit_id"]
                and p["reason"] == g["reason"]
                and p.get("candidate_id") == (after["candidate_id"] if after else None)
            ),
            None,
        )
        if found:
            fresh.remove(found)
        gaps.append(
            {
                "ordinal": i,
                "before": g,
                "after": found,
                "disposition": "still_blocked" if found else "requires_recheck",
                "current_references": after["evidence"]["references"] if after else [],
            }
        )
    require(len(gaps) == 42, "incomplete prior gap ledger")
    return {
        "prior_sha256": PRIOR,
        "changes": changes,
        "prior_gaps": gaps,
        "additional_gaps": fresh,
        "additional": list(remaining.values()),
        "discovery_gaps": now["current_gaps"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("prior", "current", "output"):
        parser.add_argument(arg, type=Path)
    a = parser.parse_args()
    guard_batch([str(x) for x in vars(a).values()])
    require(
        all(
            x.resolve().parent == Path.cwd() and not x.is_symlink()
            for x in vars(a).values()
        )
        and not Path.cwd().stat().st_mode & 0o077,
        "private local diagnostic files required",
    )
    report = compare(a.prior.read_bytes(), json.loads(a.current.read_bytes()))
    with a.output.open("x", encoding="utf8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(
        len(report["changes"]),
        "accounted for,",
        len(report["additional"]),
        "additional",
    )


if __name__ == "__main__":
    main()
