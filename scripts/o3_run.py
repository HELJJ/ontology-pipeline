"""Isolated pilot or registered O3 draft. Missing credentials select cache-only replay."""

import argparse
import json
import os
import re
import sys
from hashlib import sha256
from pathlib import Path

from src.ontology.o3 import canonical, digest, require
from src.ontology.o3_lite import approval, immutable
from src.ontology.o3_model import PIN, REG, Model, inputs
from src.ontology.o3_pipeline import run
from src.ontology.o3_verify import physical


def registration(path, pin, c, units):
    require(
        path and pin,
        "missing independently pinned O1 publication and O2 draft registration",
    )
    target = {
        "snapshot_id": PIN,
        "registry_digest": REG,
        "candidate_id": c["candidate_id"],
        "o2_digest": digest(c),
        "documents": sorted({r["document_sha256"] for r in units.values()}),
        "purpose": "o3-draft",
        "dataset": "modeling",
        "o1_status": "published",
        "o2_status": "frozen",
        "group_status": "draft",
        "external_provider": "DeepSeek",
    }
    record = approval(path, pin, target, c["cutoff"])
    version = record["config_set_version"]
    require(
        re.fullmatch(r"[a-zA-Z0-9][\w.-]{0,90}", version), "invalid candidate version"
    )
    return version


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--private", type=Path, required=True)
    p.add_argument("--registration", type=Path)
    p.add_argument("--pin")
    p.add_argument("--reserve", type=Path)
    p.add_argument("--reserve-pin")
    p.add_argument("--isolated", action="store_true")
    p.add_argument("--all", action="store_true")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    c, u = inputs(a.input, a.all)
    version = None if a.isolated else registration(a.registration, a.pin, c, u)
    name = version or "isolated"
    out = a.output / name
    private = a.private / name
    require(not out.exists() and not private.exists(), "immutable output exists")
    for root in (a.output, a.private):
        require(root.resolve() == root.absolute(), "unsafe output path")
        root.mkdir(mode=0o700, exist_ok=True)
    require(
        a.output != a.private
        and a.output not in a.private.parents
        and a.private not in a.output.parents,
        "overlapping paths",
    )
    held = []
    if a.reserve or a.reserve_pin:
        require(a.reserve and a.reserve_pin, "reserve pin required")
        immutable(a.reserve)
        raw = a.reserve.read_bytes()
        require(sha256(raw).hexdigest() == a.reserve_pin, "wrong reserve")
        held = list(map(json.loads, raw.splitlines()))
        require(
            all(
                q["split"] == "blind_test"
                and q["provenance"]["document"] not in c["sources"]
                for q in held
            ),
            "reserve source overlap",
        )
    media = physical(u)
    key = sys.stdin.read().strip() if a.live else ""
    require(not a.live or key, "missing credential")
    model = Model(a.cache, key, c, u)
    print(canonical(run(model, c, u, media, version, out, private, held)))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, RuntimeError) as e:
        print(
            "O3 blocked",
            type(e).__name__,
            str(e)[:120] if type(e) is ValueError else "",
            file=sys.stderr,
        )
        sys.exit(2)
