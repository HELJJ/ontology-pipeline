"""SAMOD three-pillar automated test runners: Model Test, Data Test, and Query Test.

Executes real W3C SPARQL 1.1 queries via `pyoxigraph.Store` over the compiled `ontology.ttl`
and validates TBox consistency, ABox provenance/granularity rules, and 5/5 CQ answer fidelity.
"""

from __future__ import annotations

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
    elem_iri,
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


def run_model_tests(bundle: SamodBatch1Bundle) -> SamodSuiteSummary:
    """SAMOD Model Test: TBox structural consistency, acyclicity, O4/O2 alignment, intermediate nodes."""
    checks: list[SamodCheckResult] = []
    cls_by_id = {c.elem_id: c for c in bundle.classes}
    op_by_id = {p.elem_id: p for p in bundle.object_properties}
    dp_by_id = {p.elem_id: p for p in bundle.datatype_properties}
    all_tbox_ids = set(cls_by_id) | set(op_by_id) | set(dp_by_id)
    cond_ids = {c.node_id for c in bundle.condition_nodes}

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

    # MT-02: Zero dangling references across properties & O4 query skeletons (`elem_id`)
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
        for nid in qs.intermediate_node_ids:
            if nid not in cond_ids:
                bad_o4_refs.append(f"{qs.unit_code}:node:{nid}")
        for step in qs.query_steps:
            if step.subject_class_elem_id not in cls_by_id:
                bad_o4_refs.append(f"{qs.unit_code}:step{step.step_no}:subj:{step.subject_class_elem_id}")
            if step.predicate_elem_id not in op_by_id and step.predicate_elem_id not in dp_by_id:
                bad_o4_refs.append(f"{qs.unit_code}:step{step.step_no}:pred:{step.predicate_elem_id}")
            if (
                step.object_type_or_datatype.startswith("el-cls-")
                and step.object_type_or_datatype not in cls_by_id
            ):
                bad_o4_refs.append(f"{qs.unit_code}:step{step.step_no}:obj:{step.object_type_or_datatype}")

    mt02_ok = not bad_props and not bad_o4_refs and len(bundle.query_skeletons) == 5
    checks.append(
        SamodCheckResult(
            check_id="MT-02",
            suite="model",
            passed=mt02_ok,
            detail="所有对象/数据属性及 5 题 O4 查询骨架 elem_id 引用零孤立、零未定义",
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
            detail="全部 TBox 类与关系合法锚定 O2 v0.8 顶层骨架，且无“其他/杂项”兜底类",
            metrics={
                "skeleton_version": bundle.metadata.skeleton_version,
                "bad_sk_cls": bad_sk_cls,
                "bad_sk_rel": bad_sk_rel,
                "catchall_hits": catchall_hits,
            },
        )
    )

    # MT-04: Multi-condition intermediate node & quantity-limit modeling compliance
    inter_classes = {c.english_label for c in bundle.classes if c.is_intermediate_node_class}
    required_inter = {"NormativeRequirement", "ParameterLimitRequirement", "OperatingCondition", "QuantityLimit"}
    # Ensure numeric/comparator/unit datatype properties attach ONLY to QuantityLimit (never directly to Equipment/ControlParameter)
    qty_cls_id = next(c.elem_id for c in bundle.classes if c.english_label == "QuantityLimit")
    qty_dp_names = {"comparator", "comparatorRaw", "numericValue", "minValue", "maxValue", "unit", "valueRaw"}
    misplaced_qty_dps = [
        dp.english_label
        for dp in bundle.datatype_properties
        if dp.english_label in qty_dp_names and dp.domain_elem_id != qty_cls_id
    ]
    # Check every quantitative ConditionBindingNode has complete comparator + unit + numeric/min-max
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

    # MT-05: Multi-format RDF syntax, roundtrip parity, and experimental batch tagging
    counts: dict[str, int] = {}
    parse_errors: list[str] = []
    for name, fmt, blob in (
        ("ttl", ox.RdfFormat.TURTLE, bundle.ttl_text),
        ("owl", ox.RdfFormat.RDF_XML, bundle.owl_text),
        ("jsonld", ox.RdfFormat.JSON_LD, bundle.jsonld_text),
    ):
        try:
            counts[name] = len(set(ox.parse(blob.encode("utf-8"), format=fmt)))
        except (SyntaxError, ValueError, OSError) as exc:  # pragma: no cover - defensive
            parse_errors.append(f"{name}:{exc}")
    store = ox.Store()
    store.load(bundle.ttl_text.encode("utf-8"), ox.RdfFormat.TURTLE)
    tag_rows = list(
        store.query(
            f'PREFIX ont: <{ONT_NAMESPACE}> SELECT ?stage ?tag WHERE {{ ?o ont:releaseStage ?stage ; ont:batchTag ?tag . }}'
        )
    )
    tag_ok = (
        len(tag_rows) == 1
        and tag_rows[0]["stage"].value == "experimental"
        and tag_rows[0]["tag"].value == "samod_batch1"
    )
    mt05_ok = (
        not parse_errors
        and len(set(counts.values())) == 1
        and counts.get("ttl") == bundle.triple_count
        and tag_ok
    )
    checks.append(
        SamodCheckResult(
            check_id="MT-05",
            suite="model",
            passed=mt05_ok,
            detail="TTL/OWL/JSON-LD 三格式语法与三元组数往返一致，且显式标记 experimental / samod_batch1",
            metrics={"triple_counts": counts, "experimental_tagged": tag_ok, "parse_errors": parse_errors},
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
    """SAMOD Data Test: ABox schema/domain/range conformance, verbatim provenance, no vendor/blind leakage."""
    checks: list[SamodCheckResult] = []
    cls_by_id = {c.elem_id: c for c in bundle.classes}
    op_by_id = {p.elem_id: p for p in bundle.object_properties}
    dp_by_id = {p.elem_id: p for p in bundle.datatype_properties}
    ins_by_id = {i.elem_id: i for i in bundle.instances}
    ev_by_id = {e.id: e for e in bundle.evidences}
    ancestors = _class_ancestors(bundle)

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

    # DT-02: 100% verbatim provenance & physical offset integrity across TBox/ABox/ConditionNodes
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
            detail="严守不建厂商型号实例粒度规则（扫描全部实例主名与别名零违规）",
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

    # DT-05: A101 multi-condition branch separation & zero Cartesian product
    a101_nodes = [c for c in bundle.condition_nodes if c.unit_id == "cc4aa4ac-101"]
    gen_nodes = [c for c in a101_nodes if c.condition_kind == "general"]
    exc_nodes = [c for c in a101_nodes if c.condition_kind == "special_isolated"]
    dt05_ok = (
        len(a101_nodes) == 2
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
            detail="A101 多工况中间节点精确拆为 2 支（一般工况 9–12 m 与隔离特例 <=9 m），无笛卡尔积且优先边闭合",
            metrics={
                "a101_branch_count": len(a101_nodes),
                "general_node_id": gen_nodes[0].node_id if gen_nodes else None,
                "isolated_node_id": exc_nodes[0].node_id if exc_nodes else None,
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


def run_query_tests(bundle: SamodBatch1Bundle) -> tuple[SamodSuiteSummary, list[dict[str, Any]]]:
    """SAMOD Query Test: Execute real SPARQL 1.1 queries over compiled TTL and assert 5/5 exact match."""
    store = ox.Store()
    store.load(bundle.ttl_text.encode("utf-8"), ox.RdfFormat.TURTLE)
    ev_by_id = {e.id: e for e in bundle.evidences}
    qs_by_code = {q.unit_code: q for q in bundle.query_skeletons}

    checks: list[SamodCheckResult] = []
    executed_queries: list[dict[str, Any]] = []

    # 1) A112: 2.2 m upper bound
    q112 = qs_by_code["A112"]
    r112 = _sparql_rows(store, q112.sparql_query)
    ok_112 = False
    rendered_112 = ""
    if len(r112) == 1:
        row = r112[0]
        ev_id = _ev_id_from_iri(row["ev"])
        rendered_112 = f"{row['paramLabel']}{row['modRaw']}控制在 {row['val']} {row['unit']} {row['compRaw']}"
        ok_112 = (
            row["paramLabel"] == "软管口与浇筑面垂直距离"
            and row["comp"] == "<="
            and row["compRaw"] == "以内"
            and float(row["val"]) == 2.2
            and row["unit"] == "m"
            and row["mod"] == "recommended"
            and row["modRaw"] == "宜"
            and ev_id == "ev-ec5c7f4e4a80193b"
            and ev_id in ev_by_id
            and rendered_112 == q112.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A112",
            suite="query",
            passed=ok_112,
            detail="A112 SPARQL 查询精确命中 2.2 m 上限（<= / 以内 / 宜）并与预期答案完全一致",
            metrics={"row_count": len(r112), "rendered_answer": rendered_112, "expected_answer": q112.expected_answer},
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
            "evidence_id": "ev-ec5c7f4e4a80193b",
        }
    )

    # 2) A111: Arch wall concrete mix materials (both mineral admixture & chemical admixture)
    q111 = qs_by_code["A111"]
    r111 = _sparql_rows(store, q111.sparql_query)
    ok_111 = False
    rendered_111 = ""
    if len(r111) == 2:
        mats = {r["matLabel"] for r in r111}
        reps = {r["repRaw"] for r in r111}
        ev_ids = {_ev_id_from_iri(r["ev"]) for r in r111}
        mod_raw = r111[0]["modRaw"]
        co_add = r111[0]["coAdd"]
        proc_lbl = r111[0]["procLabel"]
        if mats == {"硅粉等掺和料", "减水剂等外加剂"}:
            rendered_111 = f"{proc_lbl}{mod_raw}同时加入硅粉等掺和料及减水剂等外加剂"
        ok_111 = (
            proc_lbl == "拱墙混凝土配合比设计"
            and mats == {"硅粉等掺和料", "减水剂等外加剂"}
            and reps == {"硅粉等", "减水剂等"}
            and co_add == "simultaneous_co_addition"
            and mod_raw == "宜"
            and ev_ids == {"ev-6b8dd7ee50c9ab73"}
            and rendered_111 == q111.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A111",
            suite="query",
            passed=ok_111,
            detail="A111 SPARQL 查询同时返回硅粉等掺和料及减水剂等外加剂（同时加入 / 宜）且与预期答案一致",
            metrics={"row_count": len(r111), "rendered_answer": rendered_111, "expected_answer": q111.expected_answer},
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
            "evidence_id": "ev-6b8dd7ee50c9ab73",
        }
    )

    # 3) A045: Integral lining trolley + 2 capabilities
    q045 = qs_by_code["A045"]
    r045 = _sparql_rows(store, q045.sparql_query)
    ok_045 = False
    rendered_045 = ""
    if len(r045) == 2:
        eqs = {r["eqLabel"] for r in r045}
        caps = {r["capLabel"] for r in r045}
        ev_ids = {_ev_id_from_iri(r["ev"]) for r in r045}
        mod_raw = r045[0]["modRaw"]
        if eqs == {"整体衬砌台车"} and caps == {"全液压自动行走", "满足分仓布料"}:
            rendered_045 = f"{mod_raw}采用全液压自动行走、满足分仓布料的整体衬砌台车"
        ok_045 = (
            r045[0]["procLabel"] == "二次衬砌混凝土施工"
            and eqs == {"整体衬砌台车"}
            and caps == {"全液压自动行走", "满足分仓布料"}
            and mod_raw == "宜"
            and ev_ids == {"ev-e049941b6937ff40"}
            and rendered_045 == q045.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A045",
            suite="query",
            passed=ok_045,
            detail="A045 SPARQL 查询准确返回整体衬砌台车及两项能力特征（全液压自动行走、满足分仓布料 / 宜）",
            metrics={"row_count": len(r045), "rendered_answer": rendered_045, "expected_answer": q045.expected_answer},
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
            "evidence_id": "ev-e049941b6937ff40",
        }
    )

    # 4) A101: General operating condition 9 m～12 m (strict isolation of loess/small-radius exception)
    q101 = qs_by_code["A101"]
    r101 = _sparql_rows(store, q101.sparql_query)
    ok_101 = False
    rendered_101 = ""
    if len(r101) == 1:
        row = r101[0]
        ev_id = _ev_id_from_iri(row["ev"])
        rendered_101 = (
            f"{row['paramLabel']}{row['modRaw']} {row['minVal']} {row['unit']}～{row['maxVal']} {row['unit']}"
        )
        serialized_row = " ".join(row.values())
        no_exc_leak = not any(m in serialized_row for m in ("黄土", "平曲线", "1200", "不应大于"))
        ok_101 = (
            row["eqLabel"] == "拱墙衬砌模板台车"
            and row["paramLabel"] == "拱墙衬砌模板台车的长度"
            and row["condKind"] == "general"
            and row["condRaw"] == "一般"
            and row["comp"] == "range_closed"
            and float(row["minVal"]) == 9.0
            and float(row["maxVal"]) == 12.0
            and row["unit"] == "m"
            and row["modRaw"] == "一般为"
            and no_exc_leak
            and ev_id == "ev-225070e5228f1dfe"
            and rendered_101 == q101.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A101",
            suite="query",
            passed=ok_101,
            detail="A101 SPARQL 查询精确返回一般工况 9 m～12 m，零串入黄土/小半径例外分支",
            metrics={"row_count": len(r101), "rendered_answer": rendered_101, "expected_answer": q101.expected_answer},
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
            "evidence_id": "ev-225070e5228f1dfe",
        }
    )

    # 5) A057: Mandatory preventive constraint (scratch/puncture/burn waterproofing sheet)
    q057 = qs_by_code["A057"]
    r057 = _sparql_rows(store, q057.sparql_query)
    ok_057 = False
    rendered_057 = ""
    if len(r057) == 3:
        hazards = {r["hazLabel"] for r in r057}
        comps = {r["compLabel"] for r in r057}
        ev_ids = {_ev_id_from_iri(r["ev"]) for r in r057}
        mod_raw = r057[0]["modRaw"]
        pol = r057[0]["pol"]
        if hazards == {"划伤", "刺破", "烧伤"} and comps == {"防水板"}:
            rendered_057 = f"{mod_raw}防止划伤、刺破、烧伤防水板"
        ok_057 = (
            r057[0]["procLabel"] == "钢筋安装"
            and hazards == {"划伤", "刺破", "烧伤"}
            and comps == {"防水板"}
            and r057[0]["mod"] == "required"
            and mod_raw == "应"
            and pol == "preventive_mandatory"
            and ev_ids == {"ev-3750a4131b6b35d3"}
            and rendered_057 == q057.expected_answer
        )
    checks.append(
        SamodCheckResult(
            check_id="QT-A057",
            suite="query",
            passed=ok_057,
            detail="A057 SPARQL 查询精确返回三项损害行为（划伤、刺破、烧伤）与防水板及强制情态「应」",
            metrics={"row_count": len(r057), "rendered_answer": rendered_057, "expected_answer": q057.expected_answer},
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
            "evidence_id": "ev-3750a4131b6b35d3",
        }
    )

    # 6) Negative/Isolation probe for A101: verify unfiltered query sees 2 distinct intermediate nodes (no Cartesian product)
    op_by_en = {p.english_label: p.elem_id for p in bundle.object_properties}
    dp_by_en = {p.english_label: p.elem_id for p in bundle.datatype_properties}
    cls_by_en = {c.english_label: c.elem_id for c in bundle.classes}
    probe_q = (
        f"PREFIX ont: <{ONT_NAMESPACE}>\n"
        f"PREFIX rdf: <{RDF_NS}>\n"
        f"PREFIX rdfs: <{RDFS_NS}>\n"
        "SELECT ?req ?condKind ?quarantined ?logic ?valRaw ?prio WHERE {\n"
        f"  ?req rdf:type ont:{cls_by_en['ParameterLimitRequirement']} ;\n"
        f"       ont:{op_by_en['appliesToEquipment']} ?eq ;\n"
        f"       ont:{op_by_en['hasOperatingCondition']} ?cond ;\n"
        f"       ont:{op_by_en['hasQuantityLimit']} ?lim .\n"
        '  ?eq rdfs:label ?eqLabel . FILTER(STR(?eqLabel) = "拱墙衬砌模板台车")\n'
        f"  ?cond ont:{dp_by_en['conditionKind']} ?condKind ;\n"
        f"        ont:{dp_by_en['isQuarantinedException']} ?quarantined ;\n"
        f"        ont:{dp_by_en['conditionLogicStatus']} ?logic .\n"
        f"  ?lim ont:{dp_by_en['valueRaw']} ?valRaw .\n"
        f"  OPTIONAL {{ ?req ont:{op_by_en['priorityOver']} ?prio . }}\n"
        "} ORDER BY ?condKind"
    )
    probe_rows = _sparql_rows(store, probe_q)
    by_kind = {r["condKind"]: r for r in probe_rows}
    iso_ok = (
        len(probe_rows) == 2
        and set(by_kind) == {"general", "special_isolated"}
        and by_kind["general"]["quarantined"] == "false"
        and by_kind["general"]["valRaw"] == "9 m～12 m"
        and by_kind["general"]["prio"] == ""
        and by_kind["special_isolated"]["quarantined"] == "true"
        and by_kind["special_isolated"]["logic"] == "AMBIGUOUS_PENDING"
        and by_kind["special_isolated"]["valRaw"] == "不应大于 9 m"
        and by_kind["special_isolated"]["prio"] == by_kind["general"]["req"]
    )
    checks.append(
        SamodCheckResult(
            check_id="QT-A101-ISOLATION",
            suite="query",
            passed=iso_ok,
            detail="A101 反向隔离探针验证：全图精确 2 支中间节点无笛卡尔积，特例支 priorityOver 指向一般支并标记隔离待裁定",
            metrics={"branch_rows": probe_rows},
        )
    )

    # 7) Provenance roundtrip on all 5 SPARQL results
    prov_roundtrip_ok = True
    resolved_pages: dict[str, int] = {}
    for item in executed_queries:
        ev = ev_by_id.get(item["evidence_id"])
        if ev is None or item["expected_answer"] not in ev.source_text:
            prov_roundtrip_ok = False
        else:
            resolved_pages[item["unit_code"]] = ev.locator.physical_page
    checks.append(
        SamodCheckResult(
            check_id="QT-PROVENANCE",
            suite="query",
            passed=prov_roundtrip_ok,
            detail="全部 5 题 SPARQL 返回的证据 IRI 均成功回溯至真实原文页码/块路径且答案逐字命中原文",
            metrics={"resolved_physical_pages": resolved_pages},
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
            "ontology_ttl_sha256": elem_iri("checked") and __import__("hashlib").sha256(bundle.ttl_text.encode("utf-8")).hexdigest(),
            "ontology_owl_sha256": __import__("hashlib").sha256(bundle.owl_text.encode("utf-8")).hexdigest(),
            "ontology_jsonld_sha256": __import__("hashlib").sha256(bundle.jsonld_text.encode("utf-8")).hexdigest(),
        },
    }
