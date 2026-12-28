"""Keep every event and before-image. A waiver never grants index eligibility."""

import json
import os
import re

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
    states = {}
    for raw in db["events"]:
        batch = raw["batch"]
        s, r = batch.split(":")
        meta, m = runs[s, r]
        event = json.loads(raw["event"])
        cmd = event["command"]
        act = event["action"]
        v = event["version"]
        state = states.setdefault(
            batch, dict(version=0, gate_version=0, overlay={}, waiver=None)
        )
        check(
            cmd["result_sha256"] == r
            and v == state["version"] + int(act != "recompute")
            and cmd["base_version"] == state["version"],
            batch,
            v,
        )
        state["version"] = v
        structured = m / "raw/structured_content.json"
        bindings = []
        if act == "patch":
            pages = read(structured)["pages"]
            for e in cmd["edits"]:
                bindings.append(anchor(e["block_id"], pages))
                state["overlay"].setdefault(e["block_id"], {})[e["field"]] = e["value"]
            state.update(review="in_review", waiver=None)
        else:
            state["gate_version"] = v
            if act == "review":
                state["review"] = cmd["review"]
            elif act == "waiver":
                state["waiver"] = {
                    k: cmd[k] for k in ("actor", "reason", "purposes", "items")
                }
            else:
                check(act == "recompute", act)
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
    check(set(states) == {x["batch"] for x in db["heads"]}, "heads")
    for row in db["heads"]:
        h = json.loads(row["state"])
        st = states[row["batch"]]
        summary = h["summary"]
        check(
            st["overlay"] == h["overlay"]
            and all(st[k] == summary[k] for k in ("review", "version", "gate_version")),
            row["batch"],
        )
        w = st["waiver"]
        actual = summary.get("waiver")
        check(
            bool(w) == bool(actual)
            and all(actual[k] == v for k, v in (w or {}).items()),
            "waiver",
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
