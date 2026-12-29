"""Offline first build. Check, register a reviewed candidate, then lock reviewed drafts."""

import argparse
import sys
from pathlib import Path

from src.ontology.o1_lite import read, write
from src.ontology.o3 import canonical, digest, guard_batch, require
from src.ontology.o3_lite import evidence, immutable, lock, preflight, replay, start


def run(a):
    transcript = getattr(a, "transcript", None)
    if transcript:
        require(
            a.command == "start" and not a.registration and not a.registration_digest,
            "transcription is draft only",
        )
        immutable(transcript)
        event = read(transcript)
        pins = event["source"]["inputs"]
        receipt_path = transcript.parent / "receipt.json"
        immutable(receipt_path)
        receipt = read(receipt_path)
        require(receipt["event_digest"] == digest(event), "event digest mismatch")
        a.snapshot_id = a.snapshot_id or pins["snapshot_id"]
        a.registry_digest = a.registry_digest or pins["registry_digest"]
    require(a.snapshot_id and a.registry_digest, "missing input pins")
    if a.command == "lock":
        require(
            a.o4 and a.decision and a.decision_digest,
            "independent group decision and O4 input required",
        )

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
    if not transcript and (not a.registration or not a.registration_digest):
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
    if transcript:
        require(
            receipt["candidate_id"] == candidate["candidate_id"]
            and receipt["review_digest"] == digest(read(a.review / "review.json")),
            "receipt mismatch",
        )
    draft = start(
        data,
        units,
        candidate,
        plans,
        a.registration,
        a.registration_digest,
        transcript=event if transcript else None,
    )
    if transcript:
        require(
            event == read(transcript) and receipt == read(receipt_path),
            "changed transcript",
        )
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
    if transcript:
        from src.ontology.o2_transcript import append

        append(a.out, draft)
    else:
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
        p.add_argument("--snapshot-id")
        p.add_argument("--registry-digest")
        p.add_argument("--transcript", type=Path)
        p.add_argument("--registration", type=Path)
        p.add_argument("--registration-digest")
        if cmd == "lock":
            p.add_argument("--draft", required=True, type=Path)
            p.add_argument("--decision", type=Path)
            p.add_argument("--o4", type=Path)
            p.add_argument("--decision-digest")
    try:
        result, code = run(parser.parse_args())
    except (OSError, KeyError, ValueError, TypeError, IndexError) as err:
        print(f"blocked: {err}", file=sys.stderr)
        return 2
    print(canonical(result))
    return code


if __name__ == "__main__":
    sys.exit(main())
