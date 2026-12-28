"""Authorized single-shot rerun and offline audit for the 6 HTTP-200 body-drop batches from Round 3.

Default mode is strictly offline audit. Live execution requires --send-approved, verifies
that no prior rerun exists, sends each of the 6 originally dropped batches at most once
with identical pre-registered payloads (zero retries, zero prompt/rule changes, zero
touching of v1/v2/v3/upstream), and stores all outputs independently in o3_trial_v3_rerun.
"""

import argparse
import re
import time
from collections import Counter
from pathlib import Path

import httpx

from scripts import o3_candidate as cand
from scripts import o3_queue as q
from scripts import o3_round3 as r3

v = cand.v
rt = cand.rt
OUT = r3.OUT.with_name("o3_trial_v3_rerun")
NOTES = Path(__file__).with_name("o3_v3_rerun_notes.json")


def history_snapshot() -> dict[str, str]:
    """Digest all files in o3_trial_v1, o3_trial_v2, and o3_trial_v3 to guarantee immutability."""
    return {
        folder.name: v.key(
            {
                p.relative_to(folder).as_posix(): v.digest(p.read_bytes())
                for p in sorted(folder.rglob("*"))
                if p.is_file()
            }
        )
        for folder in (v.OUT, rt.OUT, r3.OUT)
    }


def failed_batches_from_v3(plan: dict) -> list[dict]:
    """Identify the exact HTTP-200 mid-body dropped batches from original o3_trial_v3."""
    ckpt = v.read(r3.OUT / "checkpoint.json")
    v.require(ckpt["key"] == plan["key"], "v3 checkpoint key mismatch")
    by_batch = {b["batch"]: b for b in plan["batches"]}
    failed = []
    for entry in ckpt["logs"]:
        if entry.get("state") == "success":
            continue
        last_phase = r3._last_phase(entry)
        v.require(
            entry.get("http") == 200
            and entry.get("error") == "RemoteProtocolError"
            and last_phase == "receive_response_body.failed",
            f"unexpected failure signature on batch {entry['batch']}",
        )
        failed.append(by_batch[entry["batch"]])
    v.require(
        [b["batch"] for b in failed] == [2, 5, 6, 10, 12, 16]
        and sum(len(b["slots"]) for b in failed) == 10,
        "unexpected failed batch set",
    )
    return failed


def _classify_rerun_delivery(log: dict, exc: BaseException | None) -> tuple[str, str]:
    http = log.get("http")
    if exc is None and http is not None and 200 <= http < 300:
        return "success", "responded_ok"
    if http is not None and 200 <= http < 300:
        if isinstance(exc, httpx.TransportError):
            return "body_stream_drop", "responded_body_truncated"
        return "parse_failed", "responded_parse_failed"
    if http is not None:
        return "http_error", "responded_http_error"
    if log.get("write_started"):
        return "reconcile", "written_unknown"
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return "not_sent_error", "not_sent"
    return "reconcile", "unknown"


def run_once(out_dir: Path = OUT) -> dict:
    """Execute one single-shot request per failed batch (max 1 attempt each, zero retries)."""
    out_dir = Path(out_dir)
    v.require(not (out_dir / "timing.json").exists(), "round 3 rerun already executed")
    v.require(
        not (out_dir / "checkpoint.json").exists(), "round 3 rerun checkpoint exists"
    )
    xs = cand.load_cached_inputs()
    plan = cand.manifest(xs)
    v.require(plan == v.read(cand.PLAN), "registration drift")
    before_hist = history_snapshot()
    v.require(
        {k: before_hist[k] for k in ("o3_trial_v1", "o3_trial_v2")} == plan["history"],
        "v1/v2 history drift before rerun",
    )
    targets = failed_batches_from_v3(plan)

    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = out_dir / "checkpoint.json"
    secret = r3._load_secret()
    transport = r3._AuthorizedTransport(secret)
    start = time.monotonic()

    with q.writer_lock(out_dir / "writer.lock"):
        state = {
            "key": plan["key"],
            "source_round": "o3_trial_v3",
            "mode": "single_shot_failed_batches_only",
            "target_batches": [b["batch"] for b in targets],
            "history_before": before_hist,
            "logs": [],
            "results": {},
        }

        def persist() -> None:
            q.atomic_write(ckpt_path, state)

        persist()
        try:
            with httpx.Client(
                transport=transport, timeout=100, trust_env=False
            ) as client:
                for batch in targets:
                    req_body = cand.body(xs, batch["group"], batch["slots"])
                    v.require(
                        v.key([v.URL, req_body]) == batch["request"], "body drift"
                    )
                    log = {
                        "batch": batch["batch"],
                        "group": batch["group"],
                        "request": batch["request"],
                        "attempt": 1,
                        "started": time.time(),
                        "phases": {},
                    }
                    state["logs"].append(log)
                    persist()

                    caught: BaseException | None = None
                    try:
                        rows = q.attempt(client, req_body, log, persist, time.time)
                        if log.get("http") is not None and 200 <= log["http"] < 300:
                            answers = q.validate(rows, batch, xs)
                            v.require(
                                not (state["results"].keys() & answers.keys()),
                                "duplicate result",
                            )
                            state["results"].update(answers)
                    except (
                        httpx.HTTPError,
                        ValueError,
                        KeyError,
                        IndexError,
                        TypeError,
                    ) as exc:
                        caught = exc
                        log.update(
                            error=type(exc).__name__,
                            chain=q.exception_chain(exc),
                        )

                    st, deliv = _classify_rerun_delivery(log, caught)
                    log["state"] = st
                    log["delivery"] = deliv
                    log["ended"] = time.time()
                    persist()
        finally:
            transport.close()

    wall_seconds = round(time.monotonic() - start, 3)
    after_hist = history_snapshot()
    v.require(after_hist == before_hist, "historical caches modified during rerun")
    timing = {
        "wall_seconds": wall_seconds,
        "plan_key": plan["key"],
        "version": plan["version"],
        "target_batches": [b["batch"] for b in targets],
        "attempts": len(state["logs"]),
        "batches_succeeded": sum(e["state"] == "success" for e in state["logs"]),
        "batches_failed": sum(e["state"] != "success" for e in state["logs"]),
        "results_count": len(state["results"]),
        "history_verified": after_hist,
    }
    q.atomic_write(out_dir / "timing.json", timing)
    return timing


def _record_from_result(
    n: int,
    x: dict,
    batch: dict,
    sample_set: set[int],
    last_log: dict | None,
    res: dict | None,
    notes: dict[str, str],
    source_tag: str,
) -> dict:
    ev = x["evidence"]
    raw = (res or {}).get("raw") or {}
    question = (res or {}).get("question") or raw.get("question", "")
    target = (res or {}).get("target") or raw.get("target", "")
    anchor = (res or {}).get("anchor") or raw.get("anchor", "")
    raw_answer = raw.get("answer") or (res or {}).get("quote_answer") or ""
    errors = list((res or {}).get("errors", []))
    if res is None:
        errors = [f"batch_{last_log['state']}" if last_log else "not_attempted"]
    clause_match = re.match(r"[0-9.]+", ev["quote"])
    loc = ev["locator"]
    location_ok = bool(
        ev["section_path"]
        and loc.get("bbox")
        and loc.get("block_path")
        and loc.get("physical_page")
        and clause_match
    )
    if not location_ok:
        errors.append("location")

    recheck = cand.check(raw, x) if raw else None
    if recheck is not None:
        v.require(
            recheck["errors"] == (res or {}).get("errors", []),
            f"recheck drift A{n:03d}",
        )

    cq_id = (
        "cq-"
        + v.key(
            [
                "llm_extracted",
                "dev_check",
                re.sub(r"\s+", "", question),
                x["scope_digest"],
            ]
        )[:16]
        if question
        else None
    )
    review_key = v.key([batch["request"], (last_log or {}).get("id"), raw, ev["id"]])
    tech_note = notes.get(review_key, "unreviewed")

    if res is None or not raw:
        verdict = "empty"
    elif errors or tech_note not in ("ok", "unreviewed"):
        verdict = "reject"
    elif x["group"] == "时效":
        verdict = "abstain"
    else:
        verdict = "usable"

    return {
        "n": n,
        "unit_id": ev["unit_id"],
        "clause": clause_match[0] if clause_match else None,
        "group": x["group"],
        "batch": batch["batch"],
        "sample": n in sample_set,
        "source_round": source_tag,
        "cq_id": cq_id,
        "review_key": review_key,
        "target": target,
        "question": question,
        "anchor": anchor,
        "raw_answer": raw_answer,
        "quote_answer": (res or {}).get("quote_answer"),
        "display_answer": (res or {}).get("display_answer"),
        "quote_span": (res or {}).get("quote_span"),
        "source_span": (res or {}).get("source_span"),
        "errors": errors,
        "technical_note": tech_note,
        "verdict": verdict,
        "location_ok": location_ok,
        "physical_page": loc.get("physical_page"),
        "block_path": loc.get("block_path"),
        "section_path": ev["section_path"],
        "evidence_id": ev["id"],
        "request": batch["request"],
        "response_id": (last_log or {}).get("id"),
        "model": (last_log or {}).get("model"),
        "batch_state": (last_log or {}).get("state", "not_attempted"),
        "batch_delivery": (last_log or {}).get("delivery", "not_attempted"),
    }


def audit(out_dir: Path = OUT) -> dict:
    """Offline audit of the 6-batch rerun and merged v3+rerun stats without touching history."""
    out_dir = Path(out_dir)
    xs = cand.load_cached_inputs()
    plan = cand.manifest(xs)
    v.require(plan == v.read(cand.PLAN), "registration drift")
    targets = failed_batches_from_v3(plan)
    target_nums = {b["batch"] for b in targets}

    ckpt_path = out_dir / "checkpoint.json"
    v.require(ckpt_path.exists(), "rerun checkpoint missing")
    raw_ckpt = ckpt_path.read_text("utf8")
    v.require(
        "Authorization" not in raw_ckpt and "Bearer " not in raw_ckpt, "secret leak"
    )

    state = v.read(ckpt_path)
    v.require(state["key"] == plan["key"], "rerun checkpoint key mismatch")
    v.require(state["history_before"] == history_snapshot(), "historical cache drift")

    timing = (
        v.read(out_dir / "timing.json") if (out_dir / "timing.json").exists() else {}
    )
    v3_ckpt = v.read(r3.OUT / "checkpoint.json")
    v3_summary = v.read(r3.OUT / "summary.json")
    v3_notes = v.read(r3.NOTES) if r3.NOTES.exists() else {}
    rerun_notes = v.read(NOTES) if NOTES.exists() else {}

    v3_log_by_batch = {e["batch"]: e for e in v3_ckpt["logs"]}
    rerun_log_by_batch = {e["batch"]: e for e in state["logs"]}
    v.require(set(rerun_log_by_batch) == target_nums, "rerun batch coverage mismatch")
    v.require(len(state["logs"]) == len(targets), "unexpected extra attempts in rerun")

    batch_by_slot = {n: b for b in plan["batches"] for n in b["slots"]}
    sample_set = set(v.read(rt.PLAN)["sample"])

    rerun_rows = []
    merged_rows = []
    for n in rt.ordered():
        b = batch_by_slot[n]
        if b["batch"] in target_nums:
            rec = _record_from_result(
                n,
                xs[n],
                b,
                sample_set,
                rerun_log_by_batch[b["batch"]],
                state["results"].get(str(n)),
                rerun_notes,
                "o3_trial_v3_rerun",
            )
            rerun_rows.append(rec)
            merged_rows.append(rec)
        else:
            rec = _record_from_result(
                n,
                xs[n],
                b,
                sample_set,
                v3_log_by_batch[b["batch"]],
                v3_ckpt["results"].get(str(n)),
                v3_notes,
                "o3_trial_v3",
            )
            merged_rows.append(rec)

    batch_details = []
    remaining_failures = []
    for b in targets:
        log = rerun_log_by_batch[b["batch"]]
        detail = {
            "batch": b["batch"],
            "group": b["group"],
            "slots": b["slots"],
            "sample": b["sample"],
            "bytes": b["bytes"],
            "request": b["request"],
            "http": log.get("http"),
            "state": log["state"],
            "delivery": log["delivery"],
            "error": log.get("error"),
            "chain": log.get("chain"),
            "write_started": log.get("write_started", False),
            "written": log.get("written", False),
            "last_phase": r3._last_phase(log),
            "durations": r3._phase_durations(log),
            "response_id": log.get("id"),
            "usage": log.get("usage"),
        }
        batch_details.append(detail)
        if log["state"] != "success":
            remaining_failures.append(detail)

    merged_sample = [r for r in merged_rows if r["sample"]]
    rerun_sample = [r for r in rerun_rows if r["sample"]]
    rerun_cost = r3.costs(state["logs"])
    combined_cost = r3.costs(v3_ckpt["logs"] + state["logs"])

    merged_usable_sample = sum(r["verdict"] == "usable" for r in merged_sample)
    summary = {
        "version": plan["version"],
        "plan_key": plan["key"],
        "model": plan["model"],
        "rerun_wall_seconds": timing.get("wall_seconds"),
        "v3_wall_seconds": v3_summary.get("wall_seconds"),
        "target_batches": [b["batch"] for b in targets],
        "rerun_batches_total": len(targets),
        "rerun_batches_succeeded": sum(b["state"] == "success" for b in batch_details),
        "rerun_batches_failed": len(remaining_failures),
        "rerun_delivery_counts": dict(Counter(e["delivery"] for e in state["logs"])),
        "rerun_state_counts": dict(Counter(e["state"] for e in state["logs"])),
        "rerun_sample_verdicts": dict(Counter(r["verdict"] for r in rerun_sample)),
        "rerun_all_verdicts": dict(Counter(r["verdict"] for r in rerun_rows)),
        "v3_original_sample_verdicts": v3_summary["sample_verdicts"],
        "v3_original_all_verdicts": v3_summary["all_verdicts"],
        "merged_sample_verdicts": dict(Counter(r["verdict"] for r in merged_sample)),
        "merged_all_verdicts": dict(Counter(r["verdict"] for r in merged_rows)),
        "threshold": plan["threshold"],
        "merged_meets_threshold": merged_usable_sample >= plan["threshold"],
        "rerun_cost": rerun_cost,
        "v3_original_cost": v3_summary["total_cost"],
        "combined_cost": combined_cost,
        "remaining_failures": remaining_failures,
        "batches": batch_details,
    }
    v.save(out_dir / "rerun_rows.jsonl", rerun_rows)
    v.save(out_dir / "merged_all.jsonl", merged_rows)
    v.save(out_dir / "merged_sample.jsonl", merged_sample)
    v.save(out_dir / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-approved", action="store_true")
    args = parser.parse_args()
    if args.send_approved:
        t = run_once(OUT)
        print("RERUN:", v.pack(t), flush=True)
    result = audit(OUT)
    print("AUDIT:", v.pack(result))
