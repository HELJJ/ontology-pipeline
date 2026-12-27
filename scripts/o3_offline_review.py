"""Offline diagnostic replay. No upstream inputs, generation, or historical writes."""

import json
import re
from collections import Counter

if __package__:
    from . import o3_retest as rt
else:
    import o3_retest as rt

v = rt.v1
OUT = rt.OUT.with_name("o3_offline_review")


def general_value(question, answer, quote):
    """Only a complete, unique value from the first explicit general clause."""
    first = re.split(r"[，。；,;]", quote, maxsplit=1)[0]
    first = re.sub(r"^\d+(?:\.\d+)*\s+", "", first)
    subject, marker, value = first.partition("一般为")
    if not marker or not subject or value.strip() != answer or quote.count(answer) != 1:
        return False
    return bool(
        re.fullmatch(re.escape(subject) + r"一般为(?:多少|多大)[?？]", question)
    )


def diagnose(raw, group, evidence):
    """Keep the pre-registered check intact. Review signals never grant credit."""
    errors = rt.check(raw, group, evidence)
    flags = []
    if "schema" in errors:
        return errors, flags
    q, answer = raw["question"].strip(), raw["answer"].strip()
    if group == "时效" and not re.search(
        r"(?:是否|是不是)(?:仍然|仍|还)?(?:为|是)?现行(?:有效|的)?(?:标准|文件|版本)?[?？]$|现行(?:有效)?(?:吗|么)[?？]$",
        q,
    ):
        errors.append("currency intent")
    if "unresolved branches" in errors and general_value(q, answer, evidence["quote"]):
        errors.remove("unresolved branches")
    if re.search(r"应无|不得有|不应有", q) and re.search(r"(?:^|、|，)无", answer):
        flags.append("negative list")
    if re.search(
        r"(?:如何|怎样)[一-鿿]{2,6}(?:和|与|及)[一-鿿]{2,6}[?？]$", q
    ) and re.search(r"[，；]", answer):
        flags.append("joint actions")
    return errors, flags


def lines(p):
    return [json.loads(x) for x in p.read_text("utf8").splitlines()]


def replay():
    plan = v.read(rt.PLAN)
    v.require(rt.fingerprint() == plan["v1"], "v1 drift")
    current = {x["n"]: x for x in lines(rt.OUT / "all.jsonl")}
    seeds = {n: x["evidence"] for n, x in current.items()}
    v.require(list(current) == plan["all"], "slot drift")
    old = {
        int(x["evidence"]["unit_id"][-3:]): x
        for x in lines(v.OUT / "expected_answers.jsonl")
    }
    old_sample = {
        int(x["evidence"]["unit_id"][-3:]) for x in lines(v.OUT / "sample.jsonl")
    }
    rejected = {x["raw"]["n"]: x["raw"] for x in lines(v.OUT / "rejected.jsonl")}
    attempts = {}
    rows = []
    for g, ns in v.GROUPS.items():
        h = v.key([v.URL, rt.request(g, seeds)])
        v.require(h == plan["requests"][g], "request drift")
        logs = v.read(rt.OUT / "calls" / (h + ".json"))
        v.require(
            all(
                x["request"] == h and x["group"] == g and x["attempt"] == i
                for i, x in enumerate(logs, 1)
            ),
            "attempt mismatch",
        )
        attempts[g] = {
            "hash": h,
            "state": rt.recovery_state(logs),
            "seconds": [x["seconds"] for x in logs],
        }
        prior = v.ask(g, seeds, None, v.OUT)
        for version, response in [("v1", prior[-1]), ("v2", logs[-1])]:
            if "content" in response:
                v.require(
                    json.loads(response["content"])["rows"] == response["rows"],
                    "content drift",
                )
            by_id = {x["n"]: x for x in response.get("rows", [])}
            v.require(
                len(by_id) == len(response.get("rows", [])) and set(by_id) <= set(ns),
                "duplicates or unknown",
            )
            for n in ns:
                a = seeds[n]
                v.require(
                    a["quote"] == a["source_text"][slice(*a["span"])]
                    and a["locator"]["block_path"],
                    "invalid cached evidence",
                )
                raw = by_id.get(n)
                if version == "v1":
                    if n in old:
                        x = old[n]
                        v.require(
                            a == x["evidence"]
                            and (raw["question"], raw["answer"])
                            == (x["question"], x["expected_answer"]),
                            "v1 mismatch",
                        )
                        reference = x["technical_review"] in (
                            "ok",
                            "expected_abstention",
                        )
                    else:
                        v.require(rejected.get(n) == raw, "v1 rejected mismatch")
                        reference = False
                else:
                    x = current[n]
                    v.require(
                        x["request"] == h and x["response_id"] == response.get("id"),
                        "lineage",
                    )
                    v.require(
                        (x["question"], x["expected_answer"], x["anchor"])
                        == tuple(
                            (raw or {}).get(k, "")
                            for k in ("question", "answer", "anchor")
                        ),
                        "v2 mismatch",
                    )
                    reference = x["verdict"] in ("usable", "abstain")
                result = {
                    "version": version,
                    "n": n,
                    "group": g,
                    "sample": n in (old_sample if version == "v1" else plan["sample"]),
                    "evidence_id": a["id"],
                    "reference": reference,
                    "raw": raw,
                }
                if raw:
                    baseline = rt.check(raw, g, a)
                    errors, flags = diagnose(raw, g, a)
                    result.update(before=baseline, after=errors, review=flags)
                rows.append(result)
    return rows, attempts


def metrics(rows):
    counts = Counter()
    for x in rows:
        counts["slots"] += 1
        if not x["raw"]:
            counts["empty"] += 1
            continue
        for stage in ["before", "after"]:
            label = "reject" if x[stage] else "pass"
            counts[stage + "_" + label] += 1
            if bool(x[stage]) == x["reference"]:
                counts[stage + "_false_" + label] += 1
        if x["review"]:
            counts["flagged"] += 1
        if not x["after"] and not x["review"]:
            counts["unflagged_pass"] += 1
            if not x["reference"]:
                counts["unflagged_vs_history"] += 1
    return dict(counts)


if __name__ == "__main__":
    results, attempts = replay()
    summary = {
        ver + scope: metrics(
            [
                x
                for x in results
                if x["version"] == ver and (scope == "_all" or x["sample"])
            ]
        )
        for ver in ["v1", "v2"]
        for scope in ["_all", "_sample"]
    }
    v.save(OUT / "comparison.jsonl", results)
    v.save(OUT / "summary.json", {"metrics": summary, "requests": attempts})
    print(v.pack(summary))
