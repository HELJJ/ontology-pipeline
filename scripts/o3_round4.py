"""Single pre-registered Round 4 runner and offline auditor for o3_trial_v4 (o3.3.2).

Default mode is strictly offline audit. Live execution requires --send-approved,
enforces deduplication (refuses if timing.json or checkpoint.json exists), strictly
executes scripts/o3_candidate_v4_plan.json through scripts/o3_queue.py (including
reconcile pause on post-HTTP-200 body drops, zero resampling, zero extra reruns),
and protects all historical caches (v1/v2/v3/v3_rerun) and upstream snapshots.
"""

import argparse
import re
import time
from collections import Counter
from pathlib import Path

from scripts import o3_candidate as v31
from scripts import o3_candidate_v4 as v4
from scripts import o3_queue as q
from scripts import o3_retest_report as r2rep
from scripts import o3_round3 as r3

v = v4.v
rt = v4.rt
OUT = rt.OUT.with_name("o3_trial_v4")
NOTES = Path(__file__).with_name("o3_v4_notes.json")


def run_once(out_dir: Path = OUT) -> dict:
    """Execute the single approved pre-registered Round 4 run (o3.3.2)."""
    out_dir = Path(out_dir)
    v.require(not (out_dir / "timing.json").exists(), "round 4 already executed")
    v.require(not (out_dir / "checkpoint.json").exists(), "round 4 checkpoint exists")
    xs = v31.load_cached_inputs()
    plan = v4.manifest(xs)
    v.require(plan == v.read(v4.PLAN), "v4 registration drift")
    before_hist = v4.all_history_snapshot()
    v.require(before_hist == plan["history"], "history drift before Round 4")

    secret = r3._load_secret()
    transport = r3._AuthorizedTransport(secret)
    start = time.monotonic()
    try:
        state = q.run(out_dir, xs, transport, cand_mod=v4)
    finally:
        transport.close()
    wall_seconds = round(time.monotonic() - start, 3)

    v.require(
        v4.all_history_snapshot() == before_hist, "history modified during Round 4"
    )
    timing = {
        "wall_seconds": wall_seconds,
        "plan_key": plan["key"],
        "version": plan["version"],
        "pause": state["pause"],
        "attempts": len(state["logs"]),
        "batches_attempted": len({e["batch"] for e in state["logs"]}),
        "batches_succeeded": sum(e.get("state") == "success" for e in state["logs"]),
        "results_count": len(state["results"]),
        "history_verified": before_hist,
    }
    q.atomic_write(out_dir / "timing.json", timing)
    return timing


def _answer_type(group: str, n: int) -> str:
    kind = {
        "条件限值": "数值",
        "工序": "过程",
        "风险": "约束",
        "材料": "属性",
        "设备": "属性",
    }.get(group, "溯源")
    if kind == "溯源":
        return "citation"
    if n == 107:
        return "range_or_tolerance"
    if kind == "数值":
        return "number_with_unit"
    if group == "工序":
        return "procedure"
    if n in (54, 55, 111, 46, 57, 59):
        return "list"
    return "entity"


def audit(out_dir: Path = OUT, *, include_traces: bool = True) -> dict:
    """Offline audit of Round 4 checkpoint with CQ, answers, traces, and gap probes."""
    out_dir = Path(out_dir)
    xs = v31.load_cached_inputs()
    plan = v4.manifest(xs)
    v.require(plan == v.read(v4.PLAN), "v4 registration drift")
    before_hist = v4.all_history_snapshot()
    v.require(before_hist == plan["history"], "history drift")

    ckpt_path = out_dir / "checkpoint.json"
    v.require(ckpt_path.exists(), "Round 4 checkpoint missing")
    raw_ckpt = ckpt_path.read_text("utf8")
    v.require(
        "Authorization" not in raw_ckpt and "Bearer " not in raw_ckpt, "secret leak"
    )

    state = v.read(ckpt_path)
    v.require(state["key"] == plan["key"], "checkpoint key mismatch")
    timing = (
        v.read(out_dir / "timing.json") if (out_dir / "timing.json").exists() else {}
    )
    notes = v.read(NOTES) if NOTES.exists() else {}

    ctx = None
    seeds = None
    classes = None
    if include_traces and v.UP.exists():
        ctx = v.load()
        _, docs, ev_all, routes, _, quality, classes = ctx
        seeds = v.select(docs, ev_all, routes, quality)

    logs = state["logs"]
    batch_by_slot = {n: b for b in plan["batches"] for n in b["slots"]}
    logs_by_batch: dict[int, list[dict]] = {}
    for entry in logs:
        logs_by_batch.setdefault(entry["batch"], []).append(entry)

    sample_set = set(v.read(rt.PLAN)["sample"])
    records = []
    registry = []
    expected_answers = []
    traces = []
    reference_gaps = []

    for n in rt.ordered():
        x = xs[n]
        ev = x["evidence"]
        batch = batch_by_slot[n]
        b_logs = logs_by_batch.get(batch["batch"], [])
        last_log = b_logs[-1] if b_logs else None
        res = state["results"].get(str(n))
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

        recheck = v4.check(raw, x) if raw else None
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
        review_key = v.key(
            [batch["request"], (last_log or {}).get("id"), raw, ev["id"]]
        )
        tech_note = notes.get(review_key, "unreviewed")

        if res is None or not raw:
            verdict = "empty"
        elif errors or tech_note not in ("ok", "unreviewed"):
            verdict = "reject"
        elif x["group"] == "时效":
            verdict = "abstain"
        else:
            verdict = "usable"

        trace_obj = None
        if ctx is not None and anchor and cq_id:
            trace_obj = v.trace(ctx, seeds, cq_id, anchor, ev["id"])
            if x["group"] == "时效":
                trace_obj.update(
                    gap_classification=None,
                    gap_detail="unknown，未核验外部时效",
                    search_status="unverified",
                )
            elif verdict != "usable":
                trace_obj.update(
                    gap_classification=None,
                    gap_detail=str(errors or tech_note),
                )
            traces.append(trace_obj)
            if verdict == "usable":
                for edge in trace_obj["hop2_expansion_edges"]:
                    if (
                        edge["edge_kind"] == "normative_reference"
                        and edge["from_evidence_id"] == ev["id"]
                        and edge["ref_canonical"] in (raw_answer or "").replace(" ", "")
                    ):
                        reference_gaps.append(
                            {
                                "cq_id": cq_id,
                                "n": n,
                                "trace_id": trace_obj["trace_id"],
                                "missing": edge["ref_canonical"],
                                "gap_classification": "corpus_gap",
                                "scope": "仅指被引外标正文，原条文引用的文件名仍可作答",
                            }
                        )

        rec = {
            "n": n,
            "unit_id": ev["unit_id"],
            "clause": clause_match[0] if clause_match else None,
            "group": x["group"],
            "batch": batch["batch"],
            "sample": n in sample_set,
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
            "trace_id": trace_obj["trace_id"] if trace_obj else None,
            "batch_state": (last_log or {}).get("state", "not_attempted"),
            "batch_delivery": (last_log or {}).get("delivery", "not_attempted"),
        }
        records.append(rec)

        if verdict in ("usable", "abstain"):
            kind = {
                "条件限值": "数值",
                "工序": "过程",
                "风险": "约束",
                "材料": "属性",
                "设备": "属性",
            }.get(x["group"], "溯源")
            cls_ids = (
                [classes[v.CLASS.get(x["group"], x["group"])]]
                if classes
                else x["expected_skeleton_classes"]
            )
            registry.append(
                {
                    "cq_id": cq_id,
                    "schema_version": "1.0",
                    "scope_version": x["scope_version"],
                    "scope_digest": x["scope_digest"],
                    "source_type": "llm_extracted",
                    "eval_partition": "dev_check",
                    "question": question,
                    "cq_category": kind,
                    "user_role": "施工质检员",
                    "story_id": None,
                    "answer_type": _answer_type(x["group"], n),
                    "expected_skeleton_classes": cls_ids,
                    "expected_skeleton_relations": [],
                    "anchor_terms": [anchor],
                    "evidence_ids": [ev["id"]],
                    "source_grade_ceiling": "core",
                    "acceptance_weight": "exploratory",
                    "two_hop_trace_id": trace_obj["trace_id"] if trace_obj else None,
                    "review_status": "draft",
                    "derivation": {
                        "stage": "O3",
                        "version": plan["version"],
                        "model": (last_log or {}).get("model") or plan["model"],
                        "request": batch["request"],
                        "response_id": (last_log or {}).get("id"),
                        "status": "trial_unfrozen",
                    },
                }
            )
            expected_answers.append(
                {
                    "cq_id": cq_id,
                    "n": n,
                    "group": x["group"],
                    "sample": n in sample_set,
                    "question": question,
                    "clause": clause_match[0] if clause_match else None,
                    "quote_answer": (res or {}).get("quote_answer"),
                    "display_answer": (res or {}).get("display_answer"),
                    "quote_span": (res or {}).get("quote_span"),
                    "source_span": (res or {}).get("source_span"),
                    "evidence": ev,
                    "standard_code": x["standard"],
                    "currency": x["currency"],
                    "metadata_source": x["currency_source"],
                    "verdict": verdict,
                    "business_review": "pending",
                }
            )

    gap_probes = list(r2rep.probes(ctx, seeds)) if ctx is not None else []

    batch_summary = []
    for b in plan["batches"]:
        b_logs = logs_by_batch.get(b["batch"], [])
        last_log = b_logs[-1] if b_logs else None
        batch_summary.append(
            {
                "batch": b["batch"],
                "group": b["group"],
                "slots": b["slots"],
                "sample": b["sample"],
                "bytes": b["bytes"],
                "attempts": len(b_logs),
                "final_state": (last_log or {}).get("state", "not_attempted"),
                "final_delivery": (last_log or {}).get("delivery", "not_attempted"),
                "http": (last_log or {}).get("http"),
                "error": (last_log or {}).get("error"),
                "chain": (last_log or {}).get("chain"),
                "last_phase": r3._last_phase(last_log) if last_log else None,
                "durations": r3._phase_durations(last_log) if last_log else None,
            }
        )

    failures = [
        {
            "batch": entry["batch"],
            "group": entry.get("group"),
            "attempt": entry["attempt"],
            "state": entry.get("state"),
            "delivery": entry.get("delivery"),
            "http": entry.get("http"),
            "error": entry.get("error"),
            "chain": entry.get("chain"),
            "write_started": entry.get("write_started", False),
            "written": entry.get("written", False),
            "last_phase": r3._last_phase(entry),
            "durations": r3._phase_durations(entry),
            "delay": entry.get("delay"),
            "retry_after": entry.get("retry_after"),
        }
        for entry in logs
        if entry.get("state") != "success"
    ]

    sample_rows = [r for r in records if r["sample"]]
    sample_usable = sum(r["verdict"] == "usable" for r in sample_rows)
    numeric_usable_ok = all(
        not r["errors"]
        for r in records
        if r["group"] == "条件限值" and r["verdict"] == "usable"
    )
    all_loc_ok = all(r["location_ok"] for r in records)
    meets_threshold = (
        sample_usable >= plan["threshold"] and numeric_usable_ok and all_loc_ok
    )

    # Only select ~5 O4 preview candidates when threshold (>=16/20) is strictly met.
    candidates = []
    if meets_threshold:
        preferred = [82, 101, 102, 57, 45, 56, 112, 107, 54, 59]
        by_n = {r["n"]: r for r in records if r["verdict"] == "usable"}
        for n in preferred:
            if n in by_n and len(candidates) < 5:
                candidates.append(by_n[n])

    summary = {
        "version": plan["version"],
        "plan_key": plan["key"],
        "model": plan["model"],
        "pause": state["pause"],
        "wall_seconds": timing.get("wall_seconds"),
        "batches_total": len(plan["batches"]),
        "batches_attempted": len(logs_by_batch),
        "batches_succeeded": sum(b["final_state"] == "success" for b in batch_summary),
        "attempts_total": len(logs),
        "attempts_succeeded": sum(e.get("state") == "success" for e in logs),
        "attempts_failed": len(failures),
        "delivery_counts": dict(Counter(e.get("delivery") for e in logs)),
        "state_counts": dict(Counter(e.get("state") for e in logs)),
        "sample_verdicts": dict(Counter(r["verdict"] for r in sample_rows)),
        "all_verdicts": dict(Counter(r["verdict"] for r in records)),
        "threshold": plan["threshold"],
        "meets_threshold": meets_threshold,
        "location_all_ok": all_loc_ok,
        "candidates_count": len(candidates),
        "reference_gaps": reference_gaps,
        "gap_probes_count": len(gap_probes),
        "total_cost": r3.costs(logs),
        "retry_cost": r3.costs([e for e in logs if e["attempt"] > 1]),
        "failures": failures,
        "batches": batch_summary,
    }
    v.save(out_dir / "all.jsonl", records)
    v.save(out_dir / "sample.jsonl", sample_rows)
    v.save(out_dir / "cq_registry.jsonl", registry)
    v.save(out_dir / "expected_answers.jsonl", expected_answers)
    v.save(out_dir / "two_hop_traces.jsonl", traces)
    v.save(out_dir / "gap_probes.jsonl", gap_probes)
    v.save(out_dir / "candidates.jsonl", candidates)
    v.save(out_dir / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-approved", action="store_true")
    args = parser.parse_args()
    if args.send_approved:
        t = run_once(OUT)
        print("RUN:", v.pack(t), flush=True)
    res = audit(OUT)
    print("AUDIT:", v.pack(res))
