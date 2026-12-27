"""Offline evidence and accounting for the registered v2 batch."""

import re
from collections import Counter
from pathlib import Path

if __package__:
    from . import o3_retest as rt
else:
    import o3_retest as rt

v = rt.v1
OUT = rt.OUT
NOTES = Path(__file__).with_name("o3_v2_notes.json")


def costs(logs):
    usage = Counter()
    for x in logs:
        usage.update(
            {k: v for k, v in x.get("usage", {}).items() if isinstance(v, int)}
        )
    base = (
        usage["prompt_cache_hit_tokens"] * 0.15
        + usage["prompt_cache_miss_tokens"] * 4.5
        + usage["completion_tokens"] * 13.5
    ) / 1e6
    return {
        "attempts": len(logs),
        "unmetered": sum("usage" not in x for x in logs),
        "errors": sum("error" in x for x in logs),
        "usage": usage,
        "yuan_low_high": [base, base * 2],
    }


def inspect(ctx, seeds):
    idx, docs, _, routes, _, _, classes = ctx
    cfg = idx["configs"]["scope"]
    records = {}
    traces = []
    attempts = []
    notes = v.read(NOTES) if NOTES.exists() else {}
    for g, ns in v.GROUPS.items():
        h = v.key([v.URL, rt.request(g, seeds)])
        logs = v.read(OUT / "calls" / (h + ".json"))
        v.require(
            1 <= len(logs) <= 3
            and all(
                x["request"] == h and x["group"] == g and x["attempt"] == i
                for i, x in enumerate(logs, 1)
            ),
            "unexpected attempt",
        )
        attempts.extend(logs)
        response = logs[-1]
        for n in ns:
            a = seeds[n]
            doc = docs[a["document_sha256"]]
            rows = [
                x
                for x in response.get("rows", [])
                if isinstance(x, dict) and x.get("n") == n
            ]
            raw = rows[0] if len(rows) == 1 else {}
            errors = (
                rt.check(raw, g, a) if raw else ["missing" if not rows else "duplicate"]
            )
            q = raw.get("question", "")
            ans = raw.get("answer", "")
            anchor = raw.get("anchor", "")
            cid = (
                "cq-"
                + v.key(
                    ["llm_extracted", "dev_check", re.sub(r"\s+", "", q), cfg["digest"]]
                )[:16]
                if q
                else None
            )
            clause = re.match(r"[0-9.]+", a["quote"])
            loc = a["locator"]
            if not (
                a["section_path"]
                and loc.get("bbox")
                and loc.get("block_path")
                and loc.get("physical_page")
                and clause
            ):
                errors.append("location")
            if g == "时效" and doc["currency"] != "unknown":
                errors.append("currency")
            t = v.trace(ctx, seeds, cid, anchor, a["id"]) if anchor else None
            if t:
                if a["id"] not in {x["evidence_id"] for x in t["hop1_hits"]}:
                    errors.append("anchor miss")
                traces.append(t)
            fingerprint = v.key([h, response.get("id"), raw, a["id"]])
            note = notes.get(fingerprint, "pending")
            verdict = (
                "reject"
                if errors or note not in ("ok", "pending")
                else "pending"
                if note == "pending"
                else "abstain"
                if g == "时效"
                else "usable"
            )
            if t and verdict != "usable":
                t.update(gap_classification=None, gap_detail=str(errors or verdict))
            offset = a["quote"].find(ans) if ans else -1
            records[n] = {
                "n": n,
                "group": g,
                "cq_id": cid,
                "question": q,
                "expected_answer": ans,
                "anchor": anchor,
                "errors": errors,
                "verdict": verdict,
                "technical_note": note,
                "review_key": fingerprint,
                "business_review": "pending",
                "scope_digest": cfg["digest"],
                "scope_version": cfg["version"],
                "expected_skeleton_classes": [classes[v.CLASS.get(g, g)]],
                "source_type": "llm_extracted",
                "eval_partition": "dev_check",
                "status": "trial_unfrozen",
                "source_grade": routes[a["id"]]["source_grade"],
                "model": response.get("model"),
                "request": h,
                "response_id": response.get("id"),
                "evidence": a,
                "clause": clause[0] if clause else None,
                "answer_span": [offset, offset + len(ans)]
                if ans and offset >= 0
                else None,
                "currency": doc["currency"],
                "currency_source": "scope.documents.drafting.currency",
                "standard": doc["standard_code"],
                "trace_id": t["trace_id"] if t else None,
            }
            if g == "来源时效" and not re.search(
                r"规范|规程|文件|依据|标准|JTG|JGJ", ans
            ):
                records[n]["expected_skeleton_classes"] = [classes["要求"]]
                records[n]["direction_note"] = "仅产生内容题，未识别外标"
    return [records[n] for n in rt.ordered()], traces, attempts


def probes(ctx, seeds):
    for term in ("保护层", "脱空", "智能喷淋台车", "衬砌钢筋实测项目"):
        trace = v.trace(ctx, seeds, None, term)
        if trace["search_status"] == "not_in_seeds":
            trace.update(
                gap_classification="retrieval_gap",
                gap_detail="精确词全扫找回，沿指表边复核，未判定表内答案",
            )
            for i in trace["full_scan_ids"]:
                for j in ctx[3][i]["table_evidence_ids"]:
                    if not v.eligible(ctx[3][j]):
                        continue
                    a = ctx[2][j]
                    trace["hop2_expansion_edges"].append(
                        {
                            "from_evidence_id": i,
                            "to_evidence_id": j,
                            "edge_kind": "table_navigation",
                            "ref_canonical": None,
                        }
                    )
                    trace["hop2_hits"].append(
                        {
                            "evidence_id": j,
                            "unit_id": a["unit_id"],
                            "document_sha256": a["document_sha256"],
                            "score": int(term in a["quote"]),
                            "retrieval_channel": "full_scan",
                            "source_grade": ctx[3][j]["source_grade"],
                            "m7_purposes": ctx[5][a["document_sha256"]]["gate_reasons"],
                        }
                    )
        yield trace


if __name__ == "__main__":
    ctx, seeds = rt.inputs()
    result, traces, logs = inspect(ctx, seeds)
    v.save(OUT / "gap_probes.jsonl", list(probes(ctx, seeds)))
    for name, items in [
        ("all", result),
        ("business_review", result[:20]),
        ("two_hop_traces", traces),
    ]:
        v.save(OUT / (name + ".jsonl"), items)
    summary = {
        "sample": Counter(x["verdict"] for x in result[:20]),
        "all": Counter(x["verdict"] for x in result),
        "wall_seconds": v.read(OUT / "timing.json")["wall_seconds"],
        "total": costs(logs),
        "retry": costs([x for x in logs if x["attempt"] > 1]),
        "configs": ctx[0]["configs"],
        "release_blockers": ctx[0]["release_blockers"],
    }
    v.save(OUT / "summary.json", summary)
    print(v.pack(summary))
