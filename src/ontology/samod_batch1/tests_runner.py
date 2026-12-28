"""SAMOD three-pillar automated test runners: Model Test, Data Test, and Query Test.

Executes real W3C SPARQL 1.1 queries via `pyoxigraph.Store` over the compiled `ontology.ttl`
and validates TBox consistency, ABox cross-layer parameter/subject/condition/limit/provenance
integrity against real verbatim source text, granularity rules, and 5/5 CQ answer fidelity.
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

# Datatype properties whose literal values must appear verbatim in bound evidence source_text
SOURCE_GROUNDED_DP_NAMES: frozenset[str] = frozenset(
    {
        "clauseNo",
        "modalityRaw",
        "representativeExampleRaw",
        "comparatorRaw",
        "numericValue",
        "minValue",
        "maxValue",
        "unit",
        "valueRaw",
        "conditionRaw",
    }
)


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


def _safe_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _num_token(val: float) -> str:
    f = float(val)
    return str(int(f)) if f.is_integer() else f"{f:g}"


def _span_contained(inner: tuple[int, int], outer: tuple[int, int]) -> bool:
    return outer[0] <= inner[0] and inner[1] <= outer[1]


def _span_overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return max(a[0], b[0]) < min(a[1], b[1])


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
            detail=(
                "TBox 类继承层级无环且父类/互斥引用全部闭合"
                if mt01_ok
                else f"TBox 继承或互斥引用异常：acyclic={acyclic}, parents={dangling_parents}, disjoints={dangling_disjoints}"
            ),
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
            detail=(
                "所有对象/数据属性及 5 题 O4 查询骨架 elem_id 与中间节点归属零孤立、零错绑"
                if mt02_ok
                else f"属性或 O4 骨架引用存在异常：bad_props={bad_props}, bad_o4_refs={bad_o4_refs}"
            ),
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
            detail=(
                "全部 TBox 类与已锚定骨干关系合法对应 O2 v0.8 顶层骨架，且无“其他/杂项”兜底类"
                if mt03_ok
                else f"O2 骨架锚定或兜底类检查未通过：bad_sk_cls={bad_sk_cls}, bad_sk_rel={bad_sk_rel}, catchall={catchall_hits}"
            ),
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
            detail=(
                "多工况中间节点结构合规，数值/比较符/单位统一挂接于 QuantityLimit 且完整无缺"
                if mt04_ok
                else f"中间节点或量值结构不合规：misplaced={misplaced_qty_dps}, incomplete={incomplete_limits}"
            ),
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
            detail=(
                "TTL/OWL/JSON-LD 三格式语法与三元组集合往返全同，且显式标记 experimental / samod_batch1"
                if mt05_ok
                else f"三格式 RDF 往返或试验标记校验未通过：counts={counts}, sets_equal={sets_equal}, tag_ok={tag_ok}"
            ),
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
    """SAMOD Data Test: ABox schema, strict evidence ownership & source grounding, cross-layer parity."""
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

    dt01_ok = not schema_errors
    checks.append(
        SamodCheckResult(
            check_id="DT-01",
            suite="data",
            passed=dt01_ok,
            detail=(
                "ABox 全部实例类型、断言定义域/值域（含类继承闭包）及 XSD 词法校验 100% 通过"
                if dt01_ok
                else f"ABox 模式或 XSD 校验失败：{len(schema_errors)} 项错误"
            ),
            metrics={
                "instance_count": len(bundle.instances),
                "assertion_count": len(bundle.assertions),
                "schema_errors": schema_errors,
            },
        )
    )

    # DT-02: Strict verbatim provenance, bbox, clause_no, evidence_ids ownership & source-text grounding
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
        if not (0 <= a < b <= len(ev.source_text)) or ev.source_text[a:b] != pref.quote_excerpt:
            prov_errors.append(f"span_mismatch:{owner_id}:{pref.span}")
        if pref.physical_page != ev.locator.physical_page or pref.block_path != ev.locator.block_path:
            prov_errors.append(f"locator_mismatch:{owner_id}")
        if tuple(pref.bbox) != tuple(ev.locator.bbox):
            prov_errors.append(f"bbox_mismatch:{owner_id}:{pref.bbox}!={ev.locator.bbox}")
        if pref.unit_id != ev.unit_id or pref.standard_code != ev.standard_code:
            prov_errors.append(f"unit_or_std_mismatch:{owner_id}")
        if pref.clause_no != ev.clause_no:
            prov_errors.append(f"clause_no_mismatch:{owner_id}:{pref.clause_no}!={ev.clause_no}")
        if tuple(pref.section_path) != tuple(ev.section_path):
            prov_errors.append(f"section_path_mismatch:{owner_id}")

    for ins in bundle.instances:
        if tuple(dict.fromkeys(p.evidence_id for p in ins.provenance)) != ins.evidence_ids:
            prov_errors.append(f"ins_ev_ids_mismatch:{ins.elem_id}")
        for pref in ins.provenance:
            check_prov(ins.elem_id, pref)

    for asrt in bundle.assertions:
        check_prov(asrt.assertion_id, asrt.provenance)
        ev_id = asrt.provenance.evidence_id
        # Assert evidence_ids strictly equals (provenance.evidence_id,) -> catches onlyId mutation
        if asrt.evidence_ids != (ev_id,):
            prov_errors.append(
                f"asrt_ev_ids_mismatch:{asrt.assertion_id}:{asrt.evidence_ids}!=({ev_id},)"
            )
        # Assert evidence_id belongs to subject (and object for object assertions) -> catches citeBoth/wrongcite
        subj_ins = ins_by_id.get(asrt.subject_elem_id)
        subj_spans: list[tuple[int, int]] = []
        if subj_ins is not None:
            if ev_id not in subj_ins.evidence_ids:
                prov_errors.append(
                    f"asrt_subj_ev_mismatch:{asrt.assertion_id}:{ev_id} not in {subj_ins.evidence_ids}"
                )
            subj_spans = [p.span for p in subj_ins.provenance if p.evidence_id == ev_id]
        if asrt.kind == "object" and asrt.object_elem_id:
            obj_ins = ins_by_id.get(asrt.object_elem_id)
            obj_spans: list[tuple[int, int]] = []
            if obj_ins is not None:
                if ev_id not in obj_ins.evidence_ids:
                    prov_errors.append(
                        f"asrt_obj_ev_mismatch:{asrt.assertion_id}:{ev_id} not in {obj_ins.evidence_ids}"
                    )
                obj_spans = [p.span for p in obj_ins.provenance if p.evidence_id == ev_id]
            # Object assertion span must overlap at least one provenance span of subject or object
            if (subj_spans or obj_spans) and not any(
                _span_overlaps(asrt.provenance.span, sp) for sp in (*subj_spans, *obj_spans)
            ):
                prov_errors.append(
                    f"asrt_obj_span_unrelated:{asrt.assertion_id}:{asrt.provenance.span}"
                )
        # Datatype assertion span must be strictly contained in its subject instance span, and
        # source-grounded literal values must appear verbatim in the assertion's own quote_excerpt!
        if asrt.kind == "datatype" and asrt.predicate_elem_id in dp_by_id and ev_id in ev_by_id:
            if subj_spans and not any(_span_contained(asrt.provenance.span, sp) for sp in subj_spans):
                prov_errors.append(
                    f"asrt_span_outside_subject:{asrt.assertion_id}:{asrt.provenance.span} not in {subj_spans}"
                )
            dp_en = dp_by_id[asrt.predicate_elem_id].english_label
            if dp_en in SOURCE_GROUNDED_DP_NAMES:
                excerpt = asrt.provenance.quote_excerpt
                val = asrt.literal_value
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    tok = _num_token(val)
                    if tok not in excerpt:
                        prov_errors.append(f"asrt_num_not_in_excerpt:{asrt.assertion_id}:{tok}")
                elif isinstance(val, str) and val != "无附加条件" and val not in excerpt:
                    prov_errors.append(f"asrt_text_not_in_excerpt:{asrt.assertion_id}:{val}")

    for cn in bundle.condition_nodes:
        check_prov(cn.node_id, cn.provenance)
        if cn.provenance.evidence_id != cn.evidence_ids[0]:
            prov_errors.append(f"cnd_primary_ev_mismatch:{cn.node_id}")
        ev = ev_by_id.get(cn.provenance.evidence_id)
        if ev is not None:
            if cn.condition_raw and cn.condition_raw != "无附加条件" and cn.condition_raw not in ev.source_text:
                prov_errors.append(f"cnd_cond_not_in_source:{cn.node_id}:{cn.condition_raw}")
            if cn.modality_raw and cn.modality_raw not in ev.source_text:
                prov_errors.append(f"cnd_modal_not_in_source:{cn.node_id}:{cn.modality_raw}")
            if cn.limit_spec is not None:
                ls = cn.limit_spec
                if ls.raw_text not in ev.source_text:
                    prov_errors.append(f"cnd_limit_raw_not_in_source:{cn.node_id}:{ls.raw_text}")
                if ls.unit not in ev.source_text:
                    prov_errors.append(f"cnd_limit_unit_not_in_source:{cn.node_id}:{ls.unit}")
                if ls.comparator_raw not in ev.source_text:
                    prov_errors.append(f"cnd_limit_comp_not_in_source:{cn.node_id}:{ls.comparator_raw}")
                if ls.numeric_value is not None and _num_token(ls.numeric_value) not in ev.source_text:
                    prov_errors.append(f"cnd_limit_num_not_in_source:{cn.node_id}:{ls.numeric_value}")
                if ls.min_value is not None and _num_token(ls.min_value) not in ev.source_text:
                    prov_errors.append(f"cnd_limit_min_not_in_source:{cn.node_id}:{ls.min_value}")
                if ls.max_value is not None and _num_token(ls.max_value) not in ev.source_text:
                    prov_errors.append(f"cnd_limit_max_not_in_source:{cn.node_id}:{ls.max_value}")

    for qs in bundle.query_skeletons:
        check_prov(qs.cq_id, qs.provenance)
        if qs.provenance.quote_excerpt != qs.expected_answer:
            prov_errors.append(f"qs_quote_excerpt_mismatch:{qs.unit_code}")

    dt02_ok = not prov_errors
    checks.append(
        SamodCheckResult(
            check_id="DT-02",
            suite="data",
            passed=dt02_ok,
            detail=(
                "每个实例、断言、查询骨架与中间节点均通过物证归属、条号/页码/块路径/bbox 及原文子串逐字校验"
                if dt02_ok
                else f"原文溯源或物证归属校验失败：{len(prov_errors)} 项（{', '.join(prov_errors[:4])}）"
            ),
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
    dt03_ok = not vendor_hits
    checks.append(
        SamodCheckResult(
            check_id="DT-03",
            suite="data",
            passed=dt03_ok,
            detail=(
                "严守不建厂商型号实例粒度规则（扫描全部非条款实例主名与别名零违规）"
                if dt03_ok
                else f"检出疑似厂商或型号实例：{vendor_hits}"
            ),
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
            detail=(
                "零独立业务盲测集混入、零外部 LLM 调用，且 O3 历史缓存（v1～v4 及 v3_rerun）零篡改"
                if dt04_ok
                else f"盲测隔离或历史缓存不变性校验未通过：reg_errors={reg_errors}, history_unchanged={history_unchanged}"
            ),
            metrics={
                "reg_errors": reg_errors,
                "history_unchanged": history_unchanged,
                "history_folders_verified": sorted(bundle.history_digests_after.keys()),
            },
        )
    )

    # DT-05: Cross-layer consistency across ConditionBindingNode <-> ABox req <-> subject/param/condition/limit/priority
    cross_errors: list[str] = []
    cn_by_node_id = {cn.node_id: cn for cn in bundle.condition_nodes}
    req_elem_by_node_id = {cn.node_id: cn.elem_id for cn in bundle.condition_nodes}
    for cn in bundle.condition_nodes:
        req = ins_by_id.get(cn.elem_id)
        if req is None:
            cross_errors.append(f"missing_req:{cn.node_id}->{cn.elem_id}")
            continue
        if req.condition_node_id != cn.node_id:
            cross_errors.append(f"req_cnd_mismatch:{cn.node_id}:{req.condition_node_id}")
        # Branch span containment: req, linked OperatingCondition, linked QuantityLimit, and their
        # assertions must stay strictly within cn.provenance.span (blocks sameBranch / sameClause borrowing!)
        if req.provenance[0].span != cn.provenance.span:
            cross_errors.append(f"req_span_mismatch:{cn.node_id}:{req.provenance[0].span}!={cn.provenance.span}")
        for a in bundle.assertions:
            if a.subject_elem_id == req.elem_id and a.predicate_elem_id in op_by_id:
                p_en = op_by_id[a.predicate_elem_id].english_label
                if p_en in ("hasOperatingCondition", "hasQuantityLimit", "priorityOver") and not _span_contained(
                    a.provenance.span, cn.provenance.span
                ):
                    cross_errors.append(f"req_link_span_outside_branch:{cn.node_id}:{p_en}:{a.provenance.span}")

        # Target subject binding parity (equipment/process must match cn.target_subject_elem_id and own evidence)
        subj_targets = (
            obj_by_sp.get((req.elem_id, "appliesToEquipment"), [])
            + obj_by_sp.get((req.elem_id, "recommendsEquipment"), [])
            + obj_by_sp.get((req.elem_id, "constrainsProcess"), [])
        )
        if cn.target_subject_elem_id not in subj_targets:
            cross_errors.append(
                f"target_subject_missing:{cn.node_id}:{cn.target_subject_elem_id} not in {subj_targets}"
            )
        else:
            subj_ins = ins_by_id.get(cn.target_subject_elem_id)
            if subj_ins is None or not set(subj_ins.evidence_ids).issubset(set(cn.evidence_ids)):
                cross_errors.append(f"target_subject_ev_mismatch:{cn.node_id}")

        # Target parameter binding parity (exact cardinality 1, exact ID, evidence ownership -> catches recheck/noParam/double!)
        linked_params = obj_by_sp.get((req.elem_id, "constrainsParameter"), [])
        if cn.target_parameter_elem_id is not None:
            if linked_params != [cn.target_parameter_elem_id]:
                cross_errors.append(
                    f"param_binding_mismatch:{cn.node_id}:{linked_params}!={[cn.target_parameter_elem_id]}"
                )
            else:
                param_ins = ins_by_id.get(linked_params[0])
                if param_ins is None or not set(param_ins.evidence_ids).issubset(set(cn.evidence_ids)):
                    cross_errors.append(f"cross_clause_param:{cn.node_id}:{linked_params[0]}")
        elif linked_params:
            cross_errors.append(f"unexpected_param_on_non_param_req:{cn.node_id}:{linked_params}")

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
                    if not _span_contained(cond_ins.provenance[0].span, cn.provenance.span):
                        cross_errors.append(
                            f"cond_span_outside_branch:{cn.node_id}:{cond_ins.provenance[0].span} not in {cn.provenance.span}"
                        )
                    for ca in bundle.assertions:
                        if ca.subject_elem_id == cond_id and not _span_contained(
                            ca.provenance.span, cn.provenance.span
                        ):
                            cross_errors.append(
                                f"cond_asrt_span_outside_branch:{cn.node_id}:{ca.assertion_id}:{ca.provenance.span}"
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
                    if not _span_contained(lim_ins.provenance[0].span, cn.provenance.span):
                        cross_errors.append(
                            f"limit_span_outside_branch:{cn.node_id}:{lim_ins.provenance[0].span} not in {cn.provenance.span}"
                        )
                    for la in bundle.assertions:
                        if la.subject_elem_id == lim_id and not _span_contained(
                            la.provenance.span, cn.provenance.span
                        ):
                            cross_errors.append(
                                f"limit_asrt_span_outside_branch:{cn.node_id}:{la.assertion_id}:{la.provenance.span}"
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
                            or _safe_float(min_vals[0]) != _safe_float(ls.min_value)
                            or _safe_float(max_vals[0]) != _safe_float(ls.max_value)
                        ):
                            cross_errors.append(
                                f"limit_range_mismatch:{cn.node_id}:{min_vals},{max_vals}"
                            )
                    else:
                        num_vals = dat_by_sp.get((lim_id, "numericValue"), [])
                        if len(num_vals) != 1 or _safe_float(num_vals[0]) != _safe_float(ls.numeric_value):
                            cross_errors.append(
                                f"limit_numeric_mismatch:{cn.node_id}:{num_vals}!={[ls.numeric_value]}"
                            )
        elif linked_lims:
            cross_errors.append(f"unexpected_limit_on_non_numeric:{cn.node_id}:{linked_lims}")

        # priorityOver parity + shared subject/parameter check with overridden base node
        expected_prio_reqs = {
            req_elem_by_node_id[nid] for nid in cn.priority_over_node_ids if nid in req_elem_by_node_id
        }
        actual_prio_reqs = set(obj_by_sp.get((req.elem_id, "priorityOver"), []))
        if actual_prio_reqs != expected_prio_reqs:
            cross_errors.append(
                f"priority_over_mismatch:{cn.node_id}:{sorted(actual_prio_reqs)}!={sorted(expected_prio_reqs)}"
            )
        for base_nid in cn.priority_over_node_ids:
            base_cn = cn_by_node_id.get(base_nid)
            if base_cn is not None:
                if base_cn.target_subject_elem_id != cn.target_subject_elem_id:
                    cross_errors.append(f"priority_subject_mismatch:{cn.node_id}->{base_nid}")
                if base_cn.target_parameter_elem_id != cn.target_parameter_elem_id:
                    cross_errors.append(f"priority_param_mismatch:{cn.node_id}->{base_nid}")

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
            detail=(
                "条件节点与 ABox 要求/主体/参数/工况/限值/优先边跨层完全一致，A101 精确 2 支无笛卡尔积"
                if dt05_ok
                else f"跨层条件/参数/限值/优先边一致性校验失败：{', '.join(cross_errors[:4])}"
            ),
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
            detail=(
                "跨条款共享构件「防水板」同时精确溯源至 §5.2.5（A057）与 §7.2.9（A112）"
                if dt06_ok
                else "跨条款共享构件「防水板」溯源校验未通过"
            ),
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
        """Verify expected_structured_result is consistent with real ConditionBindingNode & verbatim source."""
        exp = qs.expected_structured_result
        cn = cn_by_cq.get(qs.cq_id)
        if cn is None or not isinstance(exp, dict):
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
                    _safe_float(exp.get("min_value")) != _safe_float(ls.min_value)
                    or _safe_float(exp.get("max_value")) != _safe_float(ls.max_value)
                ):
                    return False
            else:
                if _safe_float(exp.get("numeric_value")) != _safe_float(ls.numeric_value):
                    return False
        return True

    def verify_cq_provenance(qs: Any, rows: list[dict[str, str]]) -> tuple[bool, str, int | None]:
        """Single source of truth for per-CQ provenance verification (attributes failures to that CQ only)."""
        if qs is None:
            return False, "missing_query_skeleton", None
        if not rows:
            return False, f"{qs.unit_code}:empty_sparql_rows", None
        row_ev_ids = {_ev_id_from_iri(r.get("ev", "")) for r in rows}
        if len(row_ev_ids) != 1:
            return False, f"{qs.unit_code}:multiple_or_missing_ev:{sorted(row_ev_ids)}", None
        actual_ev_id = next(iter(row_ev_ids))
        ev = ev_by_id.get(actual_ev_id)
        if ev is None or actual_ev_id != qs.provenance.evidence_id:
            return False, f"{qs.unit_code}:evidence_id_mismatch:{actual_ev_id}", None
        if ev.release_version < 1:
            return False, f"{qs.unit_code}:invalid_release_version", None
        if ev.locator.physical_page != qs.provenance.physical_page:
            return False, f"{qs.unit_code}:page_mismatch:{qs.provenance.physical_page}!={ev.locator.physical_page}", None
        if ev.locator.block_path != qs.provenance.block_path:
            return False, f"{qs.unit_code}:block_path_mismatch", None
        if tuple(ev.locator.bbox) != tuple(qs.provenance.bbox):
            return False, f"{qs.unit_code}:bbox_mismatch", None
        if qs.provenance.clause_no != ev.clause_no or qs.provenance.unit_id != ev.unit_id:
            return False, f"{qs.unit_code}:clause_or_unit_mismatch", None
        a, b = qs.provenance.span
        if (
            qs.provenance.quote_excerpt != qs.expected_answer
            or not (0 <= a < b <= len(ev.source_text))
            or ev.source_text[a:b] != qs.expected_answer
        ):
            return False, f"{qs.unit_code}:quote_or_span_mismatch", None
        return True, "", ev.locator.physical_page

    prov_results: dict[str, tuple[bool, str, int | None]] = {}

    # 1) A112: 2.2 m upper bound
    q112 = qs_by_code.get("A112")
    r112 = _sparql_rows(store, q112.sparql_query) if q112 else []
    prov_ok_112, prov_err_112, prov_page_112 = verify_cq_provenance(q112, r112)
    prov_results["A112"] = (prov_ok_112, prov_err_112, prov_page_112)
    sem_ok_112 = False
    rendered_112 = ""
    if q112 is not None and len(r112) == 1 and gold_matches_condition(q112):
        exp112 = q112.expected_structured_result
        row = r112[0]
        ev_id = _ev_id_from_iri(row.get("ev", ""))
        rendered_112 = f"{row.get('paramLabel', '')}{row.get('modRaw', '')}控制在 {row.get('val', '')} {row.get('unit', '')} {row.get('compRaw', '')}"
        val_f = _safe_float(row.get("val"))
        exp_f = _safe_float(exp112.get("numeric_value"))
        sem_ok_112 = (
            row.get("paramLabel") == exp112.get("parameter")
            and row.get("condKind") == exp112.get("condition_kind")
            and row.get("quarantined") == "false"
            and row.get("comp") == exp112.get("comparator")
            and row.get("compRaw") == exp112.get("comparator_raw")
            and val_f is not None
            and exp_f is not None
            and val_f == exp_f
            and row.get("unit") == exp112.get("unit")
            and row.get("mod") == exp112.get("modality_level")
            and row.get("modRaw") == exp112.get("modality_raw")
            and ev_id == q112.provenance.evidence_id
            and ev_id in ev_by_id
            and rendered_112 == q112.expected_answer
        )
    ok_112 = sem_ok_112 and prov_ok_112
    detail_112 = (
        "A112 SPARQL 查询精确命中 2.2 m 上限（<= / 以内 / 宜 / 非隔离工况）并完成原文溯源核验"
        if ok_112
        else (
            f"A112 原文溯源校验未通过（{prov_err_112}）"
            if sem_ok_112 and not prov_ok_112
            else f"A112 SPARQL 查询未通过：命中 {len(r112)} 行（预期 1 行且满足 2.2 m 上限、非隔离工况与原文溯源）"
        )
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A112",
            suite="query",
            passed=ok_112,
            detail=detail_112,
            metrics={
                "row_count": len(r112),
                "provenance_ok": prov_ok_112,
                "rendered_answer": rendered_112 if ok_112 else "",
                "expected_answer": q112.expected_answer if q112 else "",
            },
        )
    )
    if q112 is not None:
        executed_queries.append(
            {
                "unit_code": "A112",
                "cq_id": q112.cq_id,
                "question": q112.question,
                "expected_answer": q112.expected_answer,
                "rendered_answer": rendered_112 if ok_112 else "",
                "passed": ok_112,
                "provenance_ok": prov_ok_112,
                "detail": detail_112,
                "sparql_rows": r112,
                "evidence_id": _ev_id_from_iri(r112[0].get("ev", "")) if r112 else "",
            }
        )

    # 2) A111: Arch wall concrete mix materials (paired material <-> representative example verified against source_text!)
    q111 = qs_by_code.get("A111")
    r111 = _sparql_rows(store, q111.sparql_query) if q111 else []
    prov_ok_111, prov_err_111, prov_page_111 = verify_cq_provenance(q111, r111)
    prov_results["A111"] = (prov_ok_111, prov_err_111, prov_page_111)
    sem_ok_111 = False
    rendered_111 = ""
    if q111 is not None and len(r111) == 2 and gold_matches_condition(q111):
        exp111 = q111.expected_structured_result
        req_id = _single_val(r111, "req")
        proc_lbl = _single_val(r111, "procLabel")
        mod = _single_val(r111, "mod")
        mod_raw = _single_val(r111, "modRaw")
        co_add = _single_val(r111, "coAdd")
        ev_iri = _single_val(r111, "ev")
        ev_id = _ev_id_from_iri(ev_iri) if ev_iri else ""
        ev_obj = ev_by_id.get(ev_id)
        pairs = {(r.get("matLabel", ""), r.get("repRaw", "")) for r in r111}
        expected_pairs = (
            set(exp111.get("material_examples", {}).items())
            if isinstance(exp111.get("material_examples"), dict)
            else set()
        )
        source_paired_ok = (
            ev_obj is not None
            and all(
                bool(m) and bool(rep) and rep in m and m in ev_obj.source_text
                for m, rep in pairs
            )
        )
        if proc_lbl and mod_raw and ev_obj is not None and pairs:
            ordered_mats = _order_by_source({m for m, _ in pairs}, ev_obj.source_text)
            rendered_111 = f"{proc_lbl}{mod_raw}同时加入{'及'.join(ordered_mats)}"
        sem_ok_111 = (
            req_id is not None
            and proc_lbl == exp111.get("process")
            and len(pairs) == len(r111)
            and pairs == expected_pairs
            and source_paired_ok
            and co_add == exp111.get("co_addition_semantics")
            and mod == exp111.get("modality_level")
            and mod_raw == exp111.get("modality_raw")
            and ev_id == q111.provenance.evidence_id
            and rendered_111 == q111.expected_answer
        )
    ok_111 = sem_ok_111 and prov_ok_111
    detail_111 = (
        "A111 SPARQL 查询逐行核验材料与示例原文归属配对、情态等级（recommended/宜）及同时加入语义，并完成原文溯源核验"
        if ok_111
        else (
            f"A111 原文溯源校验未通过（{prov_err_111}）"
            if sem_ok_111 and not prov_ok_111
            else f"A111 SPARQL 查询未通过：命中 {len(r111)} 行（材料/示例配对、情态等级或原文溯源校验失败）"
        )
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A111",
            suite="query",
            passed=ok_111,
            detail=detail_111,
            metrics={
                "row_count": len(r111),
                "provenance_ok": prov_ok_111,
                "rendered_answer": rendered_111 if ok_111 else "",
                "expected_answer": q111.expected_answer if q111 else "",
            },
        )
    )
    if q111 is not None:
        executed_queries.append(
            {
                "unit_code": "A111",
                "cq_id": q111.cq_id,
                "question": q111.question,
                "expected_answer": q111.expected_answer,
                "rendered_answer": rendered_111 if ok_111 else "",
                "passed": ok_111,
                "provenance_ok": prov_ok_111,
                "detail": detail_111,
                "sparql_rows": r111,
                "evidence_id": _ev_id_from_iri(_single_val(r111, "ev") or "") if r111 else "",
            }
        )

    # 3) A045: Integral lining trolley + 2 capabilities + modality + dynamic rendering
    q045 = qs_by_code.get("A045")
    r045 = _sparql_rows(store, q045.sparql_query) if q045 else []
    prov_ok_045, prov_err_045, prov_page_045 = verify_cq_provenance(q045, r045)
    prov_results["A045"] = (prov_ok_045, prov_err_045, prov_page_045)
    sem_ok_045 = False
    rendered_045 = ""
    if q045 is not None and len(r045) == 2 and gold_matches_condition(q045):
        exp045 = q045.expected_structured_result
        req_id = _single_val(r045, "req")
        proc_lbl = _single_val(r045, "procLabel")
        eq_lbl = _single_val(r045, "eqLabel")
        mod = _single_val(r045, "mod")
        mod_raw = _single_val(r045, "modRaw")
        ev_iri = _single_val(r045, "ev")
        ev_id = _ev_id_from_iri(ev_iri) if ev_iri else ""
        ev_obj = ev_by_id.get(ev_id)
        caps = {r.get("capLabel", "") for r in r045}
        if eq_lbl and mod_raw and ev_obj is not None and caps:
            ordered_caps = _order_by_source(caps, ev_obj.source_text)
            rendered_045 = f"{mod_raw}采用{'、'.join(ordered_caps)}的{eq_lbl}"
        sem_ok_045 = (
            req_id is not None
            and proc_lbl == exp045.get("process")
            and eq_lbl == exp045.get("equipment")
            and caps == set(exp045.get("capabilities", ()))
            and mod == exp045.get("modality_level")
            and mod_raw == exp045.get("modality_raw")
            and ev_id == q045.provenance.evidence_id
            and rendered_045 == q045.expected_answer
        )
    ok_045 = sem_ok_045 and prov_ok_045
    detail_045 = (
        "A045 SPARQL 查询逐行核验台车与两项能力特征及情态等级（recommended/宜），并完成原文溯源核验"
        if ok_045
        else (
            f"A045 原文溯源校验未通过（{prov_err_045}）"
            if sem_ok_045 and not prov_ok_045
            else f"A045 SPARQL 查询未通过：命中 {len(r045)} 行（设备/能力特征、情态等级或原文溯源校验失败）"
        )
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A045",
            suite="query",
            passed=ok_045,
            detail=detail_045,
            metrics={
                "row_count": len(r045),
                "provenance_ok": prov_ok_045,
                "rendered_answer": rendered_045 if ok_045 else "",
                "expected_answer": q045.expected_answer if q045 else "",
            },
        )
    )
    if q045 is not None:
        executed_queries.append(
            {
                "unit_code": "A045",
                "cq_id": q045.cq_id,
                "question": q045.question,
                "expected_answer": q045.expected_answer,
                "rendered_answer": rendered_045 if ok_045 else "",
                "passed": ok_045,
                "provenance_ok": prov_ok_045,
                "detail": detail_045,
                "sparql_rows": r045,
                "evidence_id": _ev_id_from_iri(_single_val(r045, "ev") or "") if r045 else "",
            }
        )

    # 4) A101: General operating condition 9 m～12 m (including modalityLevel check)
    q101 = qs_by_code.get("A101")
    r101 = _sparql_rows(store, q101.sparql_query) if q101 else []
    prov_ok_101, prov_err_101, prov_page_101 = verify_cq_provenance(q101, r101)
    prov_results["A101"] = (prov_ok_101, prov_err_101, prov_page_101)
    sem_ok_101 = False
    rendered_101 = ""
    if q101 is not None and len(r101) == 1 and gold_matches_condition(q101):
        exp101 = q101.expected_structured_result
        row = r101[0]
        ev_id = _ev_id_from_iri(row.get("ev", ""))
        rendered_101 = (
            f"{row.get('paramLabel', '')}{row.get('modRaw', '')} {row.get('minVal', '')} {row.get('unit', '')}～{row.get('maxVal', '')} {row.get('unit', '')}"
        )
        serialized_row = " ".join(row.values())
        no_exc_leak = not any(m in serialized_row for m in ("黄土", "平曲线", "1200", "不应大于"))
        min_f = _safe_float(row.get("minVal"))
        max_f = _safe_float(row.get("maxVal"))
        sem_ok_101 = (
            row.get("eqLabel") == exp101.get("equipment")
            and row.get("paramLabel") == exp101.get("parameter")
            and row.get("condKind") == exp101.get("condition_kind")
            and row.get("condRaw") == exp101.get("condition_raw")
            and row.get("comp") == exp101.get("comparator")
            and min_f is not None
            and max_f is not None
            and min_f == _safe_float(exp101.get("min_value"))
            and max_f == _safe_float(exp101.get("max_value"))
            and row.get("unit") == exp101.get("unit")
            and row.get("mod") == exp101.get("modality_level")
            and row.get("modRaw") == exp101.get("modality_raw")
            and no_exc_leak
            and ev_id == q101.provenance.evidence_id
            and rendered_101 == q101.expected_answer
        )
    ok_101 = sem_ok_101 and prov_ok_101
    detail_101 = (
        "A101 SPARQL 查询精确返回一般工况 9 m～12 m 与情态等级（unspecified/一般为），零串入特例分支并完成原文溯源核验"
        if ok_101
        else (
            f"A101 原文溯源校验未通过（{prov_err_101}）"
            if sem_ok_101 and not prov_ok_101
            else f"A101 SPARQL 查询未通过：命中 {len(r101)} 行（一般工况范围、情态等级、特例隔离或原文溯源校验失败）"
        )
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A101",
            suite="query",
            passed=ok_101,
            detail=detail_101,
            metrics={
                "row_count": len(r101),
                "provenance_ok": prov_ok_101,
                "rendered_answer": rendered_101 if ok_101 else "",
                "expected_answer": q101.expected_answer if q101 else "",
            },
        )
    )
    if q101 is not None:
        executed_queries.append(
            {
                "unit_code": "A101",
                "cq_id": q101.cq_id,
                "question": q101.question,
                "expected_answer": q101.expected_answer,
                "rendered_answer": rendered_101 if ok_101 else "",
                "passed": ok_101,
                "provenance_ok": prov_ok_101,
                "detail": detail_101,
                "sparql_rows": r101,
                "evidence_id": _ev_id_from_iri(r101[0].get("ev", "")) if r101 else "",
            }
        )

    # 5) A057: Mandatory preventive constraint (scratch/puncture/burn waterproofing sheet, dynamic rendering)
    q057 = qs_by_code.get("A057")
    r057 = _sparql_rows(store, q057.sparql_query) if q057 else []
    prov_ok_057, prov_err_057, prov_page_057 = verify_cq_provenance(q057, r057)
    prov_results["A057"] = (prov_ok_057, prov_err_057, prov_page_057)
    sem_ok_057 = False
    rendered_057 = ""
    if q057 is not None and len(r057) == 3 and gold_matches_condition(q057):
        exp057 = q057.expected_structured_result
        req_id = _single_val(r057, "req")
        proc_lbl = _single_val(r057, "procLabel")
        comp_lbl = _single_val(r057, "compLabel")
        mod = _single_val(r057, "mod")
        mod_raw = _single_val(r057, "modRaw")
        pol = _single_val(r057, "pol")
        ev_iri = _single_val(r057, "ev")
        ev_id = _ev_id_from_iri(ev_iri) if ev_iri else ""
        ev_obj = ev_by_id.get(ev_id)
        hazards = {r.get("hazLabel", "") for r in r057}
        if comp_lbl and mod_raw and ev_obj is not None and hazards:
            ordered_hazards = _order_by_source(hazards, ev_obj.source_text)
            rendered_057 = f"{mod_raw}防止{'、'.join(ordered_hazards)}{comp_lbl}"
        sem_ok_057 = (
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
    ok_057 = sem_ok_057 and prov_ok_057
    detail_057 = (
        "A057 SPARQL 查询逐行核验三项损害、受保护构件与强制情态（required/应），并完成原文溯源核验"
        if ok_057
        else (
            f"A057 原文溯源校验未通过（{prov_err_057}）"
            if sem_ok_057 and not prov_ok_057
            else f"A057 SPARQL 查询未通过：命中 {len(r057)} 行（损害清单、受保护构件、强制情态或原文溯源校验失败）"
        )
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A057",
            suite="query",
            passed=ok_057,
            detail=detail_057,
            metrics={
                "row_count": len(r057),
                "provenance_ok": prov_ok_057,
                "rendered_answer": rendered_057 if ok_057 else "",
                "expected_answer": q057.expected_answer if q057 else "",
            },
        )
    )
    if q057 is not None:
        executed_queries.append(
            {
                "unit_code": "A057",
                "cq_id": q057.cq_id,
                "question": q057.question,
                "expected_answer": q057.expected_answer,
                "rendered_answer": rendered_057 if ok_057 else "",
                "passed": ok_057,
                "provenance_ok": prov_ok_057,
                "detail": detail_057,
                "sparql_rows": r057,
                "evidence_id": _ev_id_from_iri(_single_val(r057, "ev") or "") if r057 else "",
            }
        )

    # 6) Negative/Isolation probe for A101: verify exact 2 branches, shared parameter, exact limits, and priorityOver
    op_by_en = {p.english_label: p.elem_id for p in bundle.object_properties}
    dp_by_en = {p.english_label: p.elem_id for p in bundle.datatype_properties}
    cls_by_en = {c.english_label: c.elem_id for c in bundle.classes}
    probe_q = (
        f"PREFIX ont: <{ONT_NAMESPACE}>\n"
        f"PREFIX rdf: <{RDF_NS}>\n"
        f"PREFIX rdfs: <{RDFS_NS}>\n"
        "SELECT ?req ?param ?paramLabel ?condKind ?condRaw ?quarantined ?logic ?comp ?numVal ?minVal ?maxVal ?unit ?valRaw ?prio WHERE {\n"
        f"  ?req rdf:type ont:{cls_by_en['ParameterLimitRequirement']} ;\n"
        f"       ont:{op_by_en['appliesToEquipment']} ?eq ;\n"
        f"       ont:{op_by_en['constrainsParameter']} ?param ;\n"
        f"       ont:{op_by_en['hasOperatingCondition']} ?cond ;\n"
        f"       ont:{op_by_en['hasQuantityLimit']} ?lim .\n"
        '  ?eq rdfs:label ?eqLabel . FILTER(STR(?eqLabel) = "拱墙衬砌模板台车")\n'
        "  ?param rdfs:label ?paramLabel .\n"
        f"  ?cond ont:{dp_by_en['conditionKind']} ?condKind ;\n"
        f"        ont:{dp_by_en['conditionRaw']} ?condRaw ;\n"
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
    ev_101 = ev_by_id.get(q101.provenance.evidence_id) if q101 else None
    iso_ok = (
        len(probe_rows) == 2
        and set(by_kind) == {"general", "special_isolated"}
        and ev_101 is not None
        and by_kind["general"]["param"] == by_kind["special_isolated"]["param"]
        and by_kind["general"]["paramLabel"] == "拱墙衬砌模板台车的长度"
        and by_kind["general"]["condRaw"] in ev_101.source_text
        and by_kind["special_isolated"]["condRaw"] in ev_101.source_text
        and by_kind["general"]["quarantined"] == "false"
        and by_kind["general"]["comp"] == "range_closed"
        and _safe_float(by_kind["general"]["minVal"]) == 9.0
        and _safe_float(by_kind["general"]["maxVal"]) == 12.0
        and by_kind["general"]["unit"] == "m"
        and by_kind["general"]["valRaw"] == "9 m～12 m"
        and by_kind["general"]["prio"] == ""
        and by_kind["special_isolated"]["quarantined"] == "true"
        and by_kind["special_isolated"]["logic"] == "AMBIGUOUS_PENDING"
        and by_kind["special_isolated"]["comp"] == "<="
        and _safe_float(by_kind["special_isolated"]["numVal"]) == 9.0
        and by_kind["special_isolated"]["unit"] == "m"
        and by_kind["special_isolated"]["valRaw"] == "不应大于 9 m"
        and by_kind["special_isolated"]["prio"] == by_kind["general"]["req"]
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A101-ISOLATION",
            suite="query",
            passed=iso_ok,
            detail=(
                "A101 反向隔离探针验证：全图精确 2 支共用同一长度参数，一般 9–12 m 与隔离特例 <=9 m 及优先边全部闭合"
                if iso_ok
                else f"A101 反向隔离探针未通过：命中 {len(probe_rows)} 行（两支参数身份、数值限值或优先边校验失败）"
            ),
            metrics={"branch_rows": probe_rows},
        )
    )

    # 7) Provenance roundtrip summary aggregated directly from per-CQ provenance checks (100% in sync!)
    resolved_pages: dict[str, int] = {}
    prov_failures: list[str] = []
    for code in ("A112", "A111", "A045", "A101", "A057"):
        p_ok, p_err, p_page = prov_results[code]
        if p_ok and p_page is not None:
            resolved_pages[code] = p_page
        else:
            prov_failures.append(p_err or f"{code}:provenance_failed")
    prov_roundtrip_ok = len(executed_queries) == 5 and not prov_failures
    checks.append(
        SamodCheckResult(
            check_id="QT-PROVENANCE",
            suite="query",
            passed=prov_roundtrip_ok,
            detail=(
                "全部 5 题实际 SPARQL 命中行均解析出有效证据 IRI，并回溯核验放行版本、页码、块路径、bbox 与逐字区间"
                if prov_roundtrip_ok
                else f"查询证据回溯未通过：{', '.join(prov_failures) or 'executed_queries_incomplete'}"
            ),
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
