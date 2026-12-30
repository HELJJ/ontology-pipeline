"""Warm only the failed pilot contexts. No approval, draft or publish writes."""

import argparse
import os
import sys
from pathlib import Path

from src.ontology.o3 import canonical, require
from src.ontology.o3_model import Model, inputs
from src.ontology.o3_repair import APPROVAL, repair
from src.ontology.o3_verify import locate, physical


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("cache", type=Path)
    p.add_argument("--authorize")
    a = p.parse_args()
    require(
        a.cache.resolve() != (a.history / "cache").resolve(), "new namespace required"
    )
    if a.authorize:
        require(
            a.authorize == APPROVAL
            and a.cache.resolve() == Path("/root/o3-fix-81aa/cache-v21")
            and a.history.resolve() == Path("/root/o3-codex-69f4"),
            "repair authorization required",
        )
    c, u = inputs(a.input, True)
    physical(u)
    m = Model(a.cache, sys.stdin.read().strip() if a.authorize else "", c, u)
    proposals, failures = repair(m, u, c, a.history)
    for uid, _, q in proposals[m.prior_count :]:
        text = u[uid]["source_text"]
        for quote in q.quotes:
            try:
                span = locate(text, quote)
            except ValueError:
                continue
            if span is None:
                m.request({"text": text, "error": quote}, True)
    print(
        canonical(
            {"proposals": len(proposals), "failed": len(failures), "calls": m.calls}
        )
    )


if __name__ == "__main__":
    main()
