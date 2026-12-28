"""Single pre-registered Round 3 runner and offline auditor for o3_trial_v3.

Default mode is strictly offline audit. Live execution requires --send-approved and
strictly enforces the pre-registered scripts/o3_candidate_plan.json, historical
immutability, and single-run timing lock.
"""

import argparse
import re
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

from scripts import o3_candidate as cand
from scripts import o3_queue as q

v = cand.v
rt = cand.rt
OUT = rt.OUT.with_name("o3_trial_v3")
CREDENTIAL_DIR = v.ROOT.parent / "dagon" / "apps" / "workbench-api"
NOTES = Path(__file__).with_name("o3_v3_notes.json")


class _AuthorizedTransport(httpx.HTTPTransport):
    """Fresh-connection HTTP/1.1 transport that attaches Authorization only on the wire."""

    def __init__(self, secret: str) -> None:
        super().__init__(
            http2=False,
            limits=httpx.Limits(max_keepalive_connections=0),
        )
        self._header = ("Authorization", "Bearer " + secret)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        headers = httpx.Headers(request.headers.raw)
        headers[self._header[0]] = self._header[1]
        authed = httpx.Request(
            method=request.method,
            url=request.url,
            headers=headers,
            stream=request.stream,
            extensions=request.extensions,
        )
        return super().handle_request(authed)


def _load_secret() -> str:
    path_str = str(CREDENTIAL_DIR)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
    import deepseek_config

    cred = deepseek_config.credential()
    v.require(cred is not None, "DeepSeek credential unavailable")
    return cred.get_secret_value()


def costs(logs: list[dict]) -> dict:
    usage: Counter[str] = Counter()
    for entry in logs:
        usage.update(
            {
                k: val
                for k, val in entry.get("usage", {}).items()
                if isinstance(val, int)
            }
        )
    base = (
        usage["prompt_cache_hit_tokens"] * 0.15
        + usage["prompt_cache_miss_tokens"] * 4.5
        + usage["completion_tokens"] * 13.5
    ) / 1e6
    return {
        "attempts": len(logs),
        "metered": sum("usage" in entry for entry in logs),
        "unmetered": sum("usage" not in entry for entry in logs),
        "errors": sum(entry.get("state") != "success" for entry in logs),
        "usage": dict(usage),
        "yuan_low_high": [round(base, 5), round(base * 2, 5)],
    }


def _phase_durations(log: dict) -> dict[str, float | None]:
    p = log.get("phases") or {}

    def span(a: str, b: str) -> float | None:
        if a in p and b in p:
            return round(p[b] - p[a], 4)
        return None

    return {
        "total_s": round(log["ended"] - log["started"], 3)
        if "ended" in log and "started" in log
        else None,
        "connect_tcp_s": span("connect_tcp.started", "connect_tcp.complete"),
        "start_tls_s": span("start_tls.started", "start_tls.complete"),
        "send_body_s": span(
            "send_request_headers.started", "send_request_body.complete"
        ),
        "ttfb_s": span(
            "send_request_body.complete", "receive_response_headers.complete"
        ),
        "recv_body_s": span(
            "receive_response_body.started", "receive_response_body.complete"
        ),
    }


def _last_phase(log: dict) -> str | None:
    p = log.get("phases") or {}
    if not p:
        return None
    return max(p.items(), key=lambda kv: kv[1])[0]


def run_once(out_dir: Path = OUT) -> dict:
    """Execute the single approved pre-registered Round 3 run."""
    out_dir = Path(out_dir)
    v.require(not (out_dir / "timing.json").exists(), "round 3 already executed")
    xs = cand.load_cached_inputs()
    plan = cand.manifest(xs)
    v.require(plan == v.read(cand.PLAN), "registration drift")
    before_history = cand.snapshot()
    v.require(before_history == plan["history"], "history drift before run")

    secret = _load_secret()
    transport = _AuthorizedTransport(secret)
    start = time.monotonic()
    try:
        state = q.run(out_dir, xs, transport)
    finally:
        transport.close()
    wall_seconds = round(time.monotonic() - start, 3)

    v.require(cand.snapshot() == before_history, "history modified during run")
    timing = {
        "wall_seconds": wall_seconds,
        "plan_key": plan["key"],
        "version": plan["version"],
        "pause": state["pause"],
        "attempts": len(state["logs"]),
        "batches_succeeded": sum(
            entry.get("state") == "success" for entry in state["logs"]
        ),
        "results_count": len(state["results"]),
    }
    q.atomic_write(out_dir / "timing.json", timing)
    return timing


def audit(out_dir: Path = OUT) -> dict:
    """Offline audit of Round 3 checkpoint without touching upstream or history."""
    out_dir = Path(out_dir)
    xs = cand.load_cached_inputs()
    plan = cand.manifest(xs)
    v.require(plan == v.read(cand.PLAN), "registration drift")
    v.require(cand.snapshot() == plan["history"], "history drift")

    ckpt_path = out_dir / "checkpoint.json"
    v.require(ckpt_path.exists(), "checkpoint missing")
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

    logs = state["logs"]
    batch_by_slot = {n: b for b in plan["batches"] for n in b["slots"]}
    logs_by_batch: dict[int, list[dict]] = {}
    for entry in logs:
        logs_by_batch.setdefault(entry["batch"], []).append(entry)

    sample_set = set(v.read(rt.PLAN)["sample"])
    records = []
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

        records.append(
            {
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
                "batch_state": (last_log or {}).get("state", "not_attempted"),
                "batch_delivery": (last_log or {}).get("delivery", "not_attempted"),
            }
        )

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
                "last_phase": _last_phase(last_log) if last_log else None,
                "durations": _phase_durations(last_log) if last_log else None,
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
            "last_phase": _last_phase(entry),
            "durations": _phase_durations(entry),
            "delay": entry.get("delay"),
            "retry_after": entry.get("retry_after"),
        }
        for entry in logs
        if entry.get("state") != "success"
    ]

    sample_rows = [r for r in records if r["sample"]]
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
        "total_cost": costs(logs),
        "retry_cost": costs([e for e in logs if e["attempt"] > 1]),
        "failures": failures,
        "batches": batch_summary,
    }
    v.save(out_dir / "all.jsonl", records)
    v.save(out_dir / "sample.jsonl", sample_rows)
    v.save(out_dir / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send-approved", action="store_true")
    args = parser.parse_args()
    if args.send_approved:
        t = run_once(OUT)
        print("RUN:", v.pack(t), flush=True)
    result = audit(OUT)
    print("AUDIT:", v.pack(result))
