"""Keep every event and before-image. A waiver never grants index eligibility."""

import json
import os
import re

from .heads import replay
from .fs_utils import check, digest, jsonl, read, sha


def anchor(block_id, pages):
    i, j = map(int, re.fullmatch(r"/pages/(\d+)/blocks/(\d+)", block_id).groups())
    b = pages[i]["blocks"][j]
    text = b.get("content", "")
    check(isinstance(text, str) and len(b["bbox"]) == 4, block_id)
    return dict(
        block_id=block_id,
        physical_page=i + 1,
        bbox=b["bbox"],
        original_text_sha256=digest(text.encode()),
        original_excerpt=text[:100],
    )


def project(db, runs):
    histories = {}
    replay(db, runs)
    for raw in db["events"]:
        batch = raw["batch"]
        s, r = batch.split(":")
        meta, m = runs[s, r]
        event = json.loads(raw["event"])
        cmd = event["command"]
        act = event["action"]
        v = event["version"]
        structured = m / "raw/structured_content.json"
        bindings = []
        if act == "patch":
            pages = read(structured)["pages"]
            for e in cmd["edits"]:
                bindings.append(anchor(e["block_id"], pages))
        histories.setdefault(meta["doc_id"], []).append(
            dict(
                **raw,
                source_sha256=s,
                result_sha256=r,
                run_id=meta["run_id"],
                version=v,
                action=act,
                bindings=bindings,
                structured_sha256=sha(structured),
            )
        )
    return histories


def stale(events, meta, p):
    if not events:
        return False
    pages = read(p)["pages"]
    h = sha(p)
    return any(
        e["run_id"] != meta["run_id"]
        or e["source_sha256"] != meta["source_sha256"]
        or e["result_sha256"] != meta["result_sha256"]
        or e["structured_sha256"] != h
        or any(anchor(a["block_id"], pages) != a for a in e["bindings"])
        for e in events
    )


def append_history(p, events):
    p.parent.mkdir(parents=True, exist_ok=True)
    expected = jsonl(events)
    old = p.read_bytes() if p.exists() else b""
    check(expected.startswith(old) and (not old or old.endswith(b"\n")), p)
    if old == expected and p.exists():
        return
    with p.open("ab") as f:
        f.write(expected[len(old) :])
        f.flush()
        os.fsync(f.fileno())
