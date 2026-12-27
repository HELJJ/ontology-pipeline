"""Source constraints and local readings, never review decisions."""

import re

PURPOSE = {
    "standard_local": "核心标准",
    "technical_guide": "指南待质检",
    "process_doc": "仅术语工序候选",
    "case_collection": "仅风险场景及CQ线索",
}


def grade(e):
    if e.fact_status == "process_source":
        return "terms_process_only"
    if e.fact_status == "case_pending_verification":
        return "risk_cq_only"
    return "core" if e.m7_status in {"WARNING", "PASS"} else "quality_pending"


WHEN = r"(?<![一-龥、])[一-龥、]{1,45}?(?<!及|同|临|暂|随|定|按|小)时(?=，)"
PROCESS = r"在[^，。；<>]{1,18}过程中"
LOCAL = re.compile(
    rf"(?:(?P<stage>{PROCESS})，)?(?P<when>{WHEN})，(?P<action>[^，。；<>]+)"
)


def readings(e):
    if e.fact_status != "normative_source" or e.table_context:
        return []
    result = []
    for m in LOCAL.finditer(e.quote):
        action = m["action"]
        modal = re.search("不得|不应|必须|不宜|宜|应|严禁", action)
        value = re.search(r"不得大于\s*(\d+(?:\.\d+)?)\s*([a-zA-Z/]+)", action)
        result.append(
            {
                "raw": m[0],
                "span": list(m.span()),
                "stage": m["stage"],
                "condition": m["when"],
                "condition_span": list(m.span("when")),
                "action": action,
                "action_span": list(m.span("action")),
                "modality": modal[0] if modal else None,
                "limit": ["≤", value[1], value[2]] if value else None,
                "section": list(e.section_path),
                "status": "local_scope_pending",
            }
        )
    if re.search(r"(机|仪|泵|设备|台车)$", e.section_path[-1]):
        for m in re.finditer(
            r"(?:^[-—]*|[，；]也?)可(?P<verb>焊接|切割|加工|输送|检测|测量)[^，。；]+",
            e.quote,
        ):
            result.append(
                {
                    "raw": m[0],
                    "span": list(m.span()),
                    "status": "equipment_capability",
                    "permission": False,
                }
            )
    for m in re.finditer(r"([^，；。—]+后)应，([^，；。]+)", e.quote):
        result.append(
            {
                "raw": m[0],
                "span": list(m.span()),
                "stage": m[1],
                "action": m[2],
                "interpretation": "应可能支配后续动作，原印标点及勘误待核",
                "status": "punctuation_pending",
            }
        )
    return result


def case_checks(records):
    """Separate cited propositions and flag later editions without judging authenticity."""
    dates = {}
    for e in records:
        if e.fact_status != "case_pending_verification":
            continue
        case = (e.document_sha256, e.section_path[0])
        if m := re.search(r"事故时间[：:]\s*(\d{4})年", e.quote):
            dates[case] = (int(m[1]), e.unit_id)
    for e in records:
        if e.fact_status != "case_pending_verification":
            continue
        case = (e.document_sha256, e.section_path[0])
        year, source = dates.get(case, (None, None))
        if not (m := re.search(r"《[^》]+》[^：:]*?第[\d.]+条[：:]", e.quote)):
            continue
        edition = re.search(r"[-—](\d{4})", m[0])
        yield {
            "unit_id": e.unit_id,
            "citation": m[0],
            "case_year": year,
            "date_unit": source,
            "currency_pending": bool(year and edition and int(edition[1]) > year),
            "checks": [
                {
                    "raw": part[0],
                    "span": list(part.span()),
                    "status": "version_item_text_pending",
                }
                for part in re.compile(r"[^；。]+").finditer(e.quote, m.end())
            ],
        }
