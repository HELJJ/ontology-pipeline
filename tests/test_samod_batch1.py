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
