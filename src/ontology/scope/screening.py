"""Exhaustive unit traversal, intentionally non-exhaustive risk vocabulary."""

import re
from collections import Counter, defaultdict

from .o1_lite_contract import MODAL, SIGNALS
from .rules_drafter import table_navigation

# Wider than the examples grammar. Report both matches and unmatched review leads.
CHECKS = {
    "permission": r"方可|才可|才能|后允许|后可",
    "location": r"轮廓线|边界线|位置|部位|处(?=应|宜|必须|设置|出浆|压力|安装|检测|检查)",
    "lexical_ying": r"[相对适供感响反]应",
    "lexical_ke": r"可(?:分为|靠|能|控|少|传输性|热熔性|追溯|调式|调温|重复使用|有效提升|实现)",
    "when": r"当[^，。；<>]{1,50}?时",
    "table_link": r"见表\s*[A-Z]?\d+(?:\.\d+)*",
    "figure_link": r"见图\s*\d+",
    "intro": r"[^，；。<>：:\n]{1,60}[:：](?=\s*$)",
    "signed_limit": r"(?:超过|大于|小于|[≥≤])\s*±",
    "method_separator": r"(?<=>)[^<>]+[:：][^<>]+(?=<)",
    "inspection_table": r"检查频率|检验频率|检测频率",
}


def screening(records, routes, bindings, trace):
    by_id = {b["id"]: b for b in bindings}
    equipment = defaultdict(list)
    for t in trace:
        if t.get("label") in ("适用设备", "使用设备"):
            equipment[t["unit_id"]].extend(t["range_anchors"])
    for e, row in zip(records, routes, strict=True):
        if e.id != row["evidence_id"]:
            raise ValueError("screening order mismatch")
        examples = [by_id[k] for k in row["binding_ids"]]
        hits = {}
        for category, pattern in CHECKS.items():
            matches = list(re.finditer(pattern, e.quote))
            if not matches:
                continue
            handling = "review_context"
            if category == "permission" and any(
                b["polarity"] == "conditional_permission" for b in examples
            ):
                handling = "permission_separated"
            elif category == "location" and any(b.get("location") for b in examples):
                handling = "location_separated"
            elif category.startswith("lexical_"):
                handling = "lexical_exclusion"
            elif category == "when":
                handling = (
                    "condition_retained"
                    if any(
                        m[0] in re.findall(SIGNALS["condition"], e.quote)
                        for m in matches
                    )
                    else "lexical_exclusion"
                )
            elif category == "table_link":
                handling = (
                    "navigation" if table_navigation(e.quote) else "retain_clause"
                )
            elif category == "figure_link" and row["statement_status"] == "none":
                handling = "no_statement"
            elif category == "intro" and row["statement_status"] == "none":
                handling = "heading_or_lead"
            elif category == "signed_limit" and any(
                "ambiguous_signed_limit" in b["review"] for b in examples
            ):
                handling = "numeric_comparison_withheld"
            elif category == "method_separator" and any(
                "ambiguous_method_separator" in b["review"] for b in examples
            ):
                handling = "method_pending"
            elif category == "inspection_table" and any(
                b["inspection"] for b in examples
            ):
                handling = "plans_exported"
            if row["selection"] == "excluded":
                handling = "excluded_source"
            elif e.fact_status != "normative_source" and handling == "review_context":
                handling = "source_context_only"

            def occurrence(m, category=category, handling=handling, examples=examples):
                decision = handling
                if (
                    category == "location"
                    and handling == "location_separated"
                    and not any(
                        b.get("location")
                        and b["span"][0] <= m.start()
                        and m.end() <= b["span"][1]
                        and m[0] in b["location"]
                        for b in examples
                    )
                ):
                    decision = "review_context"
                return {"span": list(m.span()), "raw": m[0], "handling": decision}

            hits[category] = {
                "handling": handling,
                "matches": [occurrence(m) for m in matches],
            }
        yield {
            "unit_id": e.unit_id,
            "evidence_id": e.id,
            "selection": row["selection"],
            "statement_status": row["statement_status"],
            "hits": hits,
            "modality_signals": [m[0] for m in re.finditer(MODAL, e.quote)],
            "equipment_endpoints": equipment[e.unit_id],
            "stage_signals": re.findall(SIGNALS["stage"], e.quote),
            "condition_signals": re.findall(SIGNALS["condition"], e.quote),
            "binding_ids": row["binding_ids"],
            "review": sorted({flag for b in examples for flag in b["review"]})
            + row.get("review_notices", []),
        }


def summarize(screen):
    summary = {}
    for key, pattern in CHECKS.items():
        groups = [r["hits"][key] for r in screen if key in r["hits"]]
        summary[key] = {
            "pattern": pattern,
            "units": len(groups),
            "matches": sum(len(g["matches"]) for g in groups),
            "handling": dict(Counter(g["handling"] for g in groups)),
            "occurrence_handling": dict(
                Counter(m["handling"] for g in groups for m in g["matches"])
            ),
        }
    return {
        "units": len(screen),
        "units_with_hits": sum(bool(s["hits"]) for s in screen),
        "checks": summary,
        "equipment_endpoint_occurrences": sum(
            len(s["equipment_endpoints"]) for s in screen
        ),
    }
