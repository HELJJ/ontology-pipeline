"""SAMOD Batch 1 (5 locked CQs, O4-O9) automated Model, Data, Query, and 8546 Workbench tests.

Strictly offline: monkeypatches httpx to forbid any external LLM/network request and
asserts zero mutation to historical O3 caches (`o3_trial_v1..v4`, `o3_trial_v3_rerun`).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import httpx
import pytest

from scripts.run_samod_batch1 import run_pipeline
from src.ontology.samod_batch1.builder import (
    ROOT,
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
    """SAMOD Model Test: TBox acyclicity, elem_id closure, O2 v0.8 anchors, intermediate nodes, RDF parity."""
    res = run_model_tests(offline_bundle)
    assert res.passed is True
    assert res.failed_checks == 0
    by_id = {c.check_id: c for c in res.checks}
    assert set(by_id) == {"MT-01", "MT-02", "MT-03", "MT-04", "MT-05"}
    for check in res.checks:
        assert check.passed is True, f"{check.check_id} failed: {check.metrics}"

    # Verify experimental batch tagging and O4 elem_id conventions
    assert offline_bundle.metadata.release_stage == "experimental"
    assert offline_bundle.metadata.batch_tag == "samod_batch1"
    for qs in offline_bundle.query_skeletons:
        assert qs.uses_intermediate_node is True
        assert all(eid.startswith(("el-cls-", "el-op-", "el-dp-")) for eid in qs.target_elem_ids)
        assert all(nid.startswith("cnd-") for nid in qs.intermediate_node_ids)


def test_samod_data_test_suite(offline_bundle):
    """SAMOD Data Test: ABox domain/range/XSD, verbatim spans, zero vendor models, zero blind data, no Cartesian product."""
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

    # 1) A112: 2.2 m upper bound & comparator <= (以内) + modality 宜
    assert by_code["A112"]["rendered_answer"] == "软管口与浇筑面垂直距离宜控制在 2.2 m 以内"
    assert by_code["A112"]["sparql_rows"][0]["comp"] == "<="
    assert float(by_code["A112"]["sparql_rows"][0]["val"]) == 2.2
    assert by_code["A112"]["sparql_rows"][0]["unit"] == "m"

    # 2) A111: both mineral admixture and chemical admixture co-added
    assert by_code["A111"]["rendered_answer"] == "拱墙混凝土配合比设计宜同时加入硅粉等掺和料及减水剂等外加剂"
    assert {r["matLabel"] for r in by_code["A111"]["sparql_rows"]} == {
        "硅粉等掺和料",
        "减水剂等外加剂",
    }

    # 3) A045: integral lining trolley + both capabilities
    assert by_code["A045"]["rendered_answer"] == "宜采用全液压自动行走、满足分仓布料的整体衬砌台车"
    assert {r["capLabel"] for r in by_code["A045"]["sparql_rows"]} == {
        "全液压自动行走",
        "满足分仓布料",
    }

    # 4) A101: general branch 9 m～12 m strictly isolated from loess/small-radius exception
    assert by_code["A101"]["rendered_answer"] == "拱墙衬砌模板台车的长度一般为 9 m～12 m"
    assert len(by_code["A101"]["sparql_rows"]) == 1
    assert by_code["A101"]["sparql_rows"][0]["condKind"] == "general"
    assert float(by_code["A101"]["sparql_rows"][0]["minVal"]) == 9.0
    assert float(by_code["A101"]["sparql_rows"][0]["maxVal"]) == 12.0

    # 5) A057: mandatory preventive constraint with all 3 hazards + waterproofing sheet
    assert by_code["A057"]["rendered_answer"] == "应防止划伤、刺破、烧伤防水板"
    assert {r["hazLabel"] for r in by_code["A057"]["sparql_rows"]} == {"划伤", "刺破", "烧伤"}
    assert {r["compLabel"] for r in by_code["A057"]["sparql_rows"]} == {"防水板"}


def test_workbench_8546_payload_and_graph_studio_contract(offline_bundle, tmp_path):
    """Verify 8546 Report payload contract + real GraphStudio TS panorama/concepts/scopedReport execution."""
    report_all = run_all_samod_tests(offline_bundle)
    payload = build_workbench_8546_payload(offline_bundle, report_all["executed_queries"])
    check = validate_workbench_8546_payload(payload)

    assert check["contract_valid"] is True
    assert check["queries_answered"] == 5
    assert check["validation_status"] == "passed"
    assert check["tbox_class_count"] == len(offline_bundle.classes)
    assert check["abox_instance_count"] == len(offline_bundle.instances)

    # Also verify directly against real 8546 frontend modules via Node.js when sibling worktree is available
    web_ont_dir = ROOT.parent / "feat-ontology-graph-studio" / "apps" / "workbench-web" / "src" / "ontology"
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
            "for (const narrow of [false, true]) {\n"
            "  const scene = panorama({ ids: aboxIds, facts, name, pages, citeKey, narrow });\n"
            '  const cards = scene.nodes.filter(n => n.kind === "entity");\n'
            "  if (cards.length !== aboxIds.length) throw new Error('missing instance cards');\n"
            "  if (!narrow && scene.nodes.filter(n => n.kind === 'proof').length === 0) throw new Error('missing proof hubs');\n"
            "  if (!narrow && scene.nodes.filter(n => n.kind === 'type').length === 0) throw new Error('missing type hubs');\n"
            "}\n"
            "console.log(JSON.stringify({ ok: true, treeCount: tree.length, aboxCards: aboxIds.length }));\n"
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
