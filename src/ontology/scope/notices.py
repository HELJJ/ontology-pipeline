"""Read-only, occurrence-level leads for the trial review sheets."""

from collections import defaultdict

TABLE_REVIEW = "表结构待核"


def attach(records, routes, screen, bindings, modalities, references):
    grouped = defaultdict(list)
    evidence = {e.unit_id: e for e in records}

    def add(uid, category, span, reason, binding=""):
        e = evidence[uid]
        start, end = span
        if not 0 <= start < end <= len(e.quote):
            raise ValueError("notice outside evidence")
        locator = e.locator.block_path if e.parser == "mineru" else e.locator.self_ref
        context = e.quote[
            max(0, start - 12) : min(
                len(e.quote), max(start + 24, min(end + 12, start + 60))
            )
        ]
        message = f"{uid} {locator} [{start},{end}) {category} {reason} · {context}"
        if binding:
            message += " " + binding
        grouped[uid].append(
            {
                "unit_id": uid,
                "evidence_id": e.id,
                "locator": locator,
                "span": list(span),
                "category": category,
                "reason": reason,
                "binding_id": binding,
                "message": message,
            }
        )

    for m in modalities:
        if m["reading"] == "待审" or m["after_check"] != "一致":
            add(m["unit_id"], "强弱词待审", m["span"], m["reason"])
    for r in references:
        if r["status"] == "unknown":
            add(r["source_unit_id"], "引用待核", r["span"], r["reason"])
    for b in bindings:
        if b["review"]:
            add(b["unit_id"], "示例待核", b["span"], "、".join(b["review"]), b["id"])
    result = []
    for row, s in zip(routes, screen, strict=True):
        uid = row["unit_id"]
        if row["needs_review"]:
            add(uid, TABLE_REVIEW, (0, len(evidence[uid].quote)), "无表头标签或续表")
        for category, group in s["hits"].items():
            for m in group["matches"]:
                if m["handling"] == "review_context":
                    add(uid, "上下文待核", m["span"], category)
        leads = grouped[uid]
        row["review_notices"] = [n["message"] for n in leads]
        row["needs_review"] = bool(leads)
        result.extend(leads)
    return result
