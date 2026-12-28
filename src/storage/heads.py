"""Reproduce the snapshot ledger without reading its heads as initial state."""

import json
import sqlite3
from contextlib import closing

from src.step1_ingest.processing.quality_gate import eligible_waiver_units, fingerprint

from .fs_utils import LEGACY, check, digest, encode, read, sha


def blobs():
    path = LEGACY / "sqlite_snapshot/demo.sqlite"
    (entry,) = (
        v
        for v in read(LEGACY / "sync_manifest.json")["sqlite_snapshots"]
        if v["target_path"] == str(path)
    )
    check(sha(path) == entry["sha256"], "snapshot checksum")
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        prep = {}
        for s, r, status, raw, checksum in db.execute(
            "select document_id,result_sha256,status,artifacts,checksum from preparations"
        ):
            check(status == "ready" and digest(raw) == checksum, "preparation", s)
            prep[s, r] = json.loads(raw)
        jobs = {
            key: (batch, json.loads(job), json.loads(raw))
            for key, batch, job, raw in db.execute(
                "select id,batch,job,artifacts from jobs"
            )
        }
    return prep, jobs


def derive(state, data, pages, *, recomputed):
    sm = state["summary"]
    report = data["report"]
    units = data["units"]
    for item in (report, units, data["structured"]):
        check(
            item["document_sha256"] == sm["id"]
            and item["result_sha256"] == sm["result_sha256"],
            "artifact owner",
        )
    gate = report["gate"]
    check(
        report["source_verified"]
        and report["pages"] == len(pages) == sm["pages"]
        and fingerprint(units) == gate["semantic_digest"]
        and fingerprint(data["structured"]) == gate["document_digest"],
        "gate evidence",
        sm["id"],
    )
    issues = []
    for k, item in enumerate(report["issues"]):
        locations = []
        for evidence in item["evidence"]:
            i, j = evidence.get("page_idx"), evidence.get("block_idx")
            block = None
            if i is not None and j is not None:
                check(
                    0 <= i < len(pages) and 0 <= j < len(pages[i]["blocks"]),
                    "issue location",
                )
                block = f"/pages/{i}/blocks/{j}"
            locations.append(
                dict(page_idx=i, block_id=block, subpath=evidence.get("subpath"))
            )
        issues.append(
            dict(
                id=f"0:{k}",
                locations=locations,
                **{key: item[key] for key in ("code", "severity", "message")},
            )
        )
    state["issues"] = issues
    if recomputed:
        state["printed"] = [p["printed"] for p in units["pages"]]
    sm.update(
        gate=gate["purposes"],
        gate_version=sm["version"],
        quality=report["status"],
        issue_count=len(issues),
        waiver=None,
    )
    return units["units"]


def replay(db, runs):
    prep, jobs = blobs()
    assets = {a["document_id"]: a for a in db["assets"]}
    states = {}
    units = {}
    consumed = set()
    for seq, row in enumerate(db["events"], 1):
        check(seq == row["seq"], "event sequence")
        batch = row["batch"]
        s, r = batch.split(":")
        _, archive = runs[s, r]
        pages = read(archive / "raw/structured_content.json")["pages"]
        if batch not in states:
            asset = assets[s]
            sm = dict(
                id=s,
                name=asset["name"],
                pages=asset["pages"],
                version=0,
                result_sha256=r,
                review="pending",
            )
            state = dict(overlay={}, printed=[], summary=sm)
            data = prep.get((s, r))
            if data is None:
                base = archive.parents[1] / "v2"
                data = dict(
                    report=read(base / "m7" / s / "quality_report.json"),
                    units=read(base / "m6" / s / "semantic_units.json"),
                    structured=read(base / "m6" / s / "structured.json"),
                )
            units[batch] = derive(state, data, pages, recomputed=False)
            states[batch] = state
        state = states[batch]
        sm = state["summary"]
        e = json.loads(row["event"])
        cmd = e["command"]
        action = e["action"]
        v = sm["version"]
        check(
            cmd["base_version"] == v
            and cmd["result_sha256"] == r
            and e["version"] == v + int(action != "recompute"),
            "event version",
            seq,
        )
        if action == "patch":
            before = []
            for edit in cmd["edits"]:
                key, field = edit["block_id"], edit["field"]
                i, j = map(int, key.split("/")[2::2])
                fields = state["overlay"].setdefault(key, {})
                old = fields.get(
                    field,
                    pages[i]["blocks"][j].get(
                        field, False if field == "excluded" else None
                    ),
                )
                before.append(dict(edit, value=old))
                fields[field] = edit["value"]
            check(encode(before) == encode(e["before"]), "patch before", seq)
            sm.update(review="in_review", waiver=None)
        elif action == "recompute":
            key = e["job_id"]
            owner, job, data = jobs[key]
            check(
                key not in consumed
                and owner == batch
                and job["id"] == key
                and job["status"] == "succeeded"
                and job["document_id"] == s
                and job["version"] == v
                and data["overlay"] == state["overlay"],
                "job",
                seq,
            )
            consumed.add(key)
            units[batch] = derive(state, data, pages, recomputed=True)
        elif action == "review":
            if sm["gate_version"] == v:
                sm["gate_version"] += 1
            sm["review"] = cmd["review"]
            if sm["waiver"] and sm["review"] == "approved":
                sm["waiver"].update(version=v + 1, gate_version=sm["gate_version"])
            else:
                sm["waiver"] = None
        else:
            check(
                action == "waiver"
                and cmd["confirmed"] is True
                and sm["gate_version"] == v,
                "waiver",
            )
            released = {
                p: eligible_waiver_units(units[batch], set(sm["gate"][p]["scope"]))
                for p in cmd["purposes"]
            }
            sm["gate_version"] += 1
            sm["waiver"] = dict(
                actor=cmd["actor"],
                reason=cmd["reason"],
                at=e["at"],
                items=cmd["items"],
                purposes=cmd["purposes"],
                released=released,
                version=v + 1,
                gate_version=v + 1,
                result_sha256=r,
            )
        sm["version"] = e["version"]
    check(
        consumed == set(jobs)
        and len(states) == len(db["heads"])
        and set(states) == {h["batch"] for h in db["heads"]},
        "head coverage",
    )
    for row in db["heads"]:
        expected = states[row["batch"]]
        actual = json.loads(row["state"])
        # The first schema predated waiver. Missing is equivalent to null only.
        actual["summary"].setdefault("waiver", None)
        check(
            encode(expected) == encode(actual),
            "derived head mismatch",
            row["batch"],
            [k for k in expected if expected[k] != actual.get(k)],
            [
                k
                for k, v in expected["summary"].items()
                if v != actual["summary"].get(k)
            ],
        )
    return states
