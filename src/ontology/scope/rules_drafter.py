import re

from ..support.ir.config_store import ExtractionRules, encode
from .o1_lite_contract import MODAL

# O2 §5.3
POLICY = {
    "routing_order": [
        "R3_table",
        "R1_terminology",
        "R2_normative_clause",
        "R4_open_fallback",
    ],
    "allow_multi_match": [["R1_terminology", "R2_normative_clause"]],
    "rules": [
        {
            "id": "R1_terminology",
            "category": "terminology",
            "enabled": True,
            "match": {
                "document_types": [
                    "standard_gb",
                    "standard_industry",
                    "standard_local",
                    "standard_enterprise",
                    "technical_guide",
                ],
                "zones": ["terms_definitions"],
                "fallback_regex_in_body": ["是指", "以下简称"],
            },
            "target_statement_type": "general",
            "target_kind": "definition",
            "prompt_template_version": "o1_deep_term_v1",
            "validation": {"require_exact_quote": True, "require_label_in_quote": True},
        },
        {
            "id": "R2_normative_clause",
            "category": "normative_clause",
            "enabled": True,
            "match": {
                "document_types": [
                    "standard_gb",
                    "standard_industry",
                    "standard_local",
                    "standard_enterprise",
                    "technical_guide",
                ],
                "zones": ["technical_requirements", "inspection_acceptance"],
                "unit_kinds": ["paragraph", "clause", "list"],
                "modality_signals_preferred": True,
            },
            "target_statement_type": "requirement",
            "required_slots": ["subject", "comparator", "modality", "evidence_ids"],
            "atomic_split_multi_params": True,
            "prompt_template_version": "o1_deep_req_clause_v1",
            "validation": {
                "require_exact_quote": True,
                "require_numbers_in_quote": True,
                "require_modality_raw_in_quote": True,
            },
        },
        {
            "id": "R3_table",
            "category": "parameter_or_inspection_table",
            "enabled": True,
            "match": {
                "document_types": [
                    "standard_gb",
                    "standard_industry",
                    "standard_local",
                    "standard_enterprise",
                    "technical_guide",
                ],
                "unit_kinds": ["table"],
                "exclude_zones": ["front_matter", "normative_refs"],
            },
            "preprocessing": {
                "retain_full_header_band": True,
                "attach_trailing_table_notes": True,
                "link_continued_tables": True,
                "flag_no_th_only_td_as_needs_review": True,
            },
            "target_statement_type": "requirement",
            "atomic_split_per_parameter_cell": True,
            "prompt_template_version": "o1_deep_table_v1",
            "validation": {
                "require_exact_quote": True,
                "require_numbers_in_quote": True,
            },
        },
        {
            "id": "R4_open_fallback",
            "category": "open_fallback",
            "enabled": True,
            "match": {"catch_all_in_scope": True},
            "target_statement_type": "general",
            "target_kind": "open_statement",
            "prompt_template_version": "o1_deep_open_v1",
            "fact_status_by_doc_type": {
                "case_collection": "case_pending_verification",
                "process_doc": "process_source",
                "default": "reference_only",
            },
            "grounding_policy": {
                "on_unmatched_skeleton": "send_to_unclassified_backlog"
            },
            "validation": {"require_exact_quote": True},
        },
    ],
}


def draft_rules(sk, lite):
    from copy import deepcopy

    policy = deepcopy(POLICY)
    term, clause, table, _fallback = policy["rules"]
    clause["match"]["modality_signals"] = sorted(
        {
            signal
            for doc in lite.condition_exception_signals.values()
            for signal in doc["modality"]
        }
    )
    clause["match"]["mixed_definition_pattern"] = MODAL
    clause["match"]["preserve_slots"] = [
        "subject",
        "parameter_or_action",
        "comparator",
        "value",
        "unit",
        "condition",
        "modality",
        "exception",
        "evidence_ids",
        "inspection_method",
        "inspection_frequency",
        "clause_no",
        "location",
        "objects",
        "prerequisite",
    ]
    for r in (clause, table):
        r["required_slots"] = [
            "subject",
            "parameter_or_action",
            "condition",
            "exception",
            "polarity",
            "raw",
            "comparator",
            "modality",
            "value",
            "unit",
            "inspection",
            "evidence_ids",
            "branch",
            "span",
        ]
        r["match"].update(
            conditional_permission="separate_from_preceding_obligation",
            location="never_infer_equipment_from_location",
        )
        r["atomic_split_multi_params"] = True
        r["match"].update(
            scope="inherit_document_scope_and_exclusions",
            identity="source_version/unit/row/cell/item/branch/span",
            missing_modality="null_and_review",
            action_comparator="nullable",
            inspection="stage/method/alternatives/frequency/lane",
            condition_logic="retain_raw_and_special_priority",
        )
    table["required_slots"] += ["row", "column", "item"]
    table["match"].update(
        reference_appendix="reference_only",
        exclude_serial_and_sampling_from_limits=True,
        ambiguous_signed_limit="raw_only_pending_review",
        location_only_frequency="preserve_locations_leave_frequency_unknown",
    )
    clause["match"].update(alias_list="attach_adjacent_same_section_items")
    _fallback["match"].update(
        title="no_statement",
        table_navigation="link_same_document_caption_without_statement",
        list_intro="preserve_subheadings_and_child_evidence",
        case_partition="document_and_case_heading",
        scope="document_metadata",
    )
    table["preprocessing"].update(
        expand_rowspan=True,
        split_items_before_conditions=True,
        inherit_intro_stage=True,
        bind_methods_per_row=True,
        keep_joint_criteria=True,
        inherit_parent_subject_and_header=True,
        separate_external_reference_from_frequency=True,
        preserve_shared_time_origin=True,
        separate_prevention_target=True,
    )
    from .usage import PURPOSE

    for rule in policy["rules"]:
        rule["match"]["source_policy"] = PURPOSE
    for rule in (clause, _fallback):
        rule["match"].update(
            condition_scope="stage_and_next_clause_pending",
            equipment_capability="never_permission",
            abnormal_punctuation="preserve_pending",
        )
    term["match"].update(join_on="definition_id", alias_is_definition=False)
    term["validation"]["require_definition_in_quote"] = True
    table["match"]["zones"] = [
        "technical_requirements",
        "inspection_acceptance",
        "parameter_table",
    ]
    return ExtractionRules.model_validate_json(
        encode(
            dict(
                **policy,
                version=sk.version,
                scope_version=sk.scope_version,
                skeleton_version=sk.version,
                skeleton_digest=sk.config_digest,
                review_status="draft",
            )
        )
    )


def route(config, kind, e, section):
    rules = {r.id: r for r in config.rules}
    table, term, clause, fallback = [rules[i] for i in config.routing_order]
    if not all(r.enabled for r in rules.values()):
        raise ValueError("disabled rule requires redraft")
    if set(section.zones) & set(table.match["exclude_zones"]):
        return []
    if is_title(e) or "appendix" in section.zones or "scope" in section.zones:
        return [fallback.id]
    if kind not in table.match["document_types"]:
        return [fallback.id]
    if e.unit_kind in table.match["unit_kinds"] and set(section.zones) & set(
        table.match["zones"]
    ):
        return [table.id]
    hits = []
    if section.zones[0] in term.match["zones"] or any(
        p in e.quote for p in term.match["fallback_regex_in_body"]
    ):
        hits.append(term.id)
    if e.unit_kind in clause.match["unit_kinds"] and (
        section.zones[0] in clause.match["zones"]
        or (
            hits
            and any(
                m[0] in clause.match["modality_signals"]
                for m in re.finditer(clause.match["mixed_definition_pattern"], e.quote)
            )
        )
    ):
        hits.append(clause.id)
    return hits or [fallback.id]


def is_title(e):
    return (
        e.quote in e.section_path
        or table_navigation(e.quote)
        or (
            e.fact_status == "process_source"
            and bool(re.fullmatch(r"[^，。；：:]+[:：]", e.quote))
        )
        or bool(re.fullmatch(r"[^，。；]*(?:工艺)?流程见图\s*\d+[。.]?", e.quote))
        or bool(re.match(r"^(图\s*\d+|\d+(?:\.\d+)+ [^。]+选型要点[:：]$)", e.quote))
    )


def table_navigation(text):
    """Keep clauses containing an inspection time, action or modal on their normal route."""
    m = re.fullmatch(
        r"(?:\d+(?:\.\d+)*\s+)?([^，,。；;：:<>]+?)详?见表\s*[A-Z]?\d+(?:\.\d+)*[。.]?",
        text,
    )
    return bool(
        m
        and not re.search(
            MODAL
            + r"|进行|之前|之后|(?:施工|浇筑|安装|验收|完工|拆模)[前后时]|符合|按照|执行|检测时",
            m[1],
        )
    )
