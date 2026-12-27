"""Four-source contextual cross-check. Never feeds the drafting rules."""

import re
from collections import Counter

BASELINE = r"必须|严禁|不得|不应|不宜|(?<![对相适供感响反])应(?:当)?(?!用|力|急|变|对)|宜|方可|可(?!分为|靠|能|控|少|传输性|热熔性|追溯|调式|调温|重复使用|有效提升|实现)"


def readings(text):
    """Literal census and reviewed word senses for this corpus, independent of MODAL."""
    for i, char in enumerate(text):
        pair = text[max(0, i - 1) : i + 1]
        tail = text[i : i + 16]
        if char == "应":
            if pair in {"对应", "相应", "适应", "供应", "感应", "反应", "响应"}:
                yield i, None, "词内", pair
            elif tail.startswith(("应用最广泛", "应力释放", "应急处置")):
                yield i, None, "词内", tail[:4]
            elif pair == "不应":
                yield i, pair, "否定", "不与应合计一次"
            elif tail.startswith("应当"):
                yield i, "应当", "复合", "应当合计一次"
            elif tail.startswith(("应，", "应。", "应；")):
                yield i, char, "待审", "谓语前标点异常，保留信号"
            elif tail.startswith(("应对", "应用")):
                yield (
                    i,
                    char,
                    "单用",
                    "对称修饰动作"
                    if tail.startswith("应对称")
                    else "介词引出对象或材料，后接动作",
                )
            else:
                yield i, char, "单用", "应支配谓语"
        elif char == "宜":
            if pair == "适宜" or text[max(0, i - 3) : i + 1] == "因地制宜":
                yield i, None, "词内", "适宜" if pair == "适宜" else "因地制宜"
            elif pair == "不宜":
                yield i, pair, "否定", "不宜合计一次"
            else:
                yield i, char, "单用", "建议"
        elif char == "可":
            word = next(
                (
                    w
                    for w in (
                        "可能会",
                        "可靠",
                        "可控制温度",
                        "可控因素",
                        "可分为",
                        "可少的条款",
                        "可传输性",
                        "可热熔性",
                        "可追溯",
                        "可调式",
                        "可调温",
                        "可重复使用",
                        "可有效提升",
                        "可实现两种",
                    )
                    if tail.startswith(w)
                ),
                None,
            )
            if pair == "方可":
                yield i, pair, "复合", "条件许可"
            elif word:
                yield i, None, "词内", word
            elif tail.startswith("可焊接"):
                yield i, char, "待审", "能力或许可，保留信号"
            else:
                yield i, char, "单用", "许可候选"
        elif tail.startswith("不得不"):
            yield i, None, "词内", "不得不表示被迫"
        elif tail.startswith(("必须", "严禁", "不得", "禁止")):
            yield (
                i,
                tail[:2],
                "否定" if tail.startswith("不得") else "复合",
                "完整强度词",
            )


def compare(text, pattern, anchors):
    result = {}
    for m in re.finditer(pattern, text):
        # Align negated and compound forms on their literal audit character.
        pos = m.start() + int(m[0] in {"不应", "不宜", "方可"})
        if pos not in anchors or pos in result:
            raise ValueError("unaccounted modality match")
        result[pos] = m[0]
    return result


def verdict(expected, actual):
    if expected == actual:
        return "一致"
    if not expected:
        return "误计"
    return "错词" if actual else "漏计"


def audit_modalities(records, screen, lite, pattern):
    details = []
    observed = Counter()
    for e, row in zip(records, screen, strict=True):
        text = e.quote
        from .usage import readings as local

        scopes = local(e)
        checks = list(readings(text))
        anchors = {c[0] for c in checks}
        before = compare(text, BASELINE, anchors)
        now = compare(text, pattern, anchors)
        if list(now.values()) != row["modality_signals"] or row["evidence_id"] != e.id:
            raise ValueError("screening signals diverged")
        for i, expected, kind, why in checks:
            for scope in scopes:
                if scope["span"][0] <= i < scope["span"][1]:
                    if scope["status"] == "equipment_capability" and text[i] == "可":
                        kind, why = "待审", "设备能力，不能推导施工或回用许可"
                    if scope["status"] == "punctuation_pending" and text[i] == "应":
                        why = scope["interpretation"]
            old, new = before.get(i), now.get(i)
            if new:
                observed[e.document_sha256, new, e.unit_id] += 1
            details.append(
                {
                    "unit_id": e.unit_id,
                    "evidence_id": e.id,
                    "document": e.document_sha256,
                    "section": e.section_path,
                    "locator": e.locator.model_dump(mode="json"),
                    "fact_status": e.fact_status,
                    "selection": row["selection"],
                    "anchor": text[i],
                    "span": [i, i + 1],
                    "context": text[max(0, i - 20) : i]
                    + "【"
                    + text[i]
                    + "】"
                    + text[i + 1 : i + 21],
                    "reading": kind,
                    "reason": why,
                    "expected": expected,
                    "before": old,
                    "after": new,
                    "before_check": verdict(expected, old),
                    "after_check": verdict(expected, new),
                }
            )
    exported = Counter(
        (doc, token, uid)
        for doc, g in lite.condition_exception_signals.items()
        for token, units in g["modality"].items()
        for uid in units
    )
    if observed != exported:
        raise ValueError("Lite modality signals diverged")

    def counts(group):
        return dict(
            anchors=len(group),
            units=len({r["unit_id"] for r in group}),
            **{
                k: dict(Counter(r[k] or "排除" for r in group))
                for k in (
                    "reading",
                    "expected",
                    "before",
                    "after",
                    "before_check",
                    "after_check",
                )
            },
        )

    ying = [r for r in details if r["anchor"] == "应"]
    return details, {
        "units": len(records),
        "baseline": "ab53957",
        "overall": counts(details),
        "ying": counts(ying),
        "ying_by_document": {
            doc: counts([r for r in ying if r["document"] == doc])
            for doc in lite.condition_exception_signals
        },
        "changes": [
            (r["unit_id"], r["span"], r["before"], r["after"])
            for r in details
            if r["before"] != r["after"]
        ],
        "pending": [
            (r["unit_id"], r["span"], r["reason"])
            for r in details
            if r["reading"] == "待审" or r["after_check"] != "一致"
        ],
    }
