"""SAMOD three-pillar automated test runners: Model Test, Data Test, and Query Test.

Executes real W3C SPARQL 1.1 queries via `pyoxigraph.Store` over the compiled `ontology.ttl`
and validates TBox consistency, ABox cross-layer provenance/condition/limit integrity,
granularity rules, and 5/5 CQ answer fidelity without hardcoded answer bodies.
"""

from __future__ import annotations

import hashlib
import re
from graphlib import CycleError, TopologicalSorter
from typing import Any

import pyoxigraph as ox

from .builder import (
    LOCKED_5_CQS,
    ONT_NAMESPACE,
    RDF_NS,
    RDFS_NS,
    SamodBatch1Bundle,
)
from .models import (
    ALLOWED_XSD_DATATYPES,
    SamodCheckResult,
    SamodSuiteSummary,
)

# Forbidden manufacturer / vendor / commercial model patterns (granularity rule)
MANUFACTURER_MODEL_RE = re.compile(
    r"(?:有限公司|股份公司|集团|重工|机械厂|制造厂|品牌|厂家|厂商|型号|"
    r"(?<![A-Za-z0-9])[A-Z]{2,5}[-_]?\d{2,}[A-Z0-9]*(?![A-Za-z0-9]))"
)
CATCHALL_CLASS_RE = re.compile(r"^(?:其他|其它|杂项|未分类|other|misc)$", re.IGNORECASE)


def _class_ancestors(bundle: SamodBatch1Bundle) -> dict[str, set[str]]:
    """Compute reflexive-transitive superclass closure for TBox classes."""
    parents = {c.elem_id: set(c.parent_elem_ids) for c in bundle.classes}
    ancestors: dict[str, set[str]] = {}
    for cid, parent_set in parents.items():
        seen = {cid}
        stack = list(parent_set)
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                stack.extend(parents.get(p, ()))
        ancestors[cid] = seen
    return ancestors


def _check_xsd_literal(value: Any, xsd: str) -> bool:
    if xsd == "xsd:string":
        return isinstance(value, str) and len(value.strip()) > 0
    if xsd == "xsd:boolean":
        return isinstance(value, bool)
    if xsd == "xsd:integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if xsd == "xsd:decimal":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, str) and len(value.strip()) > 0


def _order_by_source(items: set[str], source_text: str) -> list[str]:
    """Order matched terms by their verbatim appearance in source_text (deterministic fallback)."""
    return sorted(items, key=lambda s: (source_text.find(s) if s in source_text else 10**9, s))


def run_model_tests(bundle: SamodBatch1Bundle) -> SamodSuiteSummary:
    """SAMOD Model Test: TBox structural consistency, acyclicity, O4/O2 alignment, intermediate nodes."""
    checks: list[SamodCheckResult] = []
    cls_by_id = {c.elem_id: c for c in bundle.classes}
    op_by_id = {p.elem_id: p for p in bundle.object_properties}
    dp_by_id = {p.elem_id: p for p in bundle.datatype_properties}
    all_tbox_ids = set(cls_by_id) | set(op_by_id) | set(dp_by_id)
    cond_by_id = {c.node_id: c for c in bundle.condition_nodes}

    # MT-01: Acyclic class hierarchy & closed parent/disjoint references
    dangling_parents: list[str] = []
    dangling_disjoints: list[str] = []
    graph: dict[str, set[str]] = {}
    for c in bundle.classes:
        graph[c.elem_id] = set(c.parent_elem_ids)
        for pid in c.parent_elem_ids:
            if pid not in cls_by_id or pid == c.elem_id:
                dangling_parents.append(f"{c.elem_id}->{pid}")
        for did in c.disjoint_elem_ids:
            if did not in cls_by_id or did == c.elem_id:
                dangling_disjoints.append(f"{c.elem_id}!={did}")
    acyclic = True
    try:
        list(TopologicalSorter(graph).static_order())
    except CycleError:
        acyclic = False
    mt01_ok = acyclic and not dangling_parents and not dangling_disjoints
    checks.append(
        SamodCheckResult(
            check_id="MT-01",
            suite="model",
            passed=mt01_ok,
            detail="TBox 类继承层级无环且父类/互斥引用全部闭合",
            metrics={
                "class_count": len(bundle.classes),
                "acyclic": acyclic,
                "dangling_parents": dangling_parents,
                "dangling_disjoints": dangling_disjoints,
            },
        )
    )

    # MT-02: Zero dangling references across properties & O4 query skeletons (`elem_id` + node ownership)
    bad_props: list[str] = []
    for op in bundle.object_properties:
        if op.domain_elem_id not in cls_by_id:
            bad_props.append(f"op_domain:{op.elem_id}->{op.domain_elem_id}")
        if op.range_elem_id not in cls_by_id:
            bad_props.append(f"op_range:{op.elem_id}->{op.range_elem_id}")
    for dp in bundle.datatype_properties:
        if dp.domain_elem_id not in cls_by_id:
            bad_props.append(f"dp_domain:{dp.elem_id}->{dp.domain_elem_id}")
        if dp.xsd_datatype not in ALLOWED_XSD_DATATYPES:
            bad_props.append(f"dp_xsd:{dp.elem_id}->{dp.xsd_datatype}")

    bad_o4_refs: list[str] = []
    for qs in bundle.query_skeletons:
        for eid in qs.target_elem_ids:
            if eid not in all_tbox_ids:
                bad_o4_refs.append(f"{qs.unit_code}:target:{eid}")
        if not qs.intermediate_node_ids:
            bad_o4_refs.append(f"{qs.unit_code}:missing_intermediate_nodes")
        active_bound = 0
        for nid in qs.intermediate_node_ids:
            cn = cond_by_id.get(nid)
            if cn is None:
                bad_o4_refs.append(f"{qs.unit_code}:node:{nid}")
                continue
            if cn.unit_id != qs.provenance.unit_id or cn.clause_no != qs.clause_no:
                bad_o4_refs.append(
                    f"{qs.unit_code}:node_unit_mismatch:{nid}:{cn.unit_id}!={qs.provenance.unit_id}"
                )
            if cn.is_quarantined_exception:
                if cn.cq_id is not None:
                    bad_o4_refs.append(f"{qs.unit_code}:quarantined_node_bound_to_cq:{nid}")
            else:
                if cn.cq_id != qs.cq_id:
                    bad_o4_refs.append(f"{qs.unit_code}:node_cq_mismatch:{nid}:{cn.cq_id}!={qs.cq_id}")
                else:
                    active_bound += 1
        if active_bound != 1:
            bad_o4_refs.append(f"{qs.unit_code}:active_node_count:{active_bound}")
        for step in qs.query_steps:
            if step.subject_class_elem_id not in cls_by_id:
                bad_o4_refs.append(
                    f"{qs.unit_code}:step{step.step_no}:subj:{step.subject_class_elem_id}"
                )
            if step.predicate_elem_id not in op_by_id and step.predicate_elem_id not in dp_by_id:
                bad_o4_refs.append(
                    f"{qs.unit_code}:step{step.step_no}:pred:{step.predicate_elem_id}"
                )
            if (
                step.object_type_or_datatype.startswith("el-cls-")
                and step.object_type_or_datatype not in cls_by_id
            ):
                bad_o4_refs.append(
                    f"{qs.unit_code}:step{step.step_no}:obj:{step.object_type_or_datatype}"
                )

    mt02_ok = not bad_props and not bad_o4_refs and len(bundle.query_skeletons) == 5
    checks.append(
        SamodCheckResult(
            check_id="MT-02",
            suite="model",
            passed=mt02_ok,
            detail="所有对象/数据属性及 5 题 O4 查询骨架 elem_id 与中间节点归属零孤立、零错绑",
            metrics={
                "object_property_count": len(bundle.object_properties),
                "datatype_property_count": len(bundle.datatype_properties),
                "query_skeleton_count": len(bundle.query_skeletons),
                "bad_props": bad_props,
                "bad_o4_refs": bad_o4_refs,
            },
        )
    )

    # MT-03: O2 v0.8 skeleton anchor compliance & no catch-all "其他" class
    sk_cls_ids = {c["id"] for c in bundle.skeleton_raw["top_classes"]}
    sk_rel_ids = {r["id"] for r in bundle.skeleton_raw["backbone_relations"]}
    bad_sk_cls = [c.elem_id for c in bundle.classes if c.skeleton_anchor_id not in sk_cls_ids]
    bad_sk_rel = [
        op.elem_id
        for op in bundle.object_properties
        if op.skeleton_relation_anchor_id and op.skeleton_relation_anchor_id not in sk_rel_ids
    ]
    catchall_hits = [c.label for c in bundle.classes if CATCHALL_CLASS_RE.match(c.label.strip())]
    mt03_ok = not bad_sk_cls and not bad_sk_rel and not catchall_hits
    checks.append(
        SamodCheckResult(
            check_id="MT-03",
            suite="model",
            passed=mt03_ok,
            detail="全部 TBox 类与已锚定骨干关系合法对应 O2 v0.8 顶层骨架，且无“其他/杂项”兜底类",
            metrics={
                "skeleton_version": bundle.metadata.skeleton_version,
                "direct_anchored_object_properties": sum(
                    1 for op in bundle.object_properties if op.skeleton_relation_anchor_id
                ),
                "extension_object_properties": sum(
                    1 for op in bundle.object_properties if not op.skeleton_relation_anchor_id
                ),
                "bad_sk_cls": bad_sk_cls,
                "bad_sk_rel": bad_sk_rel,
                "catchall_hits": catchall_hits,
            },
        )
    )

    # MT-04: Multi-condition intermediate node & quantity-limit modeling compliance
    inter_classes = {c.english_label for c in bundle.classes if c.is_intermediate_node_class}
    required_inter = {
        "NormativeRequirement",
        "ParameterLimitRequirement",
        "OperatingCondition",
        "QuantityLimit",
    }
    qty_cls_id = next(c.elem_id for c in bundle.classes if c.english_label == "QuantityLimit")
    qty_dp_names = {
        "comparator",
        "comparatorRaw",
        "numericValue",
        "minValue",
        "maxValue",
        "unit",
        "valueRaw",
    }
    misplaced_qty_dps = [
        dp.english_label
        for dp in bundle.datatype_properties
        if dp.english_label in qty_dp_names and dp.domain_elem_id != qty_cls_id
    ]
    incomplete_limits: list[str] = []
    for cn in bundle.condition_nodes:
        if cn.limit_spec is not None:
            ls = cn.limit_spec
            if not ls.unit or not ls.comparator or not ls.comparator_raw:
                incomplete_limits.append(cn.node_id)
    mt04_ok = (
        required_inter.issubset(inter_classes)
        and not misplaced_qty_dps
        and not incomplete_limits
        and all(qs.uses_intermediate_node for qs in bundle.query_skeletons)
    )
    checks.append(
        SamodCheckResult(
            check_id="MT-04",
            suite="model",
            passed=mt04_ok,
            detail="多工况中间节点结构合规，数值/比较符/单位统一挂接于 QuantityLimit 且完整无缺",
            metrics={
                "intermediate_classes": sorted(inter_classes),
                "misplaced_qty_dps": misplaced_qty_dps,
                "incomplete_limits": incomplete_limits,
            },
        )
    )

    # MT-05: Multi-format RDF syntax, roundtrip set parity, and experimental batch tagging
    parsed_sets: dict[str, set[ox.Quad]] = {}
    parse_errors: list[str] = []
    for name, fmt, blob in (
        ("ttl", ox.RdfFormat.TURTLE, bundle.ttl_text),
        ("owl", ox.RdfFormat.RDF_XML, bundle.owl_text),
        ("jsonld", ox.RdfFormat.JSON_LD, bundle.jsonld_text),
    ):
        try:
            parsed_sets[name] = set(ox.parse(blob.encode("utf-8"), format=fmt))
        except (SyntaxError, ValueError, OSError) as exc:  # pragma: no cover - defensive
            parse_errors.append(f"{name}:{exc}")
    counts = {k: len(v) for k, v in parsed_sets.items()}
    sets_equal = (
        len(parsed_sets) == 3
        and parsed_sets["ttl"] == parsed_sets["owl"] == parsed_sets["jsonld"]
    )
    store = ox.Store()
    store.load(bundle.ttl_text.encode("utf-8"), ox.RdfFormat.TURTLE)
    tag_rows = list(
        store.query(
            f"PREFIX ont: <{ONT_NAMESPACE}> "
            "SELECT ?stage ?tag WHERE { ?o ont:releaseStage ?stage ; ont:batchTag ?tag . }"
        )
    )
    tag_ok = (
        len(tag_rows) == 1
        and tag_rows[0]["stage"].value == "experimental"
        and tag_rows[0]["tag"].value == "samod_batch1"
    )
    mt05_ok = (
        not parse_errors
        and sets_equal
        and counts.get("ttl") == bundle.triple_count
        and tag_ok
    )
    checks.append(
        SamodCheckResult(
            check_id="MT-05",
            suite="model",
            passed=mt05_ok,
            detail="TTL/OWL/JSON-LD 三格式语法与三元组集合往返全同，且显式标记 experimental / samod_batch1",
            metrics={
                "triple_counts": counts,
                "sets_equal": sets_equal,
                "experimental_tagged": tag_ok,
                "parse_errors": parse_errors,
            },
        )
    )

    passed_n = sum(1 for c in checks if c.passed)
    return SamodSuiteSummary(
        suite="model",
        passed=passed_n == len(checks),
        total_checks=len(checks),
        passed_checks=passed_n,
        failed_checks=len(checks) - passed_n,
        checks=tuple(checks),
    )


def run_data_tests(bundle: SamodBatch1Bundle) -> SamodSuiteSummary:
    """SAMOD Data Test: ABox schema/domain/range, verbatim provenance+bbox, cross-layer condition/limit parity."""
    checks: list[SamodCheckResult] = []
    cls_by_id = {c.elem_id: c for c in bundle.classes}
    op_by_id = {p.elem_id: p for p in bundle.object_properties}
    dp_by_id = {p.elem_id: p for p in bundle.datatype_properties}
    ins_by_id = {i.elem_id: i for i in bundle.instances}
    ev_by_id = {e.id: e for e in bundle.evidences}
    ancestors = _class_ancestors(bundle)

    # Index ABox assertions by (subject_elem_id, predicate_english_label) for cross-layer checks
    obj_by_sp: dict[tuple[str, str], list[str]] = {}
    dat_by_sp: dict[tuple[str, str], list[Any]] = {}
    for a in bundle.assertions:
        if a.kind == "object" and a.predicate_elem_id in op_by_id and a.object_elem_id:
            key = (a.subject_elem_id, op_by_id[a.predicate_elem_id].english_label)
            obj_by_sp.setdefault(key, []).append(a.object_elem_id)
        elif a.kind == "datatype" and a.predicate_elem_id in dp_by_id:
            key = (a.subject_elem_id, dp_by_id[a.predicate_elem_id].english_label)
            dat_by_sp.setdefault(key, []).append(a.literal_value)

    # DT-01: ABox type, domain, range, and XSD literal conformance
    schema_errors: list[str] = []
    for ins in bundle.instances:
        if ins.class_elem_id not in cls_by_id:
            schema_errors.append(f"undef_class:{ins.elem_id}->{ins.class_elem_id}")
    for a in bundle.assertions:
        subj = ins_by_id.get(a.subject_elem_id)
        if subj is None:
            schema_errors.append(f"undef_subj:{a.assertion_id}")
            continue
        subj_anc = ancestors.get(subj.class_elem_id, set())
        if a.kind == "object":
            op = op_by_id.get(a.predicate_elem_id)
            obj = ins_by_id.get(a.object_elem_id or "")
            if op is None:
                schema_errors.append(f"undef_op:{a.assertion_id}")
            elif obj is None:
                schema_errors.append(f"undef_obj:{a.assertion_id}")
            else:
                if op.domain_elem_id not in subj_anc:
                    schema_errors.append(f"domain_mismatch:{a.assertion_id}:{op.english_label}")
                obj_anc = ancestors.get(obj.class_elem_id, set())
                if op.range_elem_id not in obj_anc:
                    schema_errors.append(f"range_mismatch:{a.assertion_id}:{op.english_label}")
        else:
            dp = dp_by_id.get(a.predicate_elem_id)
            if dp is None:
                schema_errors.append(f"undef_dp:{a.assertion_id}")
            else:
                if dp.domain_elem_id not in subj_anc:
                    schema_errors.append(f"dp_domain_mismatch:{a.assertion_id}:{dp.english_label}")
                if a.xsd_datatype != dp.xsd_datatype:
                    schema_errors.append(f"dp_xsd_mismatch:{a.assertion_id}")
                if not _check_xsd_literal(a.literal_value, dp.xsd_datatype):
                    schema_errors.append(f"dp_literal_invalid:{a.assertion_id}:{a.literal_value!r}")

    checks.append(
        SamodCheckResult(
            check_id="DT-01",
            suite="data",
            passed=not schema_errors,
            detail="ABox 全部实例类型、断言定义域/值域（含类继承闭包）及 XSD 词法校验 100% 通过",
            metrics={
                "instance_count": len(bundle.instances),
                "assertion_count": len(bundle.assertions),
                "schema_errors": schema_errors,
            },
        )
    )

    # DT-02: 100% verbatim provenance & physical offset + bbox integrity across TBox/ABox/ConditionNodes
    prov_errors: list[str] = []
    for elem in (*bundle.classes, *bundle.object_properties, *bundle.datatype_properties):
        for ev_id in elem.evidence_ids:
            if ev_id not in ev_by_id:
                prov_errors.append(f"tbox_missing_ev:{elem.elem_id}:{ev_id}")

    def check_prov(owner_id: str, pref: Any) -> None:
        ev = ev_by_id.get(pref.evidence_id)
        if ev is None:
            prov_errors.append(f"missing_ev:{owner_id}:{pref.evidence_id}")
            return
        a, b = pref.span
        if ev.source_text[a:b] != pref.quote_excerpt:
            prov_errors.append(f"span_mismatch:{owner_id}:{pref.span}")
        if pref.physical_page != ev.locator.physical_page or pref.block_path != ev.locator.block_path:
            prov_errors.append(f"locator_mismatch:{owner_id}")
        if tuple(pref.bbox) != tuple(ev.locator.bbox):
            prov_errors.append(f"bbox_mismatch:{owner_id}:{pref.bbox}!={ev.locator.bbox}")
        if pref.unit_id != ev.unit_id or pref.standard_code != ev.standard_code:
            prov_errors.append(f"unit_or_std_mismatch:{owner_id}")
        if tuple(pref.section_path) != tuple(ev.section_path):
            prov_errors.append(f"section_path_mismatch:{owner_id}")

    for ins in bundle.instances:
        for pref in ins.provenance:
            check_prov(ins.elem_id, pref)
    for asrt in bundle.assertions:
        check_prov(asrt.assertion_id, asrt.provenance)
    for cn in bundle.condition_nodes:
        check_prov(cn.node_id, cn.provenance)

    checks.append(
        SamodCheckResult(
            check_id="DT-02",
            suite="data",
            passed=not prov_errors,
            detail="每个实例、断言与中间节点均保留精确原文溯源（文档/章节/页码/块路径/bbox/字符偏移逐字一致）",
            metrics={"evidence_count": len(bundle.evidences), "provenance_errors": prov_errors},
        )
    )

    # DT-03: Zero manufacturer / brand / model instances (granularity guard; exclude NormativeClause standard codes)
    vendor_hits: list[str] = []
    for ins in bundle.instances:
        if ins.instance_role == "clause":
            continue
        for text in (ins.label, *ins.aliases):
            if MANUFACTURER_MODEL_RE.search(text):
                vendor_hits.append(f"{ins.elem_id}:{text}")
    checks.append(
        SamodCheckResult(
            check_id="DT-03",
            suite="data",
            passed=not vendor_hits,
            detail="严守不建厂商型号实例粒度规则（扫描全部非条款实例主名与别名零违规）",
            metrics={"vendor_model_violations": vendor_hits},
        )
    )

    # DT-04: Zero blind-test / holdout data & O3 history cache immutability
    locked_ids = {x[2] for x in LOCKED_5_CQS}
    reg_errors: list[str] = []
    for cq_id, reg in bundle.o3_registry.items():
        if cq_id not in locked_ids:
            reg_errors.append(f"unexpected_cq:{cq_id}")
        if reg["eval_partition"] != "dev_check":
            reg_errors.append(f"non_dev_partition:{cq_id}:{reg['eval_partition']}")
        if reg["source_grade_ceiling"] != "core":
            reg_errors.append(f"non_core_grade:{cq_id}:{reg['source_grade_ceiling']}")
    history_unchanged = bundle.history_digests_before == bundle.history_digests_after
    dt04_ok = (
        not reg_errors
        and bundle.metadata.blind_test_used is False
        and bundle.metadata.llm_calls_made == 0
        and history_unchanged
    )
    checks.append(
        SamodCheckResult(
            check_id="DT-04",
            suite="data",
            passed=dt04_ok,
            detail="零独立业务盲测集混入、零外部 LLM 调用，且 O3 历史缓存（v1～v4 及 v3_rerun）零篡改",
            metrics={
                "reg_errors": reg_errors,
                "history_unchanged": history_unchanged,
                "history_folders_verified": sorted(bundle.history_digests_after.keys()),
            },
        )
    )

    # DT-05: Cross-layer consistency across ConditionBindingNode <-> ABox req <-> OperatingCondition <-> QuantityLimit + priorityOver
    cross_errors: list[str] = []
    req_elem_by_node_id = {cn.node_id: cn.elem_id for cn in bundle.condition_nodes}
    for cn in bundle.condition_nodes:
        req = ins_by_id.get(cn.elem_id)
        if req is None:
            cross_errors.append(f"missing_req:{cn.node_id}->{cn.elem_id}")
            continue
        if req.condition_node_id != cn.node_id:
            cross_errors.append(f"req_cnd_mismatch:{cn.node_id}:{req.condition_node_id}")

        # Modality & polarity parity
        if dat_by_sp.get((req.elem_id, "modalityLevel")) != [cn.modality_level]:
            cross_errors.append(
                f"modality_level_mismatch:{cn.node_id}:{dat_by_sp.get((req.elem_id, 'modalityLevel'))}!={[cn.modality_level]}"
            )
        if cn.modality_raw is not None and dat_by_sp.get((req.elem_id, "modalityRaw")) != [cn.modality_raw]:
            cross_errors.append(
                f"modality_raw_mismatch:{cn.node_id}:{dat_by_sp.get((req.elem_id, 'modalityRaw'))}"
            )
        if dat_by_sp.get((req.elem_id, "polarity")) != [cn.polarity]:
            cross_errors.append(
                f"polarity_mismatch:{cn.node_id}:{dat_by_sp.get((req.elem_id, 'polarity'))}"
            )

        # OperatingCondition unique link + attribute + evidence ownership parity
        linked_conds = obj_by_sp.get((req.elem_id, "hasOperatingCondition"), [])
        if linked_conds or cn.limit_spec is not None or cn.condition_kind != "unconditional":
            if len(linked_conds) != 1:
                cross_errors.append(f"cond_link_count:{cn.node_id}:{len(linked_conds)}")
            else:
                cond_id = linked_conds[0]
                cond_ins = ins_by_id.get(cond_id)
                if cond_ins is None:
                    cross_errors.append(f"missing_cond_ins:{cn.node_id}:{cond_id}")
                else:
                    if not set(cond_ins.evidence_ids).issubset(set(cn.evidence_ids)):
                        cross_errors.append(
                            f"cross_clause_cond:{cn.node_id}:{cond_ins.evidence_ids}!={cn.evidence_ids}"
                        )
                    if dat_by_sp.get((cond_id, "conditionKind")) != [cn.condition_kind]:
                        cross_errors.append(
                            f"cond_kind_mismatch:{cn.node_id}:{dat_by_sp.get((cond_id, 'conditionKind'))}"
                        )
                    if dat_by_sp.get((cond_id, "conditionRaw")) != [cn.condition_raw]:
                        cross_errors.append(
                            f"cond_raw_mismatch:{cn.node_id}:{dat_by_sp.get((cond_id, 'conditionRaw'))}"
                        )
                    if dat_by_sp.get((cond_id, "conditionLogicStatus")) != [cn.condition_logic_status]:
                        cross_errors.append(
                            f"cond_logic_mismatch:{cn.node_id}:{dat_by_sp.get((cond_id, 'conditionLogicStatus'))}"
                        )
                    if dat_by_sp.get((cond_id, "isQuarantinedException")) != [cn.is_quarantined_exception]:
                        cross_errors.append(
                            f"cond_quarantine_mismatch:{cn.node_id}:{dat_by_sp.get((cond_id, 'isQuarantinedException'))}"
                        )

        # QuantityLimit unique link + numeric/comparator/unit/raw + evidence ownership parity
        linked_lims = obj_by_sp.get((req.elem_id, "hasQuantityLimit"), [])
        if cn.limit_spec is not None:
            ls = cn.limit_spec
            if len(linked_lims) != 1:
                cross_errors.append(f"limit_link_count:{cn.node_id}:{len(linked_lims)}")
            else:
                lim_id = linked_lims[0]
                lim_ins = ins_by_id.get(lim_id)
                if lim_ins is None:
                    cross_errors.append(f"missing_lim_ins:{cn.node_id}:{lim_id}")
                else:
                    if not set(lim_ins.evidence_ids).issubset(set(cn.evidence_ids)):
                        cross_errors.append(
                            f"cross_clause_limit:{cn.node_id}:{lim_ins.evidence_ids}!={cn.evidence_ids}"
                        )
                    if dat_by_sp.get((lim_id, "comparator")) != [ls.comparator]:
                        cross_errors.append(f"limit_comp_mismatch:{cn.node_id}")
                    if dat_by_sp.get((lim_id, "comparatorRaw")) != [ls.comparator_raw]:
                        cross_errors.append(f"limit_comp_raw_mismatch:{cn.node_id}")
                    if dat_by_sp.get((lim_id, "unit")) != [ls.unit]:
                        cross_errors.append(f"limit_unit_mismatch:{cn.node_id}")
                    if dat_by_sp.get((lim_id, "valueRaw")) != [ls.raw_text]:
                        cross_errors.append(f"limit_raw_mismatch:{cn.node_id}")
                    if ls.comparator == "range_closed":
                        min_vals = dat_by_sp.get((lim_id, "minValue"), [])
                        max_vals = dat_by_sp.get((lim_id, "maxValue"), [])
                        if (
                            len(min_vals) != 1
                            or len(max_vals) != 1
                            or float(min_vals[0]) != float(ls.min_value or 0.0)
                            or float(max_vals[0]) != float(ls.max_value or 0.0)
                        ):
                            cross_errors.append(
                                f"limit_range_mismatch:{cn.node_id}:{min_vals},{max_vals}"
                            )
                    else:
                        num_vals = dat_by_sp.get((lim_id, "numericValue"), [])
                        if len(num_vals) != 1 or float(num_vals[0]) != float(ls.numeric_value or 0.0):
                            cross_errors.append(
                                f"limit_numeric_mismatch:{cn.node_id}:{num_vals}!={[ls.numeric_value]}"
                            )
        elif linked_lims:
            cross_errors.append(f"unexpected_limit_on_non_numeric:{cn.node_id}:{linked_lims}")

        # priorityOver parity between ConditionBindingNode and ABox assertions
        expected_prio_reqs = {req_elem_by_node_id[nid] for nid in cn.priority_over_node_ids if nid in req_elem_by_node_id}
        actual_prio_reqs = set(obj_by_sp.get((req.elem_id, "priorityOver"), []))
        if actual_prio_reqs != expected_prio_reqs:
            cross_errors.append(
                f"priority_over_mismatch:{cn.node_id}:{sorted(actual_prio_reqs)}!={sorted(expected_prio_reqs)}"
            )

    a101_nodes = [c for c in bundle.condition_nodes if c.unit_id == "cc4aa4ac-101"]
    gen_nodes = [c for c in a101_nodes if c.condition_kind == "general"]
    exc_nodes = [c for c in a101_nodes if c.condition_kind == "special_isolated"]
    dt05_ok = (
        not cross_errors
        and len(a101_nodes) == 2
        and len(gen_nodes) == 1
        and len(exc_nodes) == 1
        and gen_nodes[0].is_quarantined_exception is False
        and gen_nodes[0].cq_id == "cq-e5c74a8fd695bdcc"
        and exc_nodes[0].is_quarantined_exception is True
        and exc_nodes[0].cq_id is None
        and exc_nodes[0].condition_logic_status == "AMBIGUOUS_PENDING"
        and exc_nodes[0].priority_over_node_ids == (gen_nodes[0].node_id,)
    )
    checks.append(
        SamodCheckResult(
            check_id="DT-05",
            suite="data",
            passed=dt05_ok,
            detail="条件节点与 ABox 要求/工况/限值/优先边跨层完全一致，A101 精确 2 支无笛卡尔积",
            metrics={
                "a101_branch_count": len(a101_nodes),
                "general_node_id": gen_nodes[0].node_id if gen_nodes else None,
                "isolated_node_id": exc_nodes[0].node_id if exc_nodes else None,
                "cross_layer_errors": cross_errors,
            },
        )
    )

    # DT-06: Cross-clause entity grounding (`防水板` shared across A057 §5.2.5 and A112 §7.2.9)
    wp_ins = [i for i in bundle.instances if i.label == "防水板"]
    dt06_ok = (
        len(wp_ins) == 1
        and set(wp_ins[0].evidence_ids) == {"ev-3750a4131b6b35d3", "ev-ec5c7f4e4a80193b"}
    )
    checks.append(
        SamodCheckResult(
            check_id="DT-06",
            suite="data",
            passed=dt06_ok,
            detail="跨条款共享构件「防水板」同时精确溯源至 §5.2.5（A057）与 §7.2.9（A112）",
            metrics={
                "waterproofing_sheet_elem_id": wp_ins[0].elem_id if wp_ins else None,
                "evidence_ids": list(wp_ins[0].evidence_ids) if wp_ins else [],
            },
        )
    )

    passed_n = sum(1 for c in checks if c.passed)
    return SamodSuiteSummary(
        suite="data",
        passed=passed_n == len(checks),
        total_checks=len(checks),
        passed_checks=passed_n,
        failed_checks=len(checks) - passed_n,
        checks=tuple(checks),
    )


def _sparql_rows(store: ox.Store, query: str) -> list[dict[str, str]]:
    res = store.query(query)
    out: list[dict[str, str]] = []
    vars_list = [v.value for v in res.variables]
    for sol in res:
        row: dict[str, str] = {}
        for var in vars_list:
            term = sol[var]
            row[var] = "" if term is None else term.value
        out.append(row)
    return out


def _ev_id_from_iri(iri: str) -> str:
    if iri.startswith(ONT_NAMESPACE):
        return iri[len(ONT_NAMESPACE) :]
    return iri


def _single_val(rows: list[dict[str, str]], key: str) -> str | None:
    vals = {r.get(key, "") for r in rows}
    if len(vals) != 1:
        return None
    val = next(iter(vals))
    return val if val != "" else None


def run_query_tests(bundle: SamodBatch1Bundle) -> tuple[SamodSuiteSummary, list[dict[str, Any]]]:
    """SAMOD Query Test: Execute real SPARQL 1.1 queries over compiled TTL and assert 5/5 exact match."""
    store = ox.Store()
    store.load(bundle.ttl_text.encode("utf-8"), ox.RdfFormat.TURTLE)
    ev_by_id = {e.id: e for e in bundle.evidences}
    qs_by_code = {q.unit_code: q for q in bundle.query_skeletons}
    cn_by_cq = {c.cq_id: c for c in bundle.condition_nodes if c.cq_id is not None}

    checks: list[SamodCheckResult] = []
    executed_queries: list[dict[str, Any]] = []

    def gold_matches_condition(qs: Any) -> bool:
        """Verify expected_structured_result has not drifted from real ConditionBindingNode / O3 expected."""
        exp = qs.expected_structured_result
        cn = cn_by_cq.get(qs.cq_id)
        if cn is None:
            return False
        if exp.get("evidence_id") != qs.provenance.evidence_id:
            return False
        if exp.get("modality_level") != cn.modality_level or exp.get("modality_raw") != cn.modality_raw:
            return False
        if cn.limit_spec is not None:
            ls = cn.limit_spec
            if exp.get("comparator") != ls.comparator or exp.get("unit") != ls.unit:
                return False
            if ls.comparator == "range_closed":
                if (
                    float(exp.get("min_value", -1)) != float(ls.min_value or 0.0)
                    or float(exp.get("max_value", -1)) != float(ls.max_value or 0.0)
                ):
                    return False
            else:
                if float(exp.get("numeric_value", -1)) != float(ls.numeric_value or 0.0):
                    return False
        return True

    # 1) A112: 2.2 m upper bound
    q112 = qs_by_code["A112"]
    exp112 = q112.expected_structured_result
    r112 = _sparql_rows(store, q112.sparql_query)
    ok_112 = False
    rendered_112 = ""
    if len(r112) == 1 and gold_matches_condition(q112):
        row = r112[0]
        ev_id = _ev_id_from_iri(row["ev"])
        rendered_112 = f"{row['paramLabel']}{row['modRaw']}控制在 {row['val']} {row['unit']} {row['compRaw']}"
        ok_112 = (
            row["paramLabel"] == exp112.get("parameter")
            and row["condKind"] == exp112.get("condition_kind")
            and row["quarantined"] == "false"
            and row["comp"] == exp112.get("comparator")
            and row["compRaw"] == exp112.get("comparator_raw")
            and float(row["val"]) == float(exp112.get("numeric_value", -1))
            and row["unit"] == exp112.get("unit")
            and row["mod"] == exp112.get("modality_level")
            and row["modRaw"] == exp112.get("modality_raw")
            and ev_id == q112.provenance.evidence_id
            and ev_id in ev_by_id
            and rendered_112 == q112.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A112",
            suite="query",
            passed=ok_112,
            detail="A112 SPARQL 查询精确命中 2.2 m 上限（<= / 以内 / 宜 / 非隔离工况）并与预期答案完全一致",
            metrics={
                "row_count": len(r112),
                "rendered_answer": rendered_112,
                "expected_answer": q112.expected_answer,
            },
        )
    )
    executed_queries.append(
        {
            "unit_code": "A112",
            "cq_id": q112.cq_id,
            "question": q112.question,
            "expected_answer": q112.expected_answer,
            "rendered_answer": rendered_112,
            "passed": ok_112,
            "sparql_rows": r112,
            "evidence_id": _ev_id_from_iri(r112[0]["ev"]) if r112 else "",
        }
    )

    # 2) A111: Arch wall concrete mix materials (paired material <-> representative example + modality + dynamic rendering)
    q111 = qs_by_code["A111"]
    exp111 = q111.expected_structured_result
    r111 = _sparql_rows(store, q111.sparql_query)
    ok_111 = False
    rendered_111 = ""
    if len(r111) == 2 and gold_matches_condition(q111):
        req_id = _single_val(r111, "req")
        proc_lbl = _single_val(r111, "procLabel")
        mod = _single_val(r111, "mod")
        mod_raw = _single_val(r111, "modRaw")
        co_add = _single_val(r111, "coAdd")
        ev_iri = _single_val(r111, "ev")
        ev_id = _ev_id_from_iri(ev_iri) if ev_iri else ""
        ev_obj = ev_by_id.get(ev_id)
        pairs = {(r["matLabel"], r["repRaw"]) for r in r111}
        expected_pairs = set(exp111.get("material_examples", {}).items())
        if proc_lbl and mod_raw and ev_obj is not None and pairs:
            ordered_mats = _order_by_source({m for m, _ in pairs}, ev_obj.source_text)
            rendered_111 = f"{proc_lbl}{mod_raw}同时加入{'及'.join(ordered_mats)}"
        ok_111 = (
            req_id is not None
            and proc_lbl == exp111.get("process")
            and len(pairs) == len(r111)
            and pairs == expected_pairs
            and co_add == exp111.get("co_addition_semantics")
            and mod == exp111.get("modality_level")
            and mod_raw == exp111.get("modality_raw")
            and ev_id == q111.provenance.evidence_id
            and rendered_111 == q111.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A111",
            suite="query",
            passed=ok_111,
            detail="A111 SPARQL 查询逐行核验材料与示例配对、情态等级（recommended/宜）及同时加入语义，按绑定还原答案一致",
            metrics={
                "row_count": len(r111),
                "rendered_answer": rendered_111,
                "expected_answer": q111.expected_answer,
            },
        )
    )
    executed_queries.append(
        {
            "unit_code": "A111",
            "cq_id": q111.cq_id,
            "question": q111.question,
            "expected_answer": q111.expected_answer,
            "rendered_answer": rendered_111,
            "passed": ok_111,
            "sparql_rows": r111,
            "evidence_id": _ev_id_from_iri(_single_val(r111, "ev") or "") if r111 else "",
        }
    )

    # 3) A045: Integral lining trolley + 2 capabilities + modality + dynamic rendering
    q045 = qs_by_code["A045"]
    exp045 = q045.expected_structured_result
    r045 = _sparql_rows(store, q045.sparql_query)
    ok_045 = False
    rendered_045 = ""
    if len(r045) == 2 and gold_matches_condition(q045):
        req_id = _single_val(r045, "req")
        proc_lbl = _single_val(r045, "procLabel")
        eq_lbl = _single_val(r045, "eqLabel")
        mod = _single_val(r045, "mod")
        mod_raw = _single_val(r045, "modRaw")
        ev_iri = _single_val(r045, "ev")
        ev_id = _ev_id_from_iri(ev_iri) if ev_iri else ""
        ev_obj = ev_by_id.get(ev_id)
        caps = {r["capLabel"] for r in r045}
        if eq_lbl and mod_raw and ev_obj is not None and caps:
            ordered_caps = _order_by_source(caps, ev_obj.source_text)
            rendered_045 = f"{mod_raw}采用{'、'.join(ordered_caps)}的{eq_lbl}"
        ok_045 = (
            req_id is not None
            and proc_lbl == exp045.get("process")
            and eq_lbl == exp045.get("equipment")
            and caps == set(exp045.get("capabilities", ()))
            and mod == exp045.get("modality_level")
            and mod_raw == exp045.get("modality_raw")
            and ev_id == q045.provenance.evidence_id
            and rendered_045 == q045.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A045",
            suite="query",
            passed=ok_045,
            detail="A045 SPARQL 查询逐行核验台车与两项能力特征及情态等级（recommended/宜），按绑定还原答案一致",
            metrics={
                "row_count": len(r045),
                "rendered_answer": rendered_045,
                "expected_answer": q045.expected_answer,
            },
        )
    )
    executed_queries.append(
        {
            "unit_code": "A045",
            "cq_id": q045.cq_id,
            "question": q045.question,
            "expected_answer": q045.expected_answer,
            "rendered_answer": rendered_045,
            "passed": ok_045,
            "sparql_rows": r045,
            "evidence_id": _ev_id_from_iri(_single_val(r045, "ev") or "") if r045 else "",
        }
    )

    # 4) A101: General operating condition 9 m～12 m (including modalityLevel check)
    q101 = qs_by_code["A101"]
    exp101 = q101.expected_structured_result
    r101 = _sparql_rows(store, q101.sparql_query)
    ok_101 = False
    rendered_101 = ""
    if len(r101) == 1 and gold_matches_condition(q101):
        row = r101[0]
        ev_id = _ev_id_from_iri(row["ev"])
        rendered_101 = (
            f"{row['paramLabel']}{row['modRaw']} {row['minVal']} {row['unit']}～{row['maxVal']} {row['unit']}"
        )
        serialized_row = " ".join(row.values())
        no_exc_leak = not any(m in serialized_row for m in ("黄土", "平曲线", "1200", "不应大于"))
        ok_101 = (
            row["eqLabel"] == exp101.get("equipment")
            and row["paramLabel"] == exp101.get("parameter")
            and row["condKind"] == exp101.get("condition_kind")
            and row["condRaw"] == exp101.get("condition_raw")
            and row["comp"] == exp101.get("comparator")
            and float(row["minVal"]) == float(exp101.get("min_value", -1))
            and float(row["maxVal"]) == float(exp101.get("max_value", -1))
            and row["unit"] == exp101.get("unit")
            and row["mod"] == exp101.get("modality_level")
            and row["modRaw"] == exp101.get("modality_raw")
            and no_exc_leak
            and ev_id == q101.provenance.evidence_id
            and rendered_101 == q101.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A101",
            suite="query",
            passed=ok_101,
            detail="A101 SPARQL 查询精确返回一般工况 9 m～12 m 与情态等级（unspecified/一般为），零串入特例分支",
            metrics={
                "row_count": len(r101),
                "rendered_answer": rendered_101,
                "expected_answer": q101.expected_answer,
            },
        )
    )
    executed_queries.append(
        {
            "unit_code": "A101",
            "cq_id": q101.cq_id,
            "question": q101.question,
            "expected_answer": q101.expected_answer,
            "rendered_answer": rendered_101,
            "passed": ok_101,
            "sparql_rows": r101,
            "evidence_id": _ev_id_from_iri(r101[0]["ev"]) if r101 else "",
        }
    )

    # 5) A057: Mandatory preventive constraint (scratch/puncture/burn waterproofing sheet, dynamic rendering)
    q057 = qs_by_code["A057"]
    exp057 = q057.expected_structured_result
    r057 = _sparql_rows(store, q057.sparql_query)
    ok_057 = False
    rendered_057 = ""
    if len(r057) == 3 and gold_matches_condition(q057):
        req_id = _single_val(r057, "req")
        proc_lbl = _single_val(r057, "procLabel")
        comp_lbl = _single_val(r057, "compLabel")
        mod = _single_val(r057, "mod")
        mod_raw = _single_val(r057, "modRaw")
        pol = _single_val(r057, "pol")
        ev_iri = _single_val(r057, "ev")
        ev_id = _ev_id_from_iri(ev_iri) if ev_iri else ""
        ev_obj = ev_by_id.get(ev_id)
        hazards = {r["hazLabel"] for r in r057}
        if comp_lbl and mod_raw and ev_obj is not None and hazards:
            ordered_hazards = _order_by_source(hazards, ev_obj.source_text)
            rendered_057 = f"{mod_raw}防止{'、'.join(ordered_hazards)}{comp_lbl}"
        ok_057 = (
            req_id is not None
            and proc_lbl == exp057.get("process")
            and hazards == set(exp057.get("hazards", ()))
            and comp_lbl == exp057.get("protected_component")
            and mod == exp057.get("modality_level")
            and mod_raw == exp057.get("modality_raw")
            and pol == exp057.get("polarity")
            and ev_id == q057.provenance.evidence_id
            and rendered_057 == q057.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A057",
            suite="query",
            passed=ok_057,
            detail="A057 SPARQL 查询逐行核验三项损害、受保护构件与强制情态（required/应），按绑定还原答案一致",
            metrics={
                "row_count": len(r057),
                "rendered_answer": rendered_057,
                "expected_answer": q057.expected_answer,
            },
        )
    )
    executed_queries.append(
        {
            "unit_code": "A057",
            "cq_id": q057.cq_id,
            "question": q057.question,
            "expected_answer": q057.expected_answer,
            "rendered_answer": rendered_057,
            "passed": ok_057,
            "sparql_rows": r057,
            "evidence_id": _ev_id_from_iri(_single_val(r057, "ev") or "") if r057 else "",
        }
    )

    # 6) Negative/Isolation probe for A101: verify exact 2 branches, exact numeric limits (9-12 m & <=9 m), and priorityOver
    op_by_en = {p.english_label: p.elem_id for p in bundle.object_properties}
    dp_by_en = {p.english_label: p.elem_id for p in bundle.datatype_properties}
    cls_by_en = {c.english_label: c.elem_id for c in bundle.classes}
    probe_q = (
        f"PREFIX ont: <{ONT_NAMESPACE}>\n"
        f"PREFIX rdf: <{RDF_NS}>\n"
        f"PREFIX rdfs: <{RDFS_NS}>\n"
        "SELECT ?req ?condKind ?quarantined ?logic ?comp ?numVal ?minVal ?maxVal ?unit ?valRaw ?prio WHERE {\n"
        f"  ?req rdf:type ont:{cls_by_en['ParameterLimitRequirement']} ;\n"
        f"       ont:{op_by_en['appliesToEquipment']} ?eq ;\n"
        f"       ont:{op_by_en['hasOperatingCondition']} ?cond ;\n"
        f"       ont:{op_by_en['hasQuantityLimit']} ?lim .\n"
        '  ?eq rdfs:label ?eqLabel . FILTER(STR(?eqLabel) = "拱墙衬砌模板台车")\n'
        f"  ?cond ont:{dp_by_en['conditionKind']} ?condKind ;\n"
        f"        ont:{dp_by_en['isQuarantinedException']} ?quarantined ;\n"
        f"        ont:{dp_by_en['conditionLogicStatus']} ?logic .\n"
        f"  ?lim ont:{dp_by_en['comparator']} ?comp ;\n"
        f"       ont:{dp_by_en['unit']} ?unit ;\n"
        f"       ont:{dp_by_en['valueRaw']} ?valRaw .\n"
        f"  OPTIONAL {{ ?lim ont:{dp_by_en['numericValue']} ?numVal . }}\n"
        f"  OPTIONAL {{ ?lim ont:{dp_by_en['minValue']} ?minVal . }}\n"
        f"  OPTIONAL {{ ?lim ont:{dp_by_en['maxValue']} ?maxVal . }}\n"
        f"  OPTIONAL {{ ?req ont:{op_by_en['priorityOver']} ?prio . }}\n"
        "} ORDER BY ?condKind"
    )
    probe_rows = _sparql_rows(store, probe_q)
    by_kind = {r["condKind"]: r for r in probe_rows}
    iso_ok = (
        len(probe_rows) == 2
        and set(by_kind) == {"general", "special_isolated"}
        and by_kind["general"]["quarantined"] == "false"
        and by_kind["general"]["comp"] == "range_closed"
        and by_kind["general"]["minVal"] != ""
        and by_kind["general"]["maxVal"] != ""
        and float(by_kind["general"]["minVal"]) == 9.0
        and float(by_kind["general"]["maxVal"]) == 12.0
        and by_kind["general"]["unit"] == "m"
        and by_kind["general"]["valRaw"] == "9 m～12 m"
        and by_kind["general"]["prio"] == ""
        and by_kind["special_isolated"]["quarantined"] == "true"
        and by_kind["special_isolated"]["logic"] == "AMBIGUOUS_PENDING"
        and by_kind["special_isolated"]["comp"] == "<="
        and by_kind["special_isolated"]["numVal"] != ""
        and float(by_kind["special_isolated"]["numVal"]) == 9.0
        and by_kind["special_isolated"]["unit"] == "m"
        and by_kind["special_isolated"]["valRaw"] == "不应大于 9 m"
        and by_kind["special_isolated"]["prio"] == by_kind["general"]["req"]
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A101-ISOLATION",
            suite="query",
            passed=iso_ok,
            detail="A101 反向隔离探针验证：全图精确 2 支中间节点，一般 9–12 m 与隔离特例 <=9 m 数值/优先边全部闭合",
            metrics={"branch_rows": probe_rows},
        )
    )

    # 7) Provenance roundtrip derived strictly from actual SPARQL rows (empty rows => fail!)
    prov_roundtrip_ok = True
    resolved_pages: dict[str, int] = {}
    prov_failures: list[str] = []
    for item in executed_queries:
        code = item["unit_code"]
        qs = qs_by_code[code]
        rows = item["sparql_rows"]
        if not rows:
            prov_roundtrip_ok = False
            prov_failures.append(f"{code}:empty_sparql_rows")
            continue
        row_ev_ids = {_ev_id_from_iri(r.get("ev", "")) for r in rows}
        if len(row_ev_ids) != 1:
            prov_roundtrip_ok = False
            prov_failures.append(f"{code}:multiple_or_missing_ev:{sorted(row_ev_ids)}")
            continue
        actual_ev_id = next(iter(row_ev_ids))
        ev = ev_by_id.get(actual_ev_id)
        if (
            ev is None
            or actual_ev_id != qs.provenance.evidence_id
            or ev.release_version < 1
            or ev.locator.block_path != qs.provenance.block_path
            or tuple(ev.locator.bbox) != tuple(qs.provenance.bbox)
            or ev.source_text[qs.provenance.span[0] : qs.provenance.span[1]] != qs.expected_answer
        ):
            prov_roundtrip_ok = False
            prov_failures.append(f"{code}:provenance_mismatch:{actual_ev_id}")
        else:
            resolved_pages[code] = ev.locator.physical_page
    checks.append(
        SamodCheckResult(
            check_id="QT-PROVENANCE",
            suite="query",
            passed=prov_roundtrip_ok,
            detail="全部 5 题实际 SPARQL 命中行均解析出有效证据 IRI，并回溯核验放行版本、块路径、bbox 与逐字区间",
            metrics={"resolved_physical_pages": resolved_pages, "failures": prov_failures},
        )
    )

    passed_n = sum(1 for c in checks if c.passed)
    summary = SamodSuiteSummary(
        suite="query",
        passed=passed_n == len(checks),
        total_checks=len(checks),
        passed_checks=passed_n,
        failed_checks=len(checks) - passed_n,
        checks=tuple(checks),
    )
    return summary, executed_queries


def run_all_samod_tests(bundle: SamodBatch1Bundle) -> dict[str, Any]:
    """Run Model Test, Data Test, and Query Test and aggregate report."""
    model_res = run_model_tests(bundle)
    data_res = run_data_tests(bundle)
    query_res, executed_queries = run_query_tests(bundle)
    cq_passed = sum(1 for q in executed_queries if q["passed"])
    return {
        "batch_metadata": bundle.metadata.model_dump(mode="json"),
        "overall_passed": model_res.passed and data_res.passed and query_res.passed,
        "cq_pass_ratio": f"{cq_passed}/{len(executed_queries)}",
        "cq_passed_count": cq_passed,
        "cq_total_count": len(executed_queries),
        "suites": {
            "model_test": model_res.model_dump(mode="json"),
            "data_test": data_res.model_dump(mode="json"),
            "query_test": query_res.model_dump(mode="json"),
        },
        "executed_queries": executed_queries,
        "o3_history_immutability": {
            "unchanged": bundle.history_digests_before == bundle.history_digests_after,
            "digests": bundle.history_digests_after,
        },
        "rdf_exports": {
            "triple_count": bundle.triple_count,
            "ontology_ttl_sha256": hashlib.sha256(bundle.ttl_text.encode("utf-8")).hexdigest(),
            "ontology_owl_sha256": hashlib.sha256(bundle.owl_text.encode("utf-8")).hexdigest(),
            "ontology_jsonld_sha256": hashlib.sha256(bundle.jsonld_text.encode("utf-8")).hexdigest(),
        },
    }
