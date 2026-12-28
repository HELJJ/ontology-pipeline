"""Keep every event and before-image. A waiver never grants index eligibility."""

import json
import os
import re

from .fs_utils import check, digest, jsonl, read, sha
from .heads import replay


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


def validate_append(
    event, meta, log, all_events, expected, structured, *, verified=False
):
    """Incremental offline writes accept transitions and bound edits only."""
    from datetime import datetime

    from .fs_utils import encode

    check(type(expected) is int and expected >= 0, "invalid version")
    check(
        set(event)
        == {
            "seq",
            "batch",
            "event",
            "source_sha256",
            "result_sha256",
            "run_id",
            "version",
            "action",
            "bindings",
            "structured_sha256",
        },
        "event envelope",
    )
    check(
        type(event["seq"]) is int
        and event["seq"] == max((x["seq"] for x in all_events), default=0) + 1,
        "global sequence",
    )
    check(
        event["batch"] == meta["source_sha256"] + ":" + meta["result_sha256"], "batch"
    )
    check(type(event["event"]) is str, "raw event")

    def unique(pairs):
        obj = dict(pairs)
        check(len(obj) == len(pairs), "duplicate field")
        return obj

    inner = json.loads(event["event"], object_pairs_hook=unique)
    check(
        set(inner) == {"version", "action", "at", "before", "job_id", "command"}
        and inner["job_id"] is None,
        "unsupported event",
    )
    check(
        datetime.fromisoformat(inner["at"].replace("Z", "+00:00")).tzinfo is not None,
        "event time",
    )
    action = event["action"]
    check(
        action == inner["action"] and action in ("review", "patch"),
        "unsupported command",
    )
    cmd = inner["command"]
    check(
        set(cmd)
        == {
            "result_sha256",
            "base_version",
            "actor",
            "reason",
            "edits" if action == "patch" else "review",
        },
        "command fields",
    )
    check(
        all(
            isinstance(cmd[k], str) and 0 < len(cmd[k].strip()) <= 256
            for k in ("actor", "reason")
        ),
        "attribution",
    )
    prior = [json.loads(x["event"]) for x in log if x["run_id"] == meta["run_id"]]
    version = prior[-1]["version"] if prior else 0
    check(
        all(
            type(v) is int
            for v in (event["version"], inner["version"], cmd["base_version"])
        )
        and inner["version"] == event["version"] == version + 1
        and cmd["base_version"] == version == expected
        and cmd["result_sha256"] == meta["result_sha256"],
        "command version or result",
    )
    check(not stale([event], meta, structured), "stale evidence")
    check(not any(json.loads(x["event"]) == inner for x in log), "duplicate event")
    overlay = {}
    review = "pending"
    pending = False
    for old in prior:
        if old["action"] == "patch":
            pending = True
            review = "in_review"
            for edit in old["command"]["edits"]:
                overlay[edit["block_id"], edit["field"]] = edit["value"]
        elif old["action"] == "recompute":
            continue
        elif old["action"] == "review":
            review = old["command"]["review"]
            pending |= review == "changes_requested"
    if action == "review":
        allowed = (
            ("approved", "changes_requested")
            if review == "in_review"
            else ("in_review",)
        )
        check(
            cmd["review"] in allowed
            and not (pending and not verified and cmd["review"] == "approved"),
            "review transition",
        )
        check(inner["before"] == [] and event["bindings"] == [], "unexpected edits")
        return
    pages = read(structured)["pages"]
    check(type(cmd["edits"]) is list and cmd["edits"], "missing edits")
    seen = set()
    before = []
    bindings = []
    for edit in cmd["edits"]:
        check(set(edit) == {"block_id", "field", "value"}, "edit fields")
        key, field, value = edit["block_id"], edit["field"], edit["value"]
        types = {
            "content": (str,),
            "type": (str,),
            "level": (int, type(None)),
            "excluded": (bool,),
        }
        check(
            field in types and type(value) in types[field] and (key, field) not in seen,
            "invalid edit",
        )
        seen.add((key, field))
        bindings.append(anchor(key, pages))
        i, j = map(int, key.split("/")[2::2])
        block = pages[i]["blocks"][j]
        before.append(
            dict(
                edit,
                value=overlay.get(
                    (key, field),
                    block.get(field, False if field == "excluded" else None),
                ),
            )
        )
    check(
        encode(before) == encode(inner["before"])
        and encode(bindings) == encode(event["bindings"]),
        "edit evidence",
    )
