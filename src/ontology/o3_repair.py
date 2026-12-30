"""Read-only V1 import plus the eight explicitly scoped repair batches."""

import json
from hashlib import sha256

from .o3 import digest, guard_batch, require
from .o3_lite import immutable
from .o3_model import CQ, Copy, eligible, parts, ready

HISTORY = "d6404a7cd6ac002af903d55f7f1310e1096c6f54812e39cd0fd0e75c4ec1416a"
RECEIPTS = "55d4d22723cbd910c804f7189083c7832bf86d10bec829b99d92797b4156950a"
APPROVAL = "task_81aa215e2789:retry-eight-only"


REPAIR_DIGEST = "50290ef439fb88273f4c1c622437e7b3061a8ebdfd4d00961f5a742b2b976593"


def check_repair_cache(folder):
    checks = {}
    for path in folder.iterdir():
        if len(path.name) == 64 and not path.suffix:
            immutable(path)
            checks[path.name] = sha256(path.read_bytes()).hexdigest()
    require(digest(checks) == REPAIR_DIGEST, "untrusted repair responses")
    return checks


def history(root):
    folder = root / "four" / "isolated"

    def pinned(path, pin):
        immutable(path)
        data = path.read_bytes()
        require(sha256(data).hexdigest() == pin, "changed pilot history")
        return data

    m = json.loads(pinned(folder / "o3_manifest.json", HISTORY))

    def raw(name):
        return pinned(folder / name, m["files"][name])

    old = list(map(json.loads, raw("isolated_candidates.jsonl").splitlines()))
    failed = list(map(json.loads, raw("failures.jsonl").splitlines()))
    calls = json.loads(raw("o3_coverage_audit.json"))["calls"]
    hashes = {}
    copies = {}
    for e in calls:
        path = root / "cache" / e["key"]
        immutable(path)
        data = path.read_bytes()
        hashes[e["key"]] = sha256(data).hexdigest()
        if e["stage"] == "copy":
            copies[e["context_sha256"]] = Copy.model_validate(json.loads(data)["value"])
    require(digest(hashes) == RECEIPTS and len(failed) == 8, "untrusted prior cache")
    guard_batch([old, failed])
    return old, failed, copies


def repair(model, units, c, root):
    old, failed, copies = history(root)
    if not model.key:
        model.cache_pins = check_repair_cache(model.cache)
    first = {q["provenance"]["unit_id"] for q in old if q["provenance"]["stage"] == 1}
    model.prior_copies = copies
    proposals = []
    for x in old:
        uid = x["provenance"]["unit_id"]
        if uid not in units or not ready(units[uid]):
            continue
        n = x["provenance"]["stage"]
        require(
            n == 1 or (uid not in first and eligible(units[uid])),
            "ineligible prior pass 2",
        )
        q = CQ.model_validate({k: x[k] for k in CQ.model_fields})
        proposals.append((uid, n, q))
    model.prior_count = len(proposals)
    jobs = []
    for i, f in enumerate(failed, 1):
        n = f["stage"]
        ids = [k for k in f["units"] if k in units and ready(units[k])]
        if not ids:
            continue
        require(
            n == 1 or all(k not in first and eligible(units[k]) for k in ids),
            "ineligible repair",
        )
        jobs.extend((i, n, group, p) for group, p in parts(ids, units, c, n))
    model.permitted_jobs = {digest(job[-1]) for job in jobs}
    failures = []
    for i, n, ids, payload in jobs:
        batch = model.request(payload)
        event = model.calls[-1]
        event.update(
            parent=i, units=ids, focus_rows=payload["units"][0].get("focus_rows")
        )
        if batch is None:
            failures.append(
                {
                    "parent": i,
                    "stage": n,
                    "error": "request_failed",
                    "units": ids,
                    "key": event["key"],
                }
            )
            continue
        event["generated"] = len(batch.items)
        for q in batch.items:
            if q.i >= len(ids):
                failures.append(
                    {
                        "parent": i,
                        "stage": n,
                        "error": "foreign_index",
                        "units": ids,
                        "proposal": q.model_dump(),
                    }
                )
                continue
            uid = ids[q.i]
            proposals.append((uid, n, q))
            for quote in q.quotes:
                model.copy_errors.add(quote)
                model.permitted_jobs.add(
                    digest({"text": units[uid]["source_text"], "error": quote})
                )
    return proposals, failures
