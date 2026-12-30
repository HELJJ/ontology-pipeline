"""Light snapshot draft. History always stays isolated. Cache-only replay."""

import argparse
import json
import os
import sys
from hashlib import sha256
from pathlib import Path

from src.ontology.o3 import canonical, require
from src.ontology.o3_lite import immutable
from src.ontology.o3_model import Model, inputs
from src.ontology.o3_pipeline import run
from src.ontology.o3_verify import physical


def transport(isolated, live, history):
    require(
        not (isolated and live), "isolated online forbidden; use scoped repair command"
    )
    require(not history or isolated, "history is offline only")


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--private", type=Path, required=True)
    p.add_argument("--reserve", type=Path)
    p.add_argument("--reserve-pin")
    p.add_argument("--history", type=Path)
    p.add_argument("--isolated", action="store_true")
    p.add_argument("--all", action="store_true")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    if not a.live and not a.history and os.getenv("O3_HISTORY"):
        a.history = Path(os.environ["O3_HISTORY"])
    a.isolated = a.isolated or bool(a.history)
    transport(a.isolated, a.live, a.history)
    c, u = inputs(a.input, a.all)
    version = None if a.isolated else "draft-" + c["candidate_id"]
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
    require(not a.live, "light snapshot is offline only")
    model = Model(a.cache, "", c, u)
    print(canonical(run(model, c, u, media, version, out, private, held, a.history)))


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
