"""Offline SAMOD 5-CQ selection and 5-dimension evidence verification from Round 4 usable CQs.

Strictly offline: zero LLM/network calls, zero prompt/rule edits, zero modification to
o3_trial_v1/v2/v3/v3_rerun/v4 or upstream snapshots, zero blind-test CQs. Preserves the
Round 4 batch gate conclusion (13/20 < 16/20) intact.
"""

import re
from pathlib import Path

from scripts import o3_candidate as v31
from scripts import o3_candidate_v4 as v4
from scripts import o3_offline_review as review
from scripts import o3_round3 as r3
from scripts import o3_round3_rerun as rr
from scripts import o3_round4 as r4

v = v4.v
rt = v4.rt
OUT = rt.OUT.with_name("o3_samod_5cq")

STRICT_PROHIB_RE = re.compile(r"严禁|不得|不应|不宜|禁止")
NEG_PREVENT_RE = re.compile(r"严禁|不得|不应|不宜|禁止|防止|无")
UNIT_RE = re.compile(r"(?:mm|cm|m|%|％|MPa)")

# 5 representative CQs selected strictly from Round 4's 24 real usable CQs.
# Slot 5 explicitly records strict prohibition absence (0/24) and uses mandatory risk
# prevention (A057, 应防止) as the nearest normative substitute (A054 应无 as #1 alternative).
SELECTION = [
    {
        "slot": 1,
        "n": 112,
        "target_category": "数值限值",
        "coverage_status": "direct",
        "selection_rationale": "单一明确上限数值限值（2.2 m 以内），含比较符“以内”、单位“m”、情态词“宜”与单义主对象，无多分支歧义。",
        "o4_query_expectations": [
            "建模实体：软管口与浇筑面垂直距离（VerticalDistanceConstraint）关联混凝土浇筑工序与防水板保护目的",
            "建模定量属性：比较符 <=（以内）、数值 2.2、单位 m、规范强度 宜（recommended）",
            "查询验证：按对象与参数查询返回上限 2.2 m（<=），可追溯至 DB61/T 1770—2023 §7.2.9 p12 b12 原文偏移 [17,41)",
        ],
    },
    {
        "slot": 2,
        "n": 111,
        "target_category": "材料",
        "coverage_status": "direct",
        "selection_rationale": "二衬拱墙混凝土核心配合比材料条款，同时覆盖掺和料（硅粉等）与外加剂（减水剂等）两类材料组成及“同时加入”关系。",
        "o4_query_expectations": [
            "建模实体：拱墙混凝土配合比设计 -> 掺和料（硅粉等）与外加剂（减水剂等）",
            "建模关系与情态：同时加入（co-addition / requiresMaterialCategory）、规范强度 宜（recommended）",
            "查询验证：查询拱墙混凝土配合比设计宜加入材料，返回两类材料清单且不遗漏任一类",
        ],
    },
    {
        "slot": 3,
        "n": 45,
        "target_category": "设备",
        "coverage_status": "direct",
        "selection_rationale": "锁定样本内主设备条款，涵盖二衬核心施工装备（整体衬砌台车）及两项关键功能属性（全液压自动行走、满足分仓布料）。",
        "o4_query_expectations": [
            "建模实体：二次衬砌混凝土施工（工序）-> 整体衬砌台车（设备）-> 功能特征（全液压自动行走、满足分仓布料）",
            "建模情态：宜采用（recommendedEquipment）",
            "查询验证：查询二次衬砌混凝土施工宜采用设备及其功能要求，准确返回整体衬砌台车及两项能力属性",
        ],
    },
    {
        "slot": 4,
        "n": 101,
        "target_category": "多条件工况",
        "coverage_status": "partial_general_branch",
        "selection_rationale": "24 题中唯一含“一般工况 vs 特殊工况（黄土隧道及平曲线半径小于 1200 m）”显式分支的锁定样本条款；本 CQ 聚焦一般工况并严格隔离特殊工况边界。",
        "o4_query_expectations": [
            "建模实体：拱墙衬砌模板台车长度 + 适用工况节点（一般工况 GeneralCondition，与特殊工况边界隔离）",
            "建模范围值：下限 9 m、上限 12 m、单位 m（range 9–12 m），无额外强情态词",
            "查询验证：限定“一般工况”查询返回 9 m～12 m；不得将一般值误用于黄土隧道或平曲线半径 <1200 m 特殊工况（特殊分支“及”字逻辑待业务裁定）",
        ],
    },
    {
        "slot": 5,
        "n": 57,
        "target_category": "禁止类（缺类，强制性风险防范约束替代）",
        "coverage_status": "substitute_missing_strict_prohibition",
        "selection_rationale": "24 道可用题中严格禁止类（严禁/不得/不应/禁止）为 0 题（31 输入无“严禁/禁止”，仅 A077“不得”与 A101“不应”位于单事实/一般工况规则排除的次分句）；不硬凑，以锁定样本中强制性施工防范约束 A057（应防止划伤、刺破、烧伤防水板）替代，并以 A054（应无缺陷状态）作为第一备选。",
        "o4_query_expectations": [
            "建模实体：钢筋安装过程（施工阶段）+ 风险防范约束（应防止）+ 三类损害行为（划伤、刺破、烧伤）+ 受保护构件（防水板）",
            "建模情态与极性：规范强度 应（mandatory）、负面防范极性（mustPrevent / 防止损害）",
            "查询验证：按施工阶段（钢筋安装过程）与受保护对象（防水板）查询强制防范风险，返回三项损害清单且保留“应”强度；后续扩样时需补采含“严禁/不得”的独立禁止条文",
        ],
    },
]


def all_five_history_snapshot() -> dict[str, str]:
    """Digest all 5 historical run folders (v1, v2, v3, v3_rerun, v4) to enforce immutability."""
    return {
        folder.name: v.key(
            {
                p.relative_to(folder).as_posix(): v.digest(p.read_bytes())
                for p in sorted(folder.rglob("*"))
                if p.is_file()
            }
        )
        for folder in (v.OUT, rt.OUT, r3.OUT, rr.OUT, r4.OUT)
    }


def inventory_24_usable(v4_all: list[dict], xs: dict[int, dict]) -> dict:
    """Scan all 24 usable Round 4 CQs to prove exact category availability and gaps."""
    usable = [r for r in v4_all if r["verdict"] == "usable"]
    v.require(len(usable) == 24, f"expected 24 usable CQs, got {len(usable)}")

    strict_in_qa = []
    strict_in_quote_only = []
    mandatory_neg_prev = []
    neutral_prev = []
    multi_cond = []

    for r in usable:
        n = r["n"]
        quote = xs[n]["evidence"]["quote"]
        qa = r["question"] + " " + (r["quote_answer"] or "")
        if STRICT_PROHIB_RE.search(qa):
            strict_in_qa.append(n)
        elif STRICT_PROHIB_RE.search(quote):
            strict_in_quote_only.append(
                {"n": n, "clause": r["clause"], "hits": STRICT_PROHIB_RE.findall(quote)}
            )
        if re.search(r"应防止|应无", qa):
            mandatory_neg_prev.append(n)
        elif "防止" in qa:
            neutral_prev.append(n)
        if "一般" in quote and re.search(v31.MARKS["exception"], quote):
            multi_cond.append(n)

    return {
        "total_usable": len(usable),
        "sample_usable": sum(r["sample"] for r in usable),
        "non_sample_usable": sum(not r["sample"] for r in usable),
        "by_group": {
            g: [r["n"] for r in usable if r["group"] == g]
            for g in v.GROUPS
            if any(r["group"] == g for r in usable)
        },
        "numeric_limit": [r["n"] for r in usable if r["group"] == "条件限值"],
        "material": [r["n"] for r in usable if r["group"] == "材料"],
        "equipment": [r["n"] for r in usable if r["group"] == "设备"],
        "multi_condition_clause": multi_cond,
        "strict_prohibition_in_qa": strict_in_qa,
        "strict_prohibition_in_unasked_subclause": strict_in_quote_only,
        "mandatory_negative_or_preventive_in_qa": mandatory_neg_prev,
        "neutral_preventive_in_qa": neutral_prev,
    }


def verify_one(
    spec: dict,
    row: dict,
    x: dict,
    reg: dict,
    ans: dict,
    trace: dict | None,
) -> dict:
    """Execute 5-dimension offline programmatic verification on one selected CQ."""
    ev = x["evidence"]
    quote = ev["quote"]
    src_text = ev["source_text"]
    loc = ev["locator"]
    meta = v4.annotate(x)

    # 1) Physical evidence location & span consistency
    ev_quote_ok = quote == src_text[slice(*ev["span"])]
    q_span = row["quote_span"]
    src_span = row["source_span"]
    q_span_ok = bool(q_span) and quote[slice(*q_span)] == row["quote_answer"]
    src_span_ok = bool(src_span) and src_text[slice(*src_span)] == row["quote_answer"]
    disp_ok = bool(row["display_answer"]) and row["display_answer"] in quote
    bbox_ok = isinstance(loc.get("bbox"), list) and len(loc["bbox"]) == 4
    trace_ok = trace is not None and trace["gap_classification"] == "no_gap"
    evidence_check = {
        "passed": all(
            [
                ev_quote_ok,
                q_span_ok,
                src_span_ok,
                disp_ok,
                bbox_ok,
                loc.get("physical_page", 0) > 1,
                bool(loc.get("block_path")),
                trace_ok,
            ]
        ),
        "standard_code": ans["standard_code"],
        "document_sha256": ev["document_sha256"],
        "evidence_id": ev["id"],
        "unit_id": ev["unit_id"],
        "section_path": ev["section_path"],
        "clause": row["clause"],
        "physical_page": loc["physical_page"],
        "block_path": loc["block_path"],
        "bbox": loc["bbox"],
        "evidence_span": ev["span"],
        "quote_span": q_span,
        "source_span": src_span,
        "quote_matches_source_text": ev_quote_ok,
        "answer_matches_quote_span": q_span_ok,
        "answer_matches_source_span": src_span_ok,
        "display_is_verbatim": disp_ok,
        "two_hop_trace_id": trace["trace_id"] if trace else None,
        "two_hop_no_gap": trace_ok,
    }

    # 2) Verbatim Q/Quote/A check via o3_candidate_v4.check()
    raw = {
        "n": row["n"],
        "target": row["target"],
        "question": row["question"],
        "anchor": row["anchor"],
        "answer": row["raw_answer"],
    }
    recheck = v4.check(raw, x)
    verbatim_check = {
        "passed": (
            not recheck["errors"]
            and row["anchor"] in row["question"]
            and row["anchor"] in quote
            and row["quote_answer"] == row["raw_answer"]
            and recheck["quote_answer"] == row["quote_answer"]
            and recheck["display_answer"] == row["display_answer"]
        ),
        "v4_auto_errors": recheck["errors"],
        "anchor_in_q_and_quote": row["anchor"] in row["question"]
        and row["anchor"] in quote,
        "manual_review_note": row["technical_note"],
    }

    # 3) Applicability scope & operating conditions
    allowed_clause = meta["允许分句"]
    q_text = row["question"]
    a_text = row["quote_answer"]
    has_general_in_clause = "一般" in allowed_clause
    general_ok = (not has_general_in_clause or "一般" in q_text) and (
        has_general_in_clause or "一般" not in q_text
    )
    no_exception_leak = not any(
        exc in q_text or exc in a_text for exc in meta["禁止特例"]
    )
    stages_preserved = all(st in q_text for st in meta["必含阶段"])
    scope_check = {
        "passed": general_ok and no_exception_leak and stages_preserved,
        "allowed_clause": allowed_clause,
        "required_stages": meta["必含阶段"],
        "stages_preserved_in_q": stages_preserved,
        "has_general_condition": has_general_in_clause,
        "general_condition_symmetric_ok": general_ok,
        "excluded_exception_markers": meta["禁止特例"],
        "no_exception_leak": no_exception_leak,
    }

    # 4) Numeric value, unit, and comparator
    clause_vals = re.findall(v31.VALUE, allowed_clause)
    ans_vals = re.findall(v31.VALUE, a_text)
    clause_units = sorted(set(UNIT_RE.findall(allowed_clause)))
    ans_units = sorted(set(UNIT_RE.findall(a_text)))
    clause_comps = sorted(v31.extract_comparators(allowed_clause))
    qa_comps = sorted(v31.extract_comparators(q_text) | v31.extract_comparators(a_text))
    q_has_digits = bool(re.search(r"\d", q_text))
    if row["group"] == "条件限值":
        num_passed = (
            len(clause_vals) == 1
            and ans_vals == clause_vals
            and ans_units == clause_units
            and set(clause_comps) <= set(qa_comps)
            and not q_has_digits
        )
    else:
        num_passed = not clause_vals and not q_has_digits
    numeric_check = {
        "passed": num_passed,
        "is_numeric_group": row["group"] == "条件限值",
        "clause_values": clause_vals,
        "answer_values": ans_vals,
        "clause_units": clause_units,
        "answer_units": ans_units,
        "clause_comparators": clause_comps,
        "qa_comparators": qa_comps,
        "question_has_digits": q_has_digits,
    }

    # 5) Negation & modality fidelity
    clause_modals = sorted(set(meta["语气"]))
    q_modals = sorted(set(re.findall(v31.MODAL, q_text)))
    a_modals = sorted(set(re.findall(v31.MODAL, a_text)))
    qa_modals = set(q_modals) | set(a_modals)
    no_added_modal = not (set(q_modals) - set(clause_modals))
    no_dropped_modal = (not clause_modals) or bool(set(clause_modals) & qa_modals)
    clause_neg = NEG_PREVENT_RE.findall(allowed_clause)
    qa_neg = NEG_PREVENT_RE.findall(q_text + " " + a_text)
    neg_preserved = all(tok in qa_neg for tok in set(clause_neg))
    modality_check = {
        "passed": no_added_modal and no_dropped_modal and neg_preserved,
        "clause_modals": clause_modals,
        "question_modals": q_modals,
        "answer_modals": a_modals,
        "no_added_modal": no_added_modal,
        "no_dropped_modal": no_dropped_modal,
        "clause_neg_or_prevent": clause_neg,
        "qa_neg_or_prevent": qa_neg,
        "neg_or_prevent_preserved": neg_preserved,
    }

    all_passed = all(
        c["passed"]
        for c in (
            evidence_check,
            verbatim_check,
            scope_check,
            numeric_check,
            modality_check,
        )
    )
    return {
        "slot": spec["slot"],
        "n": row["n"],
        "cq_id": row["cq_id"],
        "sample_in_locked_20": row["sample"],
        "group": row["group"],
        "answer_type": reg["answer_type"],
        "target_category": spec["target_category"],
        "coverage_status": spec["coverage_status"],
        "selection_rationale": spec["selection_rationale"],
        "question": row["question"],
        "quote": quote,
        "quote_answer": row["quote_answer"],
        "display_answer": row["display_answer"],
        "anchor": row["anchor"],
        "all_checks_passed": all_passed,
        "checks": {
            "evidence_and_span": evidence_check,
            "verbatim_alignment": verbatim_check,
            "scope_and_condition": scope_check,
            "numeric_unit_comparator": numeric_check,
            "negation_and_modality": modality_check,
        },
        "o4_query_expectations": spec["o4_query_expectations"],
    }


def run_verification(out_dir: Path = OUT) -> dict:
    """Run complete offline verification for the 5 SAMOD CQs without mutating history."""
    before_hist = all_five_history_snapshot()
    v4_summary = v.read(r4.OUT / "summary.json")
    v.require(
        v4_summary["sample_verdicts"] == {"usable": 13, "abstain": 1, "reject": 6}
        and v4_summary["meets_threshold"] is False
        and v4_summary["threshold"] == 16,
        "Round 4 batch-gate baseline drifted",
    )

    xs = v31.load_cached_inputs()
    v4_all = review.lines(r4.OUT / "all.jsonl")
    by_n = {r["n"]: r for r in v4_all}
    reg_by_id = {x["cq_id"]: x for x in review.lines(r4.OUT / "cq_registry.jsonl")}
    ans_by_id = {x["cq_id"]: x for x in review.lines(r4.OUT / "expected_answers.jsonl")}
    tr_by_id = {x["trace_id"]: x for x in review.lines(r4.OUT / "two_hop_traces.jsonl")}

    inv = inventory_24_usable(v4_all, xs)
    selected_ns = [s["n"] for s in SELECTION]
    v.require(
        len(selected_ns) == len(set(selected_ns)) == 5, "must select 5 unique CQs"
    )

    verified = []
    for spec in SELECTION:
        n = spec["n"]
        row = by_n[n]
        v.require(row["verdict"] == "usable", f"A{n:03d} is not usable in Round 4")
        reg = reg_by_id[row["cq_id"]]
        ans = ans_by_id[row["cq_id"]]
        v.require(
            reg["eval_partition"] == "dev_check"
            and reg["source_type"] == "llm_extracted"
            and reg["source_grade_ceiling"] == "core"
            and ans["standard_code"] == "DB61/T 1770—2023",
            f"A{n:03d} provenance/blind-set guard failed",
        )
        tr = tr_by_id.get(row["trace_id"])
        item = verify_one(spec, row, xs[n], reg, ans, tr)
        v.require(item["all_checks_passed"], f"verification failed on A{n:03d}")
        verified.append(item)

    excluded = [
        {
            "n": r["n"],
            "cq_id": r["cq_id"],
            "group": r["group"],
            "clause": r["clause"],
            "sample": r["sample"],
            "question": r["question"],
        }
        for r in v4_all
        if r["verdict"] == "usable" and r["n"] not in set(selected_ns)
    ]

    v.require(
        all_five_history_snapshot() == before_hist,
        "historical cache modified during SAMOD verification",
    )

    summary = {
        "source_round": "o3_trial_v4",
        "source_version": v4_summary["version"],
        "source_plan_key": v4_summary["plan_key"],
        "batch_gate_retained": {
            "locked_20_usable": 13,
            "locked_20_abstain": 1,
            "locked_20_reject": 6,
            "threshold": 16,
            "meets_batch_threshold": False,
        },
        "blind_test_used": False,
        "o4_started": False,
        "history_verified": before_hist,
        "inventory_24_usable": inv,
        "selected_count": len(verified),
        "all_5_checks_passed": all(x["all_checks_passed"] for x in verified),
        "selected_summary": [
            {
                "slot": x["slot"],
                "n": x["n"],
                "cq_id": x["cq_id"],
                "target_category": x["target_category"],
                "coverage_status": x["coverage_status"],
                "sample_in_locked_20": x["sample_in_locked_20"],
                "all_checks_passed": x["all_checks_passed"],
            }
            for x in verified
        ],
        "excluded_usable_count": len(excluded),
    }

    out_dir = Path(out_dir)
    v.save(out_dir / "verified_5cq.json", verified)
    v.save(out_dir / "excluded_19_usable.json", excluded)
    v.save(out_dir / "summary.json", summary)
    return summary


if __name__ == "__main__":
    res = run_verification(OUT)
    print(v.pack(res))
