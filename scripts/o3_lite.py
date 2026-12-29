"""Offline first build. Check, register a reviewed candidate, then lock reviewed drafts."""

import argparse
import sys
from pathlib import Path

from src.ontology.o1_lite import read, write
from src.ontology.o3 import canonical, digest, guard_batch, require
from src.ontology.o3_lite import evidence, immutable, lock, preflight, replay, start


def run(a):
    def inputs():
        data, units = evidence(a.snapshot, a.snapshot_id)
        candidate = replay(data, a.review, a.candidate, a.registry_digest)
        plans = []
        if a.plans:
            immutable(a.plans)
            plans = read(a.plans)
        return data, units, candidate, plans

    data, units, candidate, plans = inputs()
    report = preflight(data, units, candidate, plans)
    issues = list(report["issues"])
    if not a.registration or not a.registration_digest:
        issues.append("independent_human_registration_required")
    result = {
        "checked": len(units),
        "target": report["target"],
        "issues": issues,
        "missing": report["missing"],
    }
    if issues:
        write(a.out, result)
        return result, 2
    draft = start(data, units, candidate, plans, a.registration, a.registration_digest)
    require(inputs() == (data, units, candidate, plans), "input changed during O3")
    if a.command == "lock":
        immutable(a.draft)
        require(digest(read(a.draft)) == digest(draft), "draft drift")
        immutable(a.o4)
        o4 = read(a.o4)
        config, bundle = lock(
            draft, units, candidate, a.decision, a.decision_digest, o4
        )
        guard_batch([config, bundle])
        require(
            inputs() == (data, units, candidate, plans), "input changed during lock"
        )
        a.out.mkdir(mode=0o700)
        write(a.out / "o3.json", config)
        write(a.out / "o4.json", o4)
        write(a.out / "bundle.json", bundle)
        return {"config_digest": digest(config), "cqs": len(bundle["cqs"])}, 0
    write(a.out, draft)
    return {
        "draft_digest": digest(draft),
        "proposals": len(draft["proposals"]),
        "discovery": len(draft["discovery"]),
    }, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("start", "lock"):
        p = sub.add_parser(cmd)
        for path in ("snapshot", "review", "candidate", "out"):
            p.add_argument(path, type=Path)
        p.add_argument("--plans", type=Path)
        p.add_argument("--snapshot-id", required=True)
        p.add_argument("--registry-digest", required=True)
        p.add_argument("--registration", type=Path)
        p.add_argument("--registration-digest")
        if cmd == "lock":
            p.add_argument("--draft", required=True, type=Path)
            p.add_argument("--decision", required=True, type=Path)
            p.add_argument("--o4", required=True, type=Path)
            p.add_argument("--decision-digest", required=True)
    try:
        result, code = run(parser.parse_args())
    except (OSError, KeyError, ValueError, TypeError, IndexError) as err:
        print(f"blocked: {err}", file=sys.stderr)
        return 2
    print(canonical(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
