"""Offline O1/O2 pilot. Every output path must be new."""

import argparse
from pathlib import Path

from src.ontology.o1_lite import export, load, read, write
from src.ontology.o2 import diff, freeze
from src.ontology.o2_seeds import KINDS, feedback, seed
from src.ontology.o3 import canonical, digest, require


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, paths in {
        "snapshot": "root out",
        "seed": "snapshot out",
        "freeze": "snapshot review out",
        "feedback": "snapshot review out",
        "diff": "before after out",
    }.items():
        p = sub.add_parser(name)
        for k in paths.split():
            p.add_argument(k, type=Path)
        if name in {"freeze", "feedback"}:
            p.add_argument("--registry-digest", required=True)
        if name == "freeze":
            p.add_argument("--cutoff", required=True)
            p.add_argument("--previous", type=Path)
        if name == "feedback":
            p.add_argument("--unit", required=True)
            p.add_argument("--kind", choices=KINDS, required=True)
            p.add_argument("--quote", required=True)
            p.add_argument("--parent")
    args = parser.parse_args()
    if args.command == "snapshot":
        return export(args.root, args.out)
    if args.command == "diff":
        changes = diff(read(args.before), read(args.after))
        write(args.out, changes)
        return len(changes)
    data = load(args.snapshot)
    if args.command == "seed":
        return seed(data, args.out)
    book = read(args.review / "review.json")
    registry = read(args.review / "registry.json")
    require(digest(registry) == args.registry_digest, "untrusted registration")
    if args.command == "feedback":
        eid = feedback(
            data, book, registry, args.unit, args.kind, args.quote, args.parent
        )
        args.out.mkdir(mode=0o700)
        write(args.out / "registry.json", registry)
        write(args.out / "review.json", book)
        return {"elem_id": eid, "registry_digest": digest(registry)}
    candidate, warnings = freeze(
        data,
        book,
        registry,
        args.cutoff,
        previous=read(args.previous) if args.previous else None,
    )
    args.out.mkdir(mode=0o700)
    write(args.out / "candidate.json", candidate)
    write(args.out / "pending.jsonl", warnings, lines=True)
    return {
        "candidate_id": candidate["candidate_id"],
        "approved": {k: len(v) for k, v in candidate["approved"].items()},
        "pending": len(warnings),
    }


if __name__ == "__main__":
    print(canonical(main()))
