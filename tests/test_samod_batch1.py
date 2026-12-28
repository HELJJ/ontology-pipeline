"""SAMOD Batch 1 (5 locked CQs, O4-O9) automated Model, Data, Query, mutation regression, and 8546 tests.

Strictly offline: monkeypatches httpx to forbid any external LLM/network request and
asserts zero mutation to historical O3 caches (`o3_trial_v1..v4`, `o3_trial_v3_rerun`).
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import httpx
import pyoxigraph as ox
import pytest

from scripts.run_samod_batch1 import run_pipeline
from src.ontology.samod_batch1.builder import (
    ROOT,
    SamodBatch1Bundle,
    _compile_rdf,
    build_samod_batch1,
    resolve_o2_dir,
    resolve_o3_runs_root,
    snapshot_o3_history,
)
from src.ontology.samod_batch1.tests_runner import (
    MANUFACTURER_MODEL_RE,
    run_all_samod_tests,
    run_data_tests,
    run_model_tests,
    run_query_tests,
)
from src.ontology.samod_batch1.workbench_adapter import (
    build_workbench_8546_payload,
    validate_workbench_8546_payload,
)


def _recompile_with_assertions(
    bundle: SamodBatch1Bundle, new_assertions: tuple
) -> SamodBatch1Bundle:
    ttl, owl, jsonld, n = _compile_rdf(
        bundle.metadata,
        bundle.classes,
        bundle.object_properties,
        bundle.datatype_properties,
        bundle.instances,
        new_assertions,
    )
    return replace(
        bundle,
        assertions=new_assertions,
        ttl_text=ttl,
        owl_text=owl,
        jsonld_text=jsonld,
        triple_count=n,
    )


def _failed_check_ids(report: dict) -> set[str]:
    return {
        c["check_id"]
        for s in report["suites"].values()
        for c in s["checks"]
        if not c["passed"]
    }


@pytest.fixture()
def offline_bundle(monkeypatch, tmp_path):
    """Build SAMOD Batch 1 in an isolated tmp_path with network strictly blocked."""

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network/LLM call during offline SAMOD Batch 1 verification")

    monkeypatch.setattr(httpx.Client, "post", forbidden)
    monkeypatch.setattr(httpx.Client, "get", forbidden)
    monkeypatch.setattr(httpx.Client, "send", forbidden)
    monkeypatch.setattr(httpx.Client, "stream", forbidden)

    try:
        resolve_o3_runs_root(ROOT)
        resolve_o2_dir(ROOT)
    except FileNotFoundError as exc:
        pytest.skip(str(exc))

    return build_samod_batch1(out_dir=tmp_path, write_outputs=True)


def test_samod_model_test_suite(offline_bundle):
    """SAMOD Model Test: TBox acyclicity, elem_id & node closure, O2 v0.8 anchors, intermediate nodes, RDF parity."""
    res = run_model_tests(offline_bundle)
    assert res.passed is True
    assert res.failed_checks == 0
    by_id = {c.check_id: c for c in res.checks}
    assert set(by_id) == {"MT-01", "MT-02", "MT-03", "MT-04", "MT-05"}
    for check in res.checks:
        assert check.passed is True, f"{check.check_id} failed: {check.metrics}"

    assert offline_bundle.metadata.release_stage == "experimental"
    assert offline_bundle.metadata.batch_tag == "samod_batch1"
    for qs in offline_bundle.query_skeletons:
        assert qs.uses_intermediate_node is True
        assert all(eid.startswith(("el-cls-", "el-op-", "el-dp-")) for eid in qs.target_elem_ids)
        assert all(nid.startswith("cnd-") for nid in qs.intermediate_node_ids)


def test_samod_data_test_suite(offline_bundle):
    """SAMOD Data Test: ABox domain/range/XSD, verbatim spans+bbox, zero vendor models, cross-layer parity."""
    res = run_data_tests(offline_bundle)
    assert res.passed is True
    assert res.failed_checks == 0
    by_id = {c.check_id: c for c in res.checks}
    assert set(by_id) == {"DT-01", "DT-02", "DT-03", "DT-04", "DT-05", "DT-06"}
    for check in res.checks:
        assert check.passed is True, f"{check.check_id} failed: {check.metrics}"

    # Negative sanity check on the manufacturer/model regex guard itself
    assert MANUFACTURER_MODEL_RE.search("中铁装备重工股份有限公司") is not None
    assert MANUFACTURER_MODEL_RE.search("TZ-1200型衬砌台车") is not None
    assert MANUFACTURER_MODEL_RE.search("整体衬砌台车") is None
    assert MANUFACTURER_MODEL_RE.search("拱墙衬砌模板台车") is None


def test_samod_query_test_suite_5_of_5(offline_bundle):
    """SAMOD Query Test: Real pyoxigraph SPARQL 1.1 queries return 5/5 exact matches + A101 exception isolation."""
    res, executed = run_query_tests(offline_bundle)
    assert res.passed is True
    assert res.failed_checks == 0
    assert len(executed) == 5
    assert all(q["passed"] is True for q in executed)

    by_code = {q["unit_code"]: q for q in executed}

    assert by_code["A112"]["rendered_answer"] == "软管口与浇筑面垂直距离宜控制在 2.2 m 以内"
    assert by_code["A112"]["sparql_rows"][0]["comp"] == "<="
    assert float(by_code["A112"]["sparql_rows"][0]["val"]) == 2.2
    assert by_code["A112"]["sparql_rows"][0]["unit"] == "m"

    assert by_code["A111"]["rendered_answer"] == "拱墙混凝土配合比设计宜同时加入硅粉等掺和料及减水剂等外加剂"
    assert {(r["matLabel"], r["repRaw"]) for r in by_code["A111"]["sparql_rows"]} == {
        ("硅粉等掺和料", "硅粉等"),
        ("减水剂等外加剂", "减水剂等"),
    }

    assert by_code["A045"]["rendered_answer"] == "宜采用全液压自动行走、满足分仓布料的整体衬砌台车"
    assert {r["capLabel"] for r in by_code["A045"]["sparql_rows"]} == {
        "全液压自动行走",
        "满足分仓布料",
    }

    assert by_code["A101"]["rendered_answer"] == "拱墙衬砌模板台车的长度一般为 9 m～12 m"
    assert len(by_code["A101"]["sparql_rows"]) == 1
    assert by_code["A101"]["sparql_rows"][0]["condKind"] == "general"
    assert by_code["A101"]["sparql_rows"][0]["mod"] == "unspecified"
    assert float(by_code["A101"]["sparql_rows"][0]["minVal"]) == 9.0
    assert float(by_code["A101"]["sparql_rows"][0]["maxVal"]) == 12.0

    assert by_code["A057"]["rendered_answer"] == "应防止划伤、刺破、烧伤防水板"
    assert {r["hazLabel"] for r in by_code["A057"]["sparql_rows"]} == {"划伤", "刺破", "烧伤"}
    assert {r["compLabel"] for r in by_code["A057"]["sparql_rows"]} == {"防水板"}


def test_p1_regression_delete_priority_over_fails_and_blocks_8546(offline_bundle):
    """P1-1 regression: deleting A101 priorityOver fails overall AND marks 8546 invalid/failed/blocked."""
    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    filtered = tuple(
        a for a in offline_bundle.assertions if pred_name[a.predicate_elem_id] != "priorityOver"
    )
    assert len(filtered) == len(offline_bundle.assertions) - 1
    mutated = _recompile_with_assertions(offline_bundle, filtered)
    rep = run_all_samod_tests(mutated)

    assert rep["overall_passed"] is False
    fails = _failed_check_ids(rep)
    assert "QT-A101-ISOLATION" in fails
    assert "DT-05" in fails

    payload = build_workbench_8546_payload(mutated, rep)
    assert payload["build"]["status"] == "invalid"
    assert payload["build"]["stage"] == "validation"
    assert "export" not in payload["build"]["completed"]
    assert payload["report"]["reports"]["validation"] == "failed"
    assert payload["report"]["reports"]["blocked"]
    export_stage = next(o for o in payload["report"]["outputs"] if o["stage"] == "export")
    assert export_stage["items"] == []
    val_stage = next(o for o in payload["report"]["outputs"] if o["stage"] == "validation")
    error_targets = {r["target"] for r in val_stage["items"] if r["severity"] == "error"}
    assert "QT-A101-ISOLATION" in error_targets
    assert "DT-05" in error_targets

    check = validate_workbench_8546_payload(payload)
    assert check["contract_valid"] is True
    assert check["validation_status"] == "failed"
    assert check["build_status"] == "invalid"
    assert check["export_blocked"] is True

    # Ensure validator rejects any payload that tries to show failed checks as succeeded/passed
    payload["build"]["status"] = "succeeded"
    payload["report"]["reports"]["validation"] = "passed"
    with pytest.raises(ValueError, match="Inconsistent verdict"):
        validate_workbench_8546_payload(payload)


def test_p1_regression_material_example_swap_and_modality_mutations(offline_bundle):
    """P1-2 regression: swapping A111 material examples or mutating A111/A045/A101 modality must fail."""
    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    # 1) Swap representativeExampleRaw between 硅粉等掺和料 and 减水剂等外加剂
    swapped = tuple(
        a.model_copy(
            update={"literal_value": {"硅粉等": "减水剂等", "减水剂等": "硅粉等"}[a.literal_value]}
        )
        if pred_name[a.predicate_elem_id] == "representativeExampleRaw"
        else a
        for a in offline_bundle.assertions
    )
    rep_swap = run_all_samod_tests(_recompile_with_assertions(offline_bundle, swapped))
    assert rep_swap["overall_passed"] is False
    assert "QT-A111" in _failed_check_ids(rep_swap)

    # 2) Mutate modalityLevel -> "required" on A111, A045, and A101 general branch
    req_by_cq = {c.cq_id: c.elem_id for c in offline_bundle.condition_nodes if c.cq_id}
    for code, cq_id in (
        ("A111", "cq-65e09a25df01ed95"),
        ("A045", "cq-14a8fbe88f2942d9"),
        ("A101", "cq-e5c74a8fd695bdcc"),
    ):
        target_req = req_by_cq[cq_id]
        mut_ax = tuple(
            a.model_copy(update={"literal_value": "required"})
            if a.subject_elem_id == target_req and pred_name[a.predicate_elem_id] == "modalityLevel"
            else a
            for a in offline_bundle.assertions
        )
        rep_mod = run_all_samod_tests(_recompile_with_assertions(offline_bundle, mut_ax))
        assert rep_mod["overall_passed"] is False, f"modality mutation on {code} was not caught"
        fails = _failed_check_ids(rep_mod)
        assert f"QT-{code}" in fails
        assert "DT-05" in fails


def test_p1_regression_a101_special_99_and_a112_isolated_condition_attach(offline_bundle):
    """P1-3 regression: A101 special limit 9->99 and A112 pointing to A101 isolated condition must fail."""
    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    ins_by_label = {i.label: i.elem_id for i in offline_bundle.instances}
    a101_exc_lim_id = ins_by_label["不应大于 9 m（特殊工况隔离限值）"]
    a101_exc_cond_id = ins_by_label["黄土隧道及平曲线半径小于 1200 m 的隧道（待裁定隔离边界）"]
    a112_req_id = next(c.elem_id for c in offline_bundle.condition_nodes if c.unit_id == "cc4aa4ac-112")

    # 1) Mutate A101 special isolated numericValue 9 -> 99.0 while keeping valueRaw unchanged
    mut_99 = tuple(
        a.model_copy(update={"literal_value": 99.0})
        if a.subject_elem_id == a101_exc_lim_id and pred_name[a.predicate_elem_id] == "numericValue"
        else a
        for a in offline_bundle.assertions
    )
    rep_99 = run_all_samod_tests(_recompile_with_assertions(offline_bundle, mut_99))
    assert rep_99["overall_passed"] is False
    fails_99 = _failed_check_ids(rep_99)
    assert "DT-05" in fails_99
    assert "QT-A101-ISOLATION" in fails_99

    # 2) Re-link A112 hasOperatingCondition to A101's isolated special condition
    mut_attach = tuple(
        a.model_copy(update={"object_elem_id": a101_exc_cond_id})
        if a.subject_elem_id == a112_req_id
        and pred_name[a.predicate_elem_id] == "hasOperatingCondition"
        else a
        for a in offline_bundle.assertions
    )
    rep_attach = run_all_samod_tests(_recompile_with_assertions(offline_bundle, mut_attach))
    assert rep_attach["overall_passed"] is False
    fails_attach = _failed_check_ids(rep_attach)
    assert "DT-05" in fails_attach
    assert "QT-A112" in fails_attach


def test_p2_regression_bad_bbox_bad_node_bad_gold_and_empty_provenance(offline_bundle):
    """P2 regressions: tampered bbox, wrong intermediate node, wrong gold spec, and empty SPARQL rows must fail."""
    # 1) Tampered bbox on first assertion
    bad_bbox_asrt = offline_bundle.assertions[0].model_copy(
        update={
            "provenance": offline_bundle.assertions[0].provenance.model_copy(
                update={"bbox": (0.0, 0.0, 1.0, 1.0)}
            )
        }
    )
    rep_bbox = run_all_samod_tests(
        replace(offline_bundle, assertions=(bad_bbox_asrt,) + offline_bundle.assertions[1:])
    )
    assert rep_bbox["overall_passed"] is False
    assert "DT-02" in _failed_check_ids(rep_bbox)

    # 2) Wrong intermediate_node_ids on A112 query skeleton (swapped to A111's node)
    bad_node_qs = offline_bundle.query_skeletons[0].model_copy(
        update={"intermediate_node_ids": offline_bundle.query_skeletons[1].intermediate_node_ids}
    )
    rep_node = run_all_samod_tests(
        replace(
            offline_bundle,
            query_skeletons=(bad_node_qs,) + offline_bundle.query_skeletons[1:],
        )
    )
    assert rep_node["overall_passed"] is False
    assert "MT-02" in _failed_check_ids(rep_node)

    # 3) Tampered expected_structured_result on A112
    bad_gold_qs = offline_bundle.query_skeletons[0].model_copy(
        update={"expected_structured_result": {"comparator": ">"}}
    )
    rep_gold = run_all_samod_tests(
        replace(
            offline_bundle,
            query_skeletons=(bad_gold_qs,) + offline_bundle.query_skeletons[1:],
        )
    )
    assert rep_gold["overall_passed"] is False
    assert "QT-A112" in _failed_check_ids(rep_gold)

    # 4) Delete A112 numericValue -> empty SPARQL rows -> both QT-A112 and QT-PROVENANCE fail
    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    a112_lim_id = next(i.elem_id for i in offline_bundle.instances if "2.2 m 以内" in i.label)
    del_a112 = tuple(
        a
        for a in offline_bundle.assertions
        if not (
            a.subject_elem_id == a112_lim_id and pred_name[a.predicate_elem_id] == "numericValue"
        )
    )
    rep_empty = run_all_samod_tests(_recompile_with_assertions(offline_bundle, del_a112))
    assert rep_empty["overall_passed"] is False
    fails_empty = _failed_check_ids(rep_empty)
    assert "QT-A112" in fails_empty
    assert "QT-PROVENANCE" in fails_empty


def test_p1_regression_a101_special_parameter_replace_delete_and_double(offline_bundle):
    """P1 regression: replacing, deleting, or double-attaching A101 special constrainsParameter must fail."""
    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    a101_exc_req = next(
        c.elem_id
        for c in offline_bundle.condition_nodes
        if c.unit_id == "cc4aa4ac-101" and c.is_quarantined_exception
    )
    a112_req = next(
        c.elem_id for c in offline_bundle.condition_nodes if c.unit_id == "cc4aa4ac-112"
    )
    a112_param = next(
        a.object_elem_id
        for a in offline_bundle.assertions
        if a.subject_elem_id == a112_req and pred_name[a.predicate_elem_id] == "constrainsParameter"
    )
    target_idx = next(
        i
        for i, a in enumerate(offline_bundle.assertions)
        if a.subject_elem_id == a101_exc_req
        and pred_name[a.predicate_elem_id] == "constrainsParameter"
    )

    # 1) Replace A101 special parameter with A112 vertical distance
    replaced = (
        offline_bundle.assertions[:target_idx]
        + (offline_bundle.assertions[target_idx].model_copy(update={"object_elem_id": a112_param}),)
        + offline_bundle.assertions[target_idx + 1 :]
    )
    rep_rep = run_all_samod_tests(_recompile_with_assertions(offline_bundle, replaced))
    assert rep_rep["overall_passed"] is False
    assert {"DT-02", "DT-05", "QT-A101-ISOLATION"}.issubset(_failed_check_ids(rep_rep))

    # 2) Delete A101 special constrainsParameter
    deleted = (
        offline_bundle.assertions[:target_idx] + offline_bundle.assertions[target_idx + 1 :]
    )
    rep_del = run_all_samod_tests(_recompile_with_assertions(offline_bundle, deleted))
    assert rep_del["overall_passed"] is False
    assert {"DT-05", "QT-A101-ISOLATION"}.issubset(_failed_check_ids(rep_del))

    # 3) Double-attach a second parameter onto A101 special
    extra = offline_bundle.assertions[target_idx].model_copy(
        update={"assertion_id": "asrt-abcdef0123456789", "object_elem_id": a112_param}
    )
    rep_dbl = run_all_samod_tests(
        _recompile_with_assertions(offline_bundle, offline_bundle.assertions + (extra,))
    )
    assert rep_dbl["overall_passed"] is False
    assert {"DT-02", "DT-05", "QT-A101-ISOLATION"}.issubset(_failed_check_ids(rep_dbl))


def test_p1_regression_evidence_ownership_and_source_grounding(offline_bundle):
    """P1/P2 regression: misattributed assertion evidence, bad clause/page/quote, syncRadius, and joint swap must fail."""
    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    a101_cnd = next(
        c for c in offline_bundle.condition_nodes if c.unit_id == "cc4aa4ac-101" and not c.is_quarantined_exception
    )
    a112_lim_id = next(i.elem_id for i in offline_bundle.instances if "2.2 m 以内" in i.label)
    num_idx = next(
        i
        for i, a in enumerate(offline_bundle.assertions)
        if a.subject_elem_id == a112_lim_id and pred_name[a.predicate_elem_id] == "numericValue"
    )

    # 1) onlyId: change only evidence_ids of A112 2.2 assertion to A101
    only_id = (
        offline_bundle.assertions[:num_idx]
        + (offline_bundle.assertions[num_idx].model_copy(update={"evidence_ids": (a101_cnd.provenance.evidence_id,)}),)
        + offline_bundle.assertions[num_idx + 1 :]
    )
    rep_only = run_all_samod_tests(_recompile_with_assertions(offline_bundle, only_id))
    assert rep_only["overall_passed"] is False
    assert "DT-02" in _failed_check_ids(rep_only)

    # 2) citeBoth: change BOTH evidence_ids and provenance of A112 2.2 assertion to A101
    cite_both = (
        offline_bundle.assertions[:num_idx]
        + (
            offline_bundle.assertions[num_idx].model_copy(
                update={
                    "evidence_ids": (a101_cnd.provenance.evidence_id,),
                    "provenance": a101_cnd.provenance,
                }
            ),
        )
        + offline_bundle.assertions[num_idx + 1 :]
    )
    rep_both = run_all_samod_tests(_recompile_with_assertions(offline_bundle, cite_both))
    assert rep_both["overall_passed"] is False
    assert "DT-02" in _failed_check_ids(rep_both)

    # 3) wrongclause: tamper clause_no on first assertion provenance
    bad_clause = offline_bundle.assertions[0].model_copy(
        update={"provenance": offline_bundle.assertions[0].provenance.model_copy(update={"clause_no": "4.4"})}
    )
    rep_clause = run_all_samod_tests(
        replace(offline_bundle, assertions=(bad_clause,) + offline_bundle.assertions[1:])
    )
    assert rep_clause["overall_passed"] is False
    assert "DT-02" in _failed_check_ids(rep_clause)

    # 4) qpage & qquote: tamper A112 O4QuerySkeleton provenance page / quote_excerpt
    bad_qpage = offline_bundle.query_skeletons[0].model_copy(
        update={"provenance": offline_bundle.query_skeletons[0].provenance.model_copy(update={"physical_page": 1})}
    )
    rep_qpage = run_all_samod_tests(
        replace(offline_bundle, query_skeletons=(bad_qpage,) + offline_bundle.query_skeletons[1:])
    )
    assert rep_qpage["overall_passed"] is False
    assert {"DT-02", "QT-PROVENANCE"}.issubset(_failed_check_ids(rep_qpage))

    bad_qquote = offline_bundle.query_skeletons[0].model_copy(
        update={"provenance": offline_bundle.query_skeletons[0].provenance.model_copy(update={"quote_excerpt": "错误"})}
    )
    rep_qquote = run_all_samod_tests(
        replace(offline_bundle, query_skeletons=(bad_qquote,) + offline_bundle.query_skeletons[1:])
    )
    assert rep_qquote["overall_passed"] is False
    assert {"DT-02", "QT-PROVENANCE"}.issubset(_failed_check_ids(rep_qquote))

    # 5) syncRadius: change BOTH ConditionBindingNode and ABox conditionRaw from 1200 m to 900 m
    fake_cond = "黄土隧道及平曲线半径小于 900 m 的隧道"
    new_cnds = tuple(
        c.model_copy(update={"condition_raw": fake_cond})
        if c.unit_id == "cc4aa4ac-101" and c.is_quarantined_exception
        else c
        for c in offline_bundle.condition_nodes
    )
    new_ax = tuple(
        a.model_copy(update={"literal_value": fake_cond})
        if pred_name[a.predicate_elem_id] == "conditionRaw" and "1200" in str(a.literal_value)
        else a
        for a in offline_bundle.assertions
    )
    rep_sync = run_all_samod_tests(
        replace(_recompile_with_assertions(offline_bundle, new_ax), condition_nodes=new_cnds)
    )
    assert rep_sync["overall_passed"] is False
    assert {"DT-02", "QT-A101-ISOLATION"}.issubset(_failed_check_ids(rep_sync))

    # 6) joint: swap A111 material examples in BOTH ABox and expected_structured_result
    swapped_ax = tuple(
        a.model_copy(
            update={"literal_value": {"硅粉等": "减水剂等", "减水剂等": "硅粉等"}[a.literal_value]}
        )
        if pred_name[a.predicate_elem_id] == "representativeExampleRaw"
        else a
        for a in offline_bundle.assertions
    )
    swapped_qs = tuple(
        q.model_copy(
            update={
                "expected_structured_result": {
                    **q.expected_structured_result,
                    "material_examples": {"硅粉等掺和料": "减水剂等", "减水剂等外加剂": "硅粉等"},
                }
            }
        )
        if q.unit_code == "A111"
        else q
        for q in offline_bundle.query_skeletons
    )
    rep_joint = run_all_samod_tests(
        replace(_recompile_with_assertions(offline_bundle, swapped_ax), query_skeletons=swapped_qs)
    )
    assert rep_joint["overall_passed"] is False
    assert "QT-A111" in _failed_check_ids(rep_joint)


def test_p1_regression_failure_display_and_workbench_hit_counts(offline_bundle):
    """P1 regression: failed queries never report positive hit wording, full answer, or 5/5 queries_executed."""
    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    a112_lim_id = next(i.elem_id for i in offline_bundle.instances if "2.2 m 以内" in i.label)
    del_a112 = tuple(
        a
        for a in offline_bundle.assertions
        if not (
            a.subject_elem_id == a112_lim_id and pred_name[a.predicate_elem_id] == "numericValue"
        )
    )
    mut_empty = _recompile_with_assertions(offline_bundle, del_a112)
    rep_empty = run_all_samod_tests(mut_empty)

    q_checks = {c["check_id"]: c for c in rep_empty["suites"]["query_test"]["checks"]}
    assert q_checks["QT-A112"]["passed"] is False
    assert "精确命中" not in q_checks["QT-A112"]["detail"]
    assert q_checks["QT-PROVENANCE"]["passed"] is False
    assert "全部 5 题" not in q_checks["QT-PROVENANCE"]["detail"]

    payload = build_workbench_8546_payload(mut_empty, rep_empty)
    assert payload["report"]["reports"]["queries_executed"] == 4
    assert payload["report"]["reports"]["queries_attempted"] == 5
    q112_wb = next(
        q for q in payload["report"]["reports"]["queries"] if q["query"]["cq_id"] == "cq-9ca41c51bd5a258b"
    )
    assert q112_wb["status"] == "unanswered"
    assert q112_wb["answer"] == ""
    assert q112_wb["answers"] == []
    assert "查询命中并核验原文溯源" not in q112_wb["selection"]
    assert validate_workbench_8546_payload(payload)["contract_valid"] is True


def test_p1_regression_cli_failure_blocks_export_and_preserves_existing_rdf(monkeypatch, tmp_path):
    """P1 regression: failed CLI run exits non-zero, isolates diagnostics, never creates/overwrites formal RDF."""
    import hashlib
    import sys

    from scripts import run_samod_batch1 as cli
    from src.ontology.samod_batch1 import builder as bmod

    try:
        resolve_o3_runs_root(ROOT)
        resolve_o2_dir(ROOT)
    except FileNotFoundError as exc:
        pytest.skip(str(exc))

    orig_compile = bmod._compile_rdf

    def strip_priority(*args):
        meta, classes, ops, dps, instances, assertions = args
        pnames = {p.elem_id: p.english_label for p in (*ops, *dps)}
        stripped = tuple(a for a in assertions if pnames[a.predicate_elem_id] != "priorityOver")
        return orig_compile(meta, classes, ops, dps, instances, stripped)

    # Case A: Empty target directory -> no compiled RDF created, diagnostics isolated, CLI exits 1
    empty_dir = tmp_path / "empty-fail"
    monkeypatch.setattr(bmod, "_compile_rdf", strip_priority)
    monkeypatch.setattr(sys, "argv", ["run_samod_batch1", "--out-dir", str(empty_dir)])
    with pytest.raises(SystemExit) as exc_info:
        cli.main()
    assert exc_info.value.code == 1
    assert not (empty_dir / "compiled").exists()
    assert (empty_dir / "failed_diagnostics" / "samod_validation_report.json").is_file()
    assert (empty_dir / "failed_diagnostics" / "workbench_8546_payload.json").is_file()

    # Case B: Existing succeeded directory -> subsequent failed run preserves all 3 formal RDF SHA-256 unchanged
    rerun_dir = tmp_path / "rerun-preserve"
    monkeypatch.setattr(bmod, "_compile_rdf", orig_compile)
    ok_sum = cli.run_pipeline(rerun_dir)
    assert ok_sum["overall_passed"] is True
    assert ok_sum["formal_published"] is True
    rdf_files = ("ontology.ttl", "ontology.owl", "ontology.jsonld")
    before_hashes = {
        name: hashlib.sha256((rerun_dir / "compiled" / name).read_bytes()).hexdigest()
        for name in rdf_files
    }

    monkeypatch.setattr(bmod, "_compile_rdf", strip_priority)
    fail_sum = cli.run_pipeline(rerun_dir)
    assert fail_sum["overall_passed"] is False
    assert fail_sum["formal_published"] is False
    assert (rerun_dir / "failed_diagnostics" / "samod_validation_report.json").is_file()
    after_hashes = {
        name: hashlib.sha256((rerun_dir / "compiled" / name).read_bytes()).hexdigest()
        for name in rdf_files
    }
    assert after_hashes == before_hashes


def test_p1_regression_same_clause_other_span_and_same_branch_provenance(
    offline_bundle, monkeypatch, tmp_path
):
    """P1 regression: same-clause unrelated span, parameter span borrow, and A101 cross-branch span borrow must fail + block CLI."""
    import hashlib
    import sys

    from scripts import run_samod_batch1 as cli

    pred_name = {
        p.elem_id: p.english_label
        for p in (*offline_bundle.object_properties, *offline_bundle.datatype_properties)
    }
    a112_lim_id = next(i.elem_id for i in offline_bundle.instances if "2.2 m 以内" in i.label)
    a112_req_id = next(c.elem_id for c in offline_bundle.condition_nodes if c.unit_id == "cc4aa4ac-112")
    a101_exc_lim_id = next(i.elem_id for i in offline_bundle.instances if "不应大于 9 m" in i.label)
    a101_gen_lim_id = next(i.elem_id for i in offline_bundle.instances if "9 m～12 m" in i.label)

    i112_val = next(
        i
        for i, a in enumerate(offline_bundle.assertions)
        if a.subject_elem_id == a112_lim_id and pred_name[a.predicate_elem_id] == "numericValue"
    )
    i112_param = next(
        i
        for i, a in enumerate(offline_bundle.assertions)
        if a.subject_elem_id == a112_req_id and pred_name[a.predicate_elem_id] == "constrainsParameter"
    )
    i101_exc_val = next(
        i
        for i, a in enumerate(offline_bundle.assertions)
        if a.subject_elem_id == a101_exc_lim_id and pred_name[a.predicate_elem_id] == "numericValue"
    )
    i101_gen_max = next(
        i
        for i, a in enumerate(offline_bundle.assertions)
        if a.subject_elem_id == a101_gen_lim_id and pred_name[a.predicate_elem_id] == "maxValue"
    )

    # 1) sameClause: A112 2.2 points to [6,16) "输送管端部宜连接软管"
    p112 = offline_bundle.assertions[i112_val].provenance
    ax_same_clause = (
        offline_bundle.assertions[:i112_val]
        + (
            offline_bundle.assertions[i112_val].model_copy(
                update={"provenance": p112.model_copy(update={"span": (6, 16), "quote_excerpt": "输送管端部宜连接软管"})}
            ),
        )
        + offline_bundle.assertions[i112_val + 1 :]
    )
    rep_sc = run_all_samod_tests(replace(offline_bundle, assertions=ax_same_clause))
    assert rep_sc["overall_passed"] is False
    assert {"DT-02", "DT-05"}.issubset(_failed_check_ids(rep_sc))

    # 2) otherSpan: A112 2.2 borrows parameter name span [17,28) "软管口与浇筑面垂直距离"
    ax_other = (
        offline_bundle.assertions[:i112_val]
        + (
            offline_bundle.assertions[i112_val].model_copy(
                update={"provenance": offline_bundle.assertions[i112_param].provenance}
            ),
        )
        + offline_bundle.assertions[i112_val + 1 :]
    )
    rep_os = run_all_samod_tests(replace(offline_bundle, assertions=ax_other))
    assert rep_os["overall_passed"] is False
    assert "DT-02" in _failed_check_ids(rep_os)

    # 3) sameBranch: A101 special <=9 m borrows general branch [21,29) "9 m～12 m"
    ax_sb = (
        offline_bundle.assertions[:i101_exc_val]
        + (
            offline_bundle.assertions[i101_exc_val].model_copy(
                update={"provenance": offline_bundle.assertions[i101_gen_max].provenance}
            ),
        )
        + offline_bundle.assertions[i101_exc_val + 1 :]
    )
    rep_sb = run_all_samod_tests(replace(offline_bundle, assertions=ax_sb))
    assert rep_sb["overall_passed"] is False
    assert {"DT-02", "DT-05"}.issubset(_failed_check_ids(rep_sb))

    # 4) Real CLI test with sameClause injected: empty dir publishes no RDF & exits 1; existing dir preserves SHA-256
    orig_build = cli.build_samod_batch1

    def build_with_same_clause(*args, **kwargs):
        b = orig_build(*args, **kwargs)
        return replace(b, assertions=ax_same_clause)

    empty_dir = tmp_path / "cli-sameclause-empty"
    monkeypatch.setattr(cli, "build_samod_batch1", build_with_same_clause)
    monkeypatch.setattr(sys, "argv", ["run_samod_batch1", "--out-dir", str(empty_dir)])
    with pytest.raises(SystemExit) as exc_info:
        cli.main()
    assert exc_info.value.code == 1
    assert not (empty_dir / "compiled").exists()
    assert (empty_dir / "failed_diagnostics" / "samod_validation_report.json").is_file()

    exist_dir = tmp_path / "cli-sameclause-existing"
    monkeypatch.setattr(cli, "build_samod_batch1", orig_build)
    assert cli.run_pipeline(exist_dir)["overall_passed"] is True
    rdf_files = ("ontology.ttl", "ontology.owl", "ontology.jsonld")
    before = {f: hashlib.sha256((exist_dir / "compiled" / f).read_bytes()).hexdigest() for f in rdf_files}

    monkeypatch.setattr(cli, "build_samod_batch1", build_with_same_clause)
    res_fail = cli.run_pipeline(exist_dir)
    assert res_fail["overall_passed"] is False
    assert res_fail["formal_published"] is False
    after = {f: hashlib.sha256((exist_dir / "compiled" / f).read_bytes()).hexdigest() for f in rdf_files}
    assert after == before


def test_p1_regression_per_cq_provenance_attribution_no_collateral_damage(offline_bundle):
    """P1 regression: qpage/qquote/qbox must fail ONLY the affected CQ, sync 8546 count to 4/5, and not harm other 4 CQs."""
    q0 = offline_bundle.query_skeletons[0]
    cases = (
        ("qpage", q0.model_copy(update={"provenance": q0.provenance.model_copy(update={"physical_page": 1})})),
        ("qquote", q0.model_copy(update={"provenance": q0.provenance.model_copy(update={"quote_excerpt": "错误"})})),
        ("qbox", q0.model_copy(update={"provenance": q0.provenance.model_copy(update={"bbox": (0.0, 0.0, 1.0, 1.0)})})),
    )
    for label, mutated_q0 in cases:
        mut_bundle = replace(
            offline_bundle,
            query_skeletons=(mutated_q0,) + offline_bundle.query_skeletons[1:],
        )
        rep = run_all_samod_tests(mut_bundle)
        assert rep["overall_passed"] is False, label
        assert rep["cq_passed_count"] == 4, label
        assert rep["cq_pass_ratio"] == "4/5", label
        fails = _failed_check_ids(rep)
        assert {"DT-02", "QT-A112", "QT-PROVENANCE"}.issubset(fails), (label, fails)
        for other_code in ("A111", "A045", "A101", "A057"):
            assert f"QT-{other_code}" not in fails, (label, other_code)

        payload = build_workbench_8546_payload(mut_bundle, rep)
        check = validate_workbench_8546_payload(payload)
        assert check["contract_valid"] is True
        assert check["queries_answered"] == 4
        assert payload["report"]["reports"]["queries_executed"] == 4
        assert payload["report"]["reports"]["queries_attempted"] == 5
        assert payload["build"]["status"] == "invalid"
        assert payload["report"]["reports"]["validation"] == "failed"

        by_cq = {q["query"]["cq_id"]: q for q in payload["report"]["reports"]["queries"]}
        a112 = by_cq["cq-9ca41c51bd5a258b"]
        assert a112["status"] == "unanswered"
        assert a112["answer"] == ""
        assert a112["answers"] == []
        assert "查询验证未通过" in a112["selection"]
        for other_cq in (
            "cq-65e09a25df01ed95",
            "cq-14a8fbe88f2942d9",
            "cq-e5c74a8fd695bdcc",
            "cq-3def0de2167ae3d2",
        ):
            assert by_cq[other_cq]["status"] == "answered", (label, other_cq)
            assert by_cq[other_cq]["answer"], (label, other_cq)

    # P2: missing query skeleton produces clean invalid diagnostic payload without raising ValueError
    missing_bundle = replace(offline_bundle, query_skeletons=offline_bundle.query_skeletons[1:])
    rep_miss = run_all_samod_tests(missing_bundle)
    assert rep_miss["overall_passed"] is False
    payload_miss = build_workbench_8546_payload(missing_bundle, rep_miss)
    assert validate_workbench_8546_payload(payload_miss)["validation_status"] == "failed"


def test_workbench_8546_payload_and_graph_studio_contract(offline_bundle, tmp_path):
    """Verify 8546 Report payload contract + real GraphStudio TS panorama/concepts/scopedReport execution."""
    report_all = run_all_samod_tests(offline_bundle)
    payload = build_workbench_8546_payload(offline_bundle, report_all)
    check = validate_workbench_8546_payload(payload)

    assert check["contract_valid"] is True
    assert check["queries_answered"] == 5
    assert check["validation_status"] == "passed"
    assert check["build_status"] == "succeeded"
    assert check["export_blocked"] is False
    assert check["tbox_class_count"] == len(offline_bundle.classes)
    assert check["abox_instance_count"] == len(offline_bundle.instances)

    # Verify directly against real 8546 frontend modules via Node.js when sibling worktree is available
    web_ont_dir = (
        ROOT.parent / "feat-ontology-graph-studio" / "apps" / "workbench-web" / "src" / "ontology"
    )
    if (web_ont_dir / "instancePanorama.ts").is_file() and (web_ont_dir / "model.ts").is_file():
        payload_path = tmp_path / "wb_payload.json"
        payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        js = (
            'import { readFileSync } from "node:fs";\n'
            f'import {{ scopedReport, concepts, citeKey }} from "{(web_ont_dir / "model.ts").as_uri()}";\n'
            f'import {{ panorama }} from "{(web_ont_dir / "instancePanorama.ts").as_uri()}";\n'
            f'const data = JSON.parse(readFileSync({json.dumps(str(payload_path))}, "utf8"));\n'
            "const rep = data.report;\n"
            "const scope = data.build.request.documents;\n"
            'if (!scopedReport(rep, scope, false)) throw new Error("scopedReport failed");\n'
            'const tbox = rep.outputs.find(o => o.stage === "tbox").items;\n'
            'const abox = rep.outputs.find(o => o.stage === "abox").items;\n'
            "const tree = concepts(tbox);\n"
            "if (tree.length < 15) throw new Error('concept tree too small: ' + tree.length);\n"
            'const labels = new Map([...tbox, ...abox].filter(r => r.predicate === "rdfs:label").map(r => [r.subject, r.object]));\n'
            "const name = id => labels.get(id) ?? id;\n"
            "const mats = new Map(rep.materials.map(m => [citeKey(m), m.unit]));\n"
            'const pages = cs => [...new Set(cs.flatMap(c => mats.get(citeKey(c))?.sources.map(s => s.physical_page) ?? []))].join("、");\n'
            "const aboxIds = [...new Set(abox.map(r => r.subject))];\n"
            "const facts = id => abox.filter(r => r.subject === id);\n"
            "const desktop = panorama({ ids: aboxIds, facts, name, pages, citeKey, narrow: false });\n"
            "const narrow = panorama({ ids: aboxIds, facts, name, pages, citeKey, narrow: true });\n"
            'if (desktop.nodes.filter(n => n.kind === "entity").length !== aboxIds.length) throw new Error("desktop missing cards");\n'
            'if (narrow.nodes.filter(n => n.kind === "entity").length !== aboxIds.length) throw new Error("narrow missing cards");\n'
            'if (desktop.nodes.filter(n => n.kind === "type").length === 0) throw new Error("desktop missing type hubs");\n'
            'if (desktop.nodes.filter(n => n.kind === "proof").length === 0) throw new Error("desktop missing proof hubs");\n'
            'if (narrow.nodes.filter(n => n.kind === "type").length !== 0 || narrow.lines.length !== 0) throw new Error("narrow should inline hubs");\n'
            "console.log(JSON.stringify({ ok: true, treeCount: tree.length, aboxCards: aboxIds.length, desktopTypes: desktop.nodes.filter(n => n.kind === 'type').length, desktopProofs: desktop.nodes.filter(n => n.kind === 'proof').length, desktopLines: desktop.lines.length }));\n"
        )
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", js],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, f"8546 TS GraphStudio check failed: {proc.stderr}"
        out = json.loads(proc.stdout.strip())
        assert out["ok"] is True
        assert out["aboxCards"] == len(offline_bundle.instances)


def test_cli_pipeline_e2e_and_history_immutability(monkeypatch, tmp_path):
    """Run full CLI pipeline into tmp_path and confirm outputs + zero mutation to O3 history."""

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network/LLM call during CLI E2E run")

    monkeypatch.setattr(httpx.Client, "post", forbidden)
    monkeypatch.setattr(httpx.Client, "send", forbidden)

    try:
        runs_root = resolve_o3_runs_root(ROOT)
        resolve_o2_dir(ROOT)
    except FileNotFoundError as exc:
        pytest.skip(str(exc))

    before = snapshot_o3_history(runs_root)
    summary = run_pipeline(tmp_path)
    after = snapshot_o3_history(runs_root)

    assert before == after
    assert summary["overall_passed"] is True
    assert summary["cq_pass_ratio"] == "5/5"
    assert summary["model_test"]["passed"] is True
    assert summary["data_test"]["passed"] is True
    assert summary["query_test"]["passed"] is True
    assert summary["workbench_8546"]["contract_valid"] is True

    for rel in (
        "batch_metadata.json",
        "ir/evidence.jsonl",
        "o4/o4_query_skeletons.json",
        "o4/condition_nodes.jsonl",
        "tbox/classes.jsonl",
        "tbox/object_properties.jsonl",
        "tbox/datatype_properties.jsonl",
        "abox/instances.jsonl",
        "abox/assertions.jsonl",
        "compiled/ontology.ttl",
        "compiled/ontology.owl",
        "compiled/ontology.jsonld",
        "validation/samod_validation_report.json",
        "workbench_8546/workbench_8546_payload.json",
        "workbench_8546/queries.json",
        "workbench_8546/contract_check.json",
    ):
        p = Path(tmp_path) / rel
        assert p.is_file() and p.stat().st_size > 0, f"Missing or empty output: {rel}"


def _check_isolated_failure(bundle, code, attempts=5):
    report = run_all_samod_tests(bundle)
    assert not report["overall_passed"] and report["cq_pass_ratio"] == "4/5"
    assert {"DT-02", f"QT-{code}", "QT-PROVENANCE"} <= set(_failed_check_ids(report))
    results = report["executed_queries"]
    assert len(results) == report["cq_total_count"] == 5
    assert [q["unit_code"] for q in results if not q["passed"]] == [code]
    bad = next(q for q in results if q["unit_code"] == code)
    assert not bad["rendered_answer"] and not bad["provenance_ok"]
    payload = build_workbench_8546_payload(bundle, report)
    assert validate_workbench_8546_payload(payload)["export_blocked"]
    view = payload["report"]["reports"]
    assert view["queries_attempted"] == attempts
    assert view["queries_executed"] == view["queries_passed"] == 4
    assert len(view["queries"]) == 5
    for q in view["queries"]:
        if q["query"]["cq_id"] == bad["cq_id"]:
            assert (
                q["status"] == "unanswered" and not q["answer"] and q["answers"] == []
            )
            assert "查询命中并核验" not in q["selection"]
        else:
            assert q["status"] == "answered" and q["answer"] == q["expected_answer"]


def test_all_assertion_citations(offline_bundle):
    """Every distinct citation substitution, including unchanged RDF and same-clause swaps."""
    from src.ontology.samod_batch1.grounding import grounding_errors

    b = offline_bundle
    owners = {q.provenance.evidence_id: q.unit_code for q in b.query_skeletons}
    refs = {a.provenance for a in b.assertions}
    assert len(refs) == 30
    assert len(b.assertions) == 96
    assert {a.predicate_elem_id for a in b.assertions} == {
        p.elem_id for p in (*b.object_properties, *b.datatype_properties)
    }
    for i, a in enumerate(b.assertions):
        code = owners[a.provenance.evidence_id]
        before, after = b.assertions[:i], b.assertions[i + 1 :]

        def changed(before=before, a=a, after=after, **kw):
            return replace(b, assertions=before + (a.model_copy(update=kw),) + after)

        for ref in refs:
            errors = grounding_errors(changed(provenance=ref))
            assert set(errors) == (set() if ref == a.provenance else {code}), (
                a,
                ref,
                errors,
            )
        for field in (
            "subject_elem_id",
            "predicate_elem_id",
            "object_elem_id" if a.kind == "object" else "literal_value",
        ):
            replacement = next(
                getattr(x, field)
                for x in b.assertions
                if x.kind == a.kind and getattr(x, field) != getattr(a, field)
            )
            assert set(grounding_errors(changed(**{field: replacement}))) == {code}
        other = next(e for e in owners if e != a.provenance.evidence_id)
        for ids in (
            (),
            (other,),
            (*a.evidence_ids, other),
            (other, *a.evidence_ids),
            a.evidence_ids * 2,
        ):
            assert set(grounding_errors(changed(evidence_ids=ids))) == {code}
        assert set(grounding_errors(replace(b, assertions=before + after))) == {code}
        assert set(grounding_errors(changed(provenance=None))) == {code}
        same = next(
            r
            for r in sorted(refs, key=lambda p: p.span)
            if r.evidence_id == a.provenance.evidence_id and r != a.provenance
        )
        _check_isolated_failure(changed(provenance=same), code)


def test_locked_skeletons_and_local_metadata(offline_bundle):
    b = offline_bundle
    for q in b.query_skeletons:
        remaining = tuple(e for e in b.evidences if e.id != q.provenance.evidence_id)
        _check_isolated_failure(replace(b, evidences=remaining), q.unit_code)
        rest = tuple(x for x in b.query_skeletons if x != q)
        _check_isolated_failure(replace(b, query_skeletons=rest), q.unit_code, 4)
        for kw in (
            {"standard_code": "错"},
            {"section_path": ("错",)},
            {"physical_page": 1},
            {"bbox": (0.0, 0.0, 1.0, 1.0)},
            {"block_path": "/pages/0/blocks/0"},
            {"quote_excerpt": "错"},
            {"span": (0, 1)},
            {"unit_id": "错"},
            {"clause_no": "错"},
        ):
            bad = q.model_copy(
                update={"provenance": q.provenance.model_copy(update=kw)}
            )
            _check_isolated_failure(
                replace(b, query_skeletons=rest + (bad,)), q.unit_code
            )
        a = next(
            x
            for x in b.assertions
            if x.provenance.evidence_id == q.provenance.evidence_id
        )
        for kw in (
            {"provenance": a.provenance.model_copy(update={"physical_page": 1})},
            {"evidence_ids": ()},
            {"provenance": None},
        ):
            ax = tuple(x if x != a else x.model_copy(update=kw) for x in b.assertions)
            _check_isolated_failure(replace(b, assertions=ax), q.unit_code)


def test_source_independence_and_shared_citations(offline_bundle):
    b = offline_bundle
    board = next(i for i in b.instances if i.label == "防水板")
    rest = tuple(i for i in b.instances if i != board)
    for ref in board.provenance:
        other = next(p for p in board.provenance if p != ref)
        bad = board.model_copy(
            update={"provenance": (other,), "evidence_ids": (other.evidence_id,)}
        )
        _check_isolated_failure(
            replace(b, instances=rest + (bad,)), "A" + ref.unit_id[-3:]
        )
    for cn in b.condition_nodes:
        nodes = tuple(n for n in b.condition_nodes if n != cn)
        for ids in ((), cn.evidence_ids[:1], cn.evidence_ids + cn.evidence_ids[:1]):
            bad = cn.model_copy(update={"evidence_ids": ids})
            _check_isolated_failure(
                replace(b, condition_nodes=nodes + (bad,)), "A" + cn.unit_id[-3:]
            )

    # Change the source and every derived citation together while keeping the graph intact.
    def changed(x):
        return (
            x.model_copy(update={"standard_code": "错"})
            if x.unit_id.endswith("-111")
            else x
        )

    def cited(x):
        return x.model_copy(update={"provenance": changed(x.provenance)})

    tampered = replace(
        b,
        evidences=tuple(map(changed, b.evidences)),
        assertions=tuple(map(cited, b.assertions)),
        instances=tuple(
            i.model_copy(update={"provenance": tuple(map(changed, i.provenance))})
            for i in b.instances
        ),
        condition_nodes=tuple(map(cited, b.condition_nodes)),
        query_skeletons=tuple(map(cited, b.query_skeletons)),
    )
    _check_isolated_failure(tampered, "A111")
    reordered = replace(
        b,
        instances=rest
        + (
            board.model_copy(
                update={
                    "provenance": board.provenance[::-1],
                    "evidence_ids": board.evidence_ids[::-1],
                }
            ),
        ),
        assertions=b.assertions[::-1],
        query_skeletons=b.query_skeletons[::-1],
    )
    assert run_all_samod_tests(reordered)["overall_passed"]


def _drift_exports(b, remove, add, only=None):
    """Mutate serialized RDF only. Neither ABox nor compiler participates."""
    graph = set(ox.parse(b.ttl_text.encode(), format=ox.RdfFormat.TURTLE))
    assert remove <= graph and not add.intersection(graph)
    changed = (graph - remove) | add
    fields = {
        "ttl": ox.RdfFormat.TURTLE,
        "owl": ox.RdfFormat.RDF_XML,
        "jsonld": ox.RdfFormat.JSON_LD,
    }
    updates = {
        name + "_text": ox.serialize(changed, format=fmt).decode()
        for name, fmt in fields.items()
        if only is None or name == only
    }
    return replace(b, **updates, triple_count=len(changed))


def _export_check(report):
    return next(
        x for x in report["suites"]["model_test"]["checks"] if x["check_id"] == "MT-05"
    )["metrics"]


def _check_export_failure(bundle, code):
    r = run_all_samod_tests(bundle)
    assert not r["overall_passed"] and r["cq_pass_ratio"] == "4/5"
    assert {"MT-05", "QT-PROVENANCE", "QT-" + code} <= _failed_check_ids(r)
    assert r["suites"]["data_test"]["passed"]  # Original source facts stay valid.
    assert [q["unit_code"] for q in r["executed_queries"] if not q["passed"]] == [code]
    p = build_workbench_8546_payload(bundle, r)
    assert validate_workbench_8546_payload(p)["export_blocked"]
    view = p["report"]["reports"]
    assert view["queries_passed"] == 4 and view["queries_attempted"] == 5
    for q, item in zip(r["executed_queries"], view["queries"], strict=True):
        if q["unit_code"] == code:
            assert not q["provenance_ok"] and item["status"] == "unanswered"
            assert (
                q["rendered_answer"] == item["answer"] == "" and item["answers"] == []
            )
        else:
            assert (
                item["status"] == "answered" and item["answer"] == q["expected_answer"]
            )
    return _export_check(r)


def test_serialized_abox_facts_and_links(offline_bundle):
    from src.ontology.samod_batch1.models import ONT_NAMESPACE

    b = offline_bundle
    props = {
        p.english_label: ox.NamedNode(p.iri)
        for p in (*b.object_properties, *b.datatype_properties)
    }
    entities = {i.label: ox.NamedNode(i.iri) for i in b.instances}
    graph = set(ox.parse(b.ttl_text.encode(), format=ox.RdfFormat.TURTLE))
    hose = next(
        q
        for q in graph
        if q.predicate == props["appliesToEquipment"]
        and q.object == entities["输送管端部软管"]
    )
    mix = next(q for q in graph if q.predicate == props["coRequiresMaterial"])
    polarity = ox.Quad(mix.subject, props["polarity"], ox.Literal("positive"))
    value = next(
        q
        for q in graph
        if q.predicate == props["numericValue"] and q.object.value == "2.2"
    )
    link = next(
        q
        for q in graph
        if q.subject == mix.subject
        and q.predicate.value == ONT_NAMESPACE + "hasEvidence"
    )
    wrong = ox.Quad(hose.subject, hose.predicate, entities["整体衬砌台车"])
    reversed_polarity = ox.Quad(
        polarity.subject, polarity.predicate, ox.Literal("negative")
    )
    for only in (None, "ttl", "owl", "jsonld"):
        for old, new, code in (
            (hose, wrong, "A112"),
            (polarity, reversed_polarity, "A111"),
        ):
            changed = _drift_exports(b, {old}, {new}, only)
            metrics = _check_export_failure(changed, code)
            assert metrics["sets_equal"] is (only is None)
            assert metrics["assertions_matched"] == {
                name: 95 if only in (None, name) else 96
                for name in ("ttl", "owl", "jsonld")
            }
            assert len(metrics["export_errors"][code]) == (6 if only is None else 2)
    for remove, add, code in (
        ({hose}, set(), "A112"),
        (set(), {wrong}, "A112"),
        (
            {hose},
            {ox.Quad(hose.subject, props["protectsComponent"], hose.object)},
            "A112",
        ),
        (
            {hose},
            {ox.Quad(hose.subject, ox.NamedNode("urn:unexpected"), hose.object)},
            "A112",
        ),
        ({value}, {ox.Quad(value.subject, value.predicate, ox.Literal("2.2"))}, "A112"),
        ({link}, set(), "A111"),
        (
            {mix},
            {ox.Quad(mix.subject, mix.predicate, ox.Literal(mix.object.value))},
            "A111",
        ),
    ):
        assert _check_export_failure(_drift_exports(b, remove, add), code)["sets_equal"]
    # Different serialization order must remain valid.
    assert run_all_samod_tests(_drift_exports(b, set(), set()))["overall_passed"]


def test_invalid_export_and_noncanonical_id(offline_bundle, tmp_path):
    from src.ontology.samod_batch1.builder import write_samod_bundle_outputs

    b = offline_bundle
    for name in ("ttl", "owl", "jsonld"):
        bad = replace(b, **{name + "_text": "<broken"})
        report = run_all_samod_tests(bad)
        assert not report["overall_passed"] and report["cq_pass_ratio"] == "0/5"
        assert _export_check(report)["parse_errors"]
        assert validate_workbench_8546_payload(
            build_workbench_8546_payload(bad, report)
        )["export_blocked"]
        with pytest.raises(ValueError):
            write_samod_bundle_outputs(bad, tmp_path / "rejected")
        assert not (tmp_path / "rejected").exists()
    a = next(
        a
        for a in b.assertions
        if a.provenance.quote_excerpt == "硅粉等掺和料" and a.kind == "object"
    )
    invalid = a.model_copy(update={"assertion_id": "asrt-0000000000000000"})
    _check_isolated_failure(
        replace(b, assertions=tuple(invalid if x == a else x for x in b.assertions)),
        "A111",
    )


def test_compiler_fault_cli(monkeypatch, tmp_path, offline_bundle):
    import hashlib
    import sys

    from scripts import run_samod_batch1 as cli
    from src.ontology.samod_batch1 import builder

    def faulty(meta, classes, ops, dps, instances, assertions):
        ids = {x.label: x.elem_id for x in instances}
        changed = tuple(
            a.model_copy(update={"object_elem_id": ids["整体衬砌台车"]})
            if a.object_elem_id == ids["输送管端部软管"]
            else a
            for a in assertions
        )
        return _compile_rdf(meta, classes, ops, dps, instances, changed)

    def hashes(path):
        return {
            p.relative_to(path): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*")
            if p.is_file() and "failed_diagnostics" not in p.parts
        }

    existing = tmp_path / "existing"
    assert cli.run_pipeline(existing)["formal_published"]
    monkeypatch.setattr(builder, "_compile_rdf", faulty)
    for dest in (existing, tmp_path / "empty"):
        before = hashes(dest)
        monkeypatch.setattr(sys, "argv", ["cli", "--out-dir", str(dest)])
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1 and hashes(dest) == before
        diag = dest / "failed_diagnostics"
        assert (
            json.loads(
                (diag / "samod_validation_report.json").read_text(encoding="utf-8")
            )["cq_pass_ratio"]
            == "4/5"
        )
        assert json.loads((diag / "contract_check.json").read_text(encoding="utf-8"))[
            "export_blocked"
        ]
    assert not (tmp_path / "empty" / "compiled").exists()

    # The staged files must still be byte-identical to the audited serializations.
    original_write = builder._atomic_write_text

    def corrupt_stage(path, text):
        original_write(path, text + "broken" if path.name == "ontology.owl" else text)

    monkeypatch.setattr(builder, "_atomic_write_text", corrupt_stage)
    before = hashes(existing)
    with pytest.raises(OSError, match="Staged RDF"):
        builder.write_samod_bundle_outputs(offline_bundle, existing)
    assert hashes(existing) == before
