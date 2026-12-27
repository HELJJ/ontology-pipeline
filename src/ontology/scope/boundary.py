from ..support.ir.base import fingerprint
from ..support.ir.config_store import Scope, encode

GUARANTEED = [
    "terms_definitions",
    "technical_requirements",
    "inspection_acceptance",
    "parameter_table",
]
EXCLUDED = ["front_matter", "normative_refs"]


def boundary(lite, brief, version):
    docs = []
    for k, t in lite.document_types.items():
        q = lite.parse_quality[k]
        risk = {
            "FAILED": "M7 未通过，空页与续表、章节边界须修复并复检",
            "UNCHECKED": "Word 未做 M5–M7，发布前须补检",
            "WARNING": "空页 1，v5 豁免见规格 §7.1",
        }.get(q.m7_status)
        docs.append(
            {
                "document_sha256": k,
                "filename": t.filename,
                "document_type": t.document_type,
                "standard_code": lite.versions_and_duplicates[k].standard_code,
                "currency": "unknown",
                "parser": q.parser,
                "result_sha256": q.result_sha256,
                "m7_status": q.m7_status,
                "release_eligibility": "formal_eligible"
                if q.m7_status in ("WARNING", "PASS")
                else "trial_only",
                "quality_risk_note": risk,
                "selection_reason": t.genre
                + "，指定四文档试跑，"
                + str(len(lite.sections_and_zones[k]))
                + " 个章节路径",
            }
        )
    return Scope.model_validate_json(
        encode(
            {
                "version": version,
                "review_status": "draft",
                "project_slug": "tunnel-secondary-lining",
                "o1_lite_digest": fingerprint(lite.model_dump(mode="json")),
                "created_at": lite.generated_at.isoformat(),
                "domain": {
                    "theme": brief["theme"],
                    "application": brief["application"],
                    "granularity": brief["granularity"],
                    "in_scope": [x["question"] for x in brief["questions"]],
                    "out_of_scope": [
                        "厂商型号实例",
                        "行政管理流程",
                        "案例做法泛化",
                        "参考文献",
                    ],
                    "fact_policy": {
                        "standard_clause_status": "normative_source",
                        "process_doc_status": "process_source",
                        "case_doc_status": "case_pending_verification",
                        "unknown_currency_action": "mark_unknown_no_assumption",
                    },
                },
                "section_policy": {
                    "excluded_zones": EXCLUDED,
                    "guaranteed_zones": GUARANTEED,
                    "exclude_title_patterns": [
                        "^目 *次$",
                        "^前 *言$",
                        "^参 *考 *文 *献$",
                    ],
                },
                "documents": {"drafting": docs, "holdout": [], "excluded": []},
            }
        )
    )


def select(scope, lite, records):
    if (
        fingerprint(lite.model_dump(mode="json")) != scope.o1_lite_digest
        or fingerprint([e.model_dump(mode="json") for e in records])
        != lite.corpus_digest
    ):
        raise ValueError("survey digest mismatch")
    drafting = {d.document_sha256 for d in scope.documents.drafting}
    if set(lite.document_types) != drafting or any(
        e.document_sha256 not in drafting for e in records
    ):
        raise ValueError("non-drafting evidence")
    by_unit = {}
    for k, sections in lite.sections_and_zones.items():
        for s in sections:
            reason = (
                "excluded"
                if set(s.zones) & set(scope.section_policy.excluded_zones)
                else "guaranteed"
                if set(s.zones) & set(scope.section_policy.guaranteed_zones)
                else "context"
            )
            for uid in s.unit_ids:
                if uid in by_unit:
                    raise ValueError("duplicate unit")
                by_unit[uid] = (k, s, reason)
    if set(by_unit) != {e.unit_id for e in records}:
        raise ValueError("incomplete survey")
    for e in records:
        k, s, reason = by_unit[e.unit_id]
        if k != e.document_sha256 or tuple(s.section_path) != e.section_path:
            raise ValueError("section mismatch")
        yield e, s, reason
