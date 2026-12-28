"""8546 Workbench & GraphStudio payload adapter and contract validator for SAMOD Batch 1.

Produces a payload strictly conforming to the live 8546 `/api/v1/ontology/builds/{key}/report`
and `apps/workbench-web/src/ontology/{model.ts, Results.vue, GraphStudio.vue, instancePanorama.ts}`
contracts without modifying or disturbing the running 8546 service.

Propagates the full three-pillar SAMOD verdict (`overall_passed`, `model_test`, `data_test`,
`query_test`) into `build.status`, `reports.validation`, `reports.blocked`, `validation` error
findings, and `export` gating so a failed pillar is never reported as passed/succeeded.
"""

from __future__ import annotations

import json
from typing import Any

from .builder import LOCKED_5_CQS, SamodBatch1Bundle
from .models import EvidenceRecord, make_id, sha256_bytes
from .source_lock import SOURCES


def _release_obj(ev: EvidenceRecord) -> dict[str, Any]:
    return {
        "document_sha256": ev.document_sha256,
        "result_sha256": ev.result_sha256,
        "version": ev.release_version,
    }


def _cite_obj(ev: EvidenceRecord) -> dict[str, Any]:
    return {
        "release": _release_obj(ev),
        "unit_id": ev.unit_id,
    }


def _cite_key(cite: dict[str, Any]) -> str:
    rel = cite["release"]
    return f"{rel['document_sha256']}:{rel['result_sha256']}:{rel['version']}/{cite['unit_id']}"


def build_workbench_8546_payload(
    bundle: SamodBatch1Bundle,
    test_report: dict[str, Any],
) -> dict[str, Any]:
    """Adapt SAMOD Batch 1 artifacts + full 3-pillar test_report into the exact 8546 contract."""
    executed_queries: list[dict[str, Any]] = test_report["executed_queries"]
    overall_passed = bool(test_report["overall_passed"])
    suites: dict[str, Any] = test_report["suites"]

    # A failed input can lack a block entirely. Show the reviewed reference in
    # diagnostics, labelled below, without repairing the bundle or its verdict.
    evidence = bundle.evidences if overall_passed else tuple(SOURCES.values())
    ev_by_id = {e.id: e for e in evidence}
    cls_by_id = {c.elem_id: c for c in bundle.classes}
    op_by_id = {p.elem_id: p for p in bundle.object_properties}
    dp_by_id = {p.elem_id: p for p in bundle.datatype_properties}
    ins_by_id = {i.elem_id: i for i in bundle.instances}
    qs_by_code = {q.unit_code: q for q in bundle.query_skeletons}

    def cites_for(ev_ids: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for ev_id in ev_ids:
            if ev_id not in ev_by_id:
                continue
            ev = ev_by_id[ev_id]
            c = _cite_obj(ev)
            k = _cite_key(c)
            if k not in seen:
                seen.add(k)
                out.append(c)
        return out

    all_ev_cites = cites_for(tuple(ev_by_id))

    # 1) materials: exact 8546 Material structure supporting PDF page/block/bbox tracing
    materials: list[dict[str, Any]] = []
    for idx, ev in enumerate(evidence, start=1):
        materials.append(
            {
                "release": _release_obj(ev),
                "unit_id": ev.unit_id,
                "purposes": ["terms", "rag", "cq"],
                "unit": {
                    "id": ev.unit_id,
                    "number": ev.clause_no or "",
                    "order": idx,
                    "role": ev.unit_kind,
                    "section": ev.section_path[-1],
                    "section_path": list(ev.section_path),
                    "source_text": ev.source_text,
                    "text": ev.quote,
                    "status": "approved",
                    "term": None,
                    "review_reasons": [],
                    "sources": [
                        {
                            "physical_page": ev.locator.physical_page,
                            "printed": ev.locator.printed,
                            "block": ev.locator.block_path,
                            "span": list(ev.span),
                            "type": ev.unit_kind,
                            "formulas": [],
                            "image_source": None,
                            "evidence": {
                                "bbox": list(ev.locator.bbox),
                                "evidence_id": ev.id,
                                "standard_code": ev.standard_code,
                            },
                        }
                    ],
                },
            }
        )

    # 2) terms output items
    term_items: list[dict[str, Any]] = []
    term_report_items: list[dict[str, Any]] = []
    for c in bundle.classes:
        tid = make_id("term", c.elem_id)
        term_items.append(
            {
                "id": tid,
                "label": c.label,
                "definition": c.definition,
                "aliases": list(c.aliases),
                "evidence": cites_for(c.evidence_ids),
            }
        )
        term_report_items.append(
            {
                "id": tid,
                "category": c.skeleton_anchor_id,
                "method": "samod_batch1_experimental",
            }
        )
    term_id_by_cls = {c.elem_id: make_id("term", c.elem_id) for c in bundle.classes}

    # 3) cq output items + reports.cq metadata
    cq_items: list[dict[str, Any]] = []
    cq_meta: dict[str, list[dict[str, str]]] = {}
    for n, code, cq_id, *_ in LOCKED_5_CQS:
        qs = qs_by_code.get(code)
        if qs is None:
            row = bundle.o3_rows[n]
            cq_items.append({
                "id": cq_id, "question": row["question"], "term_ids": [],
                "evidence": cites_for((row["evidence_id"],)),
            })
            cq_meta[cq_id] = []
            continue
        linked_term_ids = [
            term_id_by_cls[eid] for eid in qs.target_elem_ids if eid in term_id_by_cls
        ]
        cq_items.append(
            {
                "id": cq_id,
                "question": qs.question,
                "term_ids": linked_term_ids,
                "evidence": cites_for((SOURCES[code].id,)),
            }
        )
        cq_meta[cq_id] = [
            {
                "category": "constraint" if qs.unit_code in ("A112", "A101", "A057") else "relation",
                "answer_type": "number" if qs.unit_code in ("A112", "A101") else qs.answer_type,
                "anchor": qs.anchor,
            }
        ]

    # 4) tbox output items
    tbox_items: list[dict[str, Any]] = []

    def add_tbox(subj: str, pred: str, obj: str, ev_ids: tuple[str, ...]) -> None:
        tbox_items.append(
            {
                "id": make_id("ax-tbox", subj, pred, obj),
                "subject": subj,
                "predicate": pred,
                "object": obj,
                "evidence": cites_for(ev_ids),
            }
        )

    for c in bundle.classes:
        add_tbox(c.iri, "rdf:type", "owl:Class", c.evidence_ids)
        add_tbox(c.iri, "rdfs:label", c.label, c.evidence_ids)
        add_tbox(c.iri, "skos:definition", c.definition, c.evidence_ids)
        for alias in c.aliases:
            add_tbox(c.iri, "skos:altLabel", alias, c.evidence_ids)
        for pid in c.parent_elem_ids:
            add_tbox(c.iri, "rdfs:subClassOf", cls_by_id[pid].iri, c.evidence_ids)
        for cq_id in c.cq_ids:
            add_tbox(c.iri, "o4:coversCQ", cq_id, c.evidence_ids)
        add_tbox(c.iri, "o4:sourceTerm", term_id_by_cls[c.elem_id], c.evidence_ids)

    for op in bundle.object_properties:
        add_tbox(op.iri, "rdf:type", "owl:ObjectProperty", op.evidence_ids)
        add_tbox(op.iri, "rdfs:label", op.label, op.evidence_ids)
        add_tbox(op.iri, "rdfs:domain", cls_by_id[op.domain_elem_id].iri, op.evidence_ids)
        add_tbox(op.iri, "rdfs:range", cls_by_id[op.range_elem_id].iri, op.evidence_ids)
        for cq_id in op.cq_ids:
            add_tbox(op.iri, "o4:coversCQ", cq_id, op.evidence_ids)

    for dp in bundle.datatype_properties:
        add_tbox(dp.iri, "rdf:type", "owl:DatatypeProperty", dp.evidence_ids)
        add_tbox(dp.iri, "rdfs:label", dp.label, dp.evidence_ids)
        add_tbox(dp.iri, "rdfs:domain", cls_by_id[dp.domain_elem_id].iri, dp.evidence_ids)
        add_tbox(dp.iri, "rdfs:range", dp.xsd_datatype, dp.evidence_ids)
        for cq_id in dp.cq_ids:
            add_tbox(dp.iri, "o4:coversCQ", cq_id, dp.evidence_ids)

    # 5) abox output items
    abox_items: list[dict[str, Any]] = []

    def add_abox(subj: str, pred: str, obj: str, ev_ids: tuple[str, ...]) -> None:
        # Never fabricate a citation to make an invalid diagnostic graph renderable.
        cites = cites_for(ev_ids)
        if not overall_passed and not cites:
            return
        abox_items.append(
            {
                "id": make_id("ax-abox", subj, pred, obj),
                "subject": subj,
                "predicate": pred,
                "object": obj,
                "evidence": cites,
            }
        )

    for ins in bundle.instances:
        add_abox(ins.iri, "rdf:type", cls_by_id[ins.class_elem_id].iri, ins.evidence_ids)
        add_abox(ins.iri, "rdfs:label", ins.label, ins.evidence_ids)
        for alias in ins.aliases:
            add_abox(ins.iri, "skos:altLabel", alias, ins.evidence_ids)

    for asrt in bundle.assertions:
        if not overall_passed and (
            asrt.subject_elem_id not in ins_by_id
            or (asrt.kind == "object" and (asrt.object_elem_id not in ins_by_id or asrt.predicate_elem_id not in op_by_id))
            or (asrt.kind == "datatype" and asrt.predicate_elem_id not in dp_by_id)
        ):
            continue
        s_iri = ins_by_id[asrt.subject_elem_id].iri
        if asrt.kind == "object":
            p_iri = op_by_id[asrt.predicate_elem_id].iri
            assert asrt.object_elem_id is not None
            o_val = ins_by_id[asrt.object_elem_id].iri
        else:
            p_iri = dp_by_id[asrt.predicate_elem_id].iri
            o_val = (
                "true"
                if asrt.literal_value is True
                else "false"
                if asrt.literal_value is False
                else str(asrt.literal_value)
            )
        add_abox(s_iri, p_iri, o_val, asrt.evidence_ids)

    # 6) validation output items (CQ results + ALL failed checks across model/data/query pillars!)
    validation_items: list[dict[str, Any]] = []
    report_queries: list[dict[str, Any]] = []

    for eq in executed_queries:
        code = eq["unit_code"]
        qs = qs_by_code.get(code)
        cq_id = eq["cq_id"]
        clause = SOURCES[code].clause_no
        passed = bool(eq["passed"])
        ans_triples = [[code, qs.target_category, eq["rendered_answer"]]] if passed else []
        fail_reason = eq.get("detail") or f"命中 {len(eq['sparql_rows'])} 行，校验未通过"
        query_record = {
            "question": eq["question"],
            "answer": eq["rendered_answer"] if passed else "",
            "expected_answer": eq["expected_answer"],
            "selection": (
                f"SAMOD Batch 1 ({code} §{clause}) SPARQL 1.1 查询命中并核验原文溯源。"
                if passed
                else f"SAMOD Batch 1 ({code} §{clause}) 查询验证未通过（命中 {len(eq['sparql_rows'])} 行）：{fail_reason}"
            ),
            "code": "cq",
            "status": "answered" if passed else "unanswered",
            "reason": "explicit_match" if passed else "no_explicit_match",
            "query": {
                "cq_id": cq_id,
                "elem_ids": list(qs.target_elem_ids) if qs else [],
                "intermediate_node_ids": list(qs.intermediate_node_ids) if qs else [],
                "sparql": qs.sparql_query if qs else "",
            },
            "answers": ans_triples,
            "sparql_rows": eq["sparql_rows"],
        }
        report_queries.append(query_record)
        ev_cites = cites_for((SOURCES[code].id,))
        validation_items.append(
            {
                "id": make_id("finding", cq_id, "answered" if passed else "unanswered"),
                "severity": "info" if passed else "error",
                "target": cq_id,
                "message": json.dumps(
                    {
                        "code": "cq",
                        "status": "answered" if passed else "unanswered",
                        "reason": "explicit_match" if passed else fail_reason,
                        "query": {"cq_id": cq_id},
                        "answers": ans_triples,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "evidence": ev_cites,
            }
        )

    # Preserve every failed non-CQ check from model_test, data_test, and query_test (e.g., QT-A101-ISOLATION, DT-05)
    failed_non_cq_checks: list[dict[str, Any]] = []
    cq_check_ids = {f"QT-{q['unit_code']}" for q in executed_queries}
    for suite_key in ("model_test", "data_test", "query_test"):
        suite_obj = suites[suite_key]
        for ch in suite_obj["checks"]:
            if not ch["passed"] and ch["check_id"] not in cq_check_ids:
                failed_non_cq_checks.append(ch)
                validation_items.append(
                    {
                        "id": make_id("finding", suite_key, ch["check_id"], "failed"),
                        "severity": "error",
                        "target": ch["check_id"],
                        "message": json.dumps(
                            {
                                "code": ch["check_id"],
                                "suite": ch["suite"],
                                "status": "failed",
                                "reason": ch["detail"],
                                "metrics": ch["metrics"],
                            },
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                        "evidence": all_ev_cites,
                    }
                )

    # 7) export output items (blocked when overall_passed is False)
    export_items = (
        [
            {
                "id": "ontology.ttl",
                "media_type": "text/turtle",
                "size": len(bundle.ttl_text.encode("utf-8")),
                "sha256": sha256_bytes(bundle.ttl_text.encode("utf-8")),
                "evidence": all_ev_cites,
            },
            {
                "id": "ontology.owl",
                "media_type": "application/rdf+xml",
                "size": len(bundle.owl_text.encode("utf-8")),
                "sha256": sha256_bytes(bundle.owl_text.encode("utf-8")),
                "evidence": all_ev_cites,
            },
            {
                "id": "ontology.jsonld",
                "media_type": "application/ld+json",
                "size": len(bundle.jsonld_text.encode("utf-8")),
                "sha256": sha256_bytes(bundle.jsonld_text.encode("utf-8")),
                "evidence": all_ev_cites,
            },
        ]
        if overall_passed
        else []
    )

    primary_rel = _release_obj(evidence[0])
    build_id = sha256_bytes(
        json.dumps(
            {
                "batch": bundle.metadata.batch_tag,
                "release": primary_rel,
                "skeleton_digest": bundle.metadata.skeleton_digest,
            },
            sort_keys=True,
        ).encode("utf-8")
    )

    suite_summaries = {
        k: {
            "passed": suites[k]["passed"],
            "passed_checks": suites[k]["passed_checks"],
            "total_checks": suites[k]["total_checks"],
            "failed_check_ids": [c["check_id"] for c in suites[k]["checks"] if not c["passed"]],
        }
        for k in ("model_test", "data_test", "query_test")
    }

    passed_query_count = sum(1 for q in report_queries if q["status"] == "answered")
    reports_obj: dict[str, Any] = {
        "validation": "passed" if overall_passed else "failed",
        # Results.vue displays `queries_executed / queries.length 查询命中`: bind to passed/matched count
        "queries_executed": passed_query_count,
        "queries_attempted": sum(q.get("attempted", True) for q in executed_queries),
        "queries_passed": passed_query_count,
        "triples": bundle.triple_count,
        "queries": report_queries,
        "terms": {"items": term_report_items},
        "cq": cq_meta,
        "draft_calls": [],
        "suite_summaries": suite_summaries,
        "batch_metadata": bundle.metadata.model_dump(mode="json"),
    }
    if not overall_passed:
        reports_obj["diagnostic_materials"] = "锁定原文对照，输入缺失或错引见 DT-02，导出差异见 MT-05"
        failed_ids = [
            c["check_id"]
            for k in ("model_test", "data_test", "query_test")
            for c in suites[k]["checks"]
            if not c["passed"]
        ]
        reports_obj["blocked"] = f"验证未通过（失败检查：{', '.join(failed_ids)}），已阻断导出"

    report = {
        "outputs": [
            {"schema_version": "2.0", "stage": "terms", "items": term_items},
            {"schema_version": "2.0", "stage": "cq", "items": cq_items},
            {"schema_version": "2.0", "stage": "tbox", "items": tbox_items},
            {"schema_version": "2.0", "stage": "abox", "items": abox_items},
            {
                "schema_version": "2.0",
                "stage": "validation",
                "checks": [
                    "samod_model_test",
                    "samod_data_test",
                    "samod_query_test_5_of_5",
                    "o2_v08_skeleton_alignment",
                    "a101_exception_isolation",
                ],
                "evidence": all_ev_cites,
                "items": validation_items,
            },
            {"schema_version": "2.0", "stage": "export", "items": export_items},
        ],
        "materials": materials,
        "reports": reports_obj,
    }

    build_envelope = {
        "schema_version": "2.0",
        "build_id": build_id,
        "request": {
            "target": "export",
            "documents": [primary_rel],
        },
        "status": "succeeded" if overall_passed else "invalid",
        "stage": "export" if overall_passed else "validation",
        "completed": (
            ["terms", "cq", "tbox", "abox", "validation", "export"]
            if overall_passed
            else ["terms", "cq", "tbox", "abox", "validation"]
        ),
        "percent": 100 if overall_passed else 83,
        "attempt": 1,
        "error": "" if overall_passed else reports_obj["blocked"],
        "mode": "full",
        "compatible": True,
        "calls": [],
        "experimental_batch": bundle.metadata.batch_tag,
    }

    return {
        "build": build_envelope,
        "report": report,
        "queries_json": report_queries,
    }


def validate_workbench_8546_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate 8546 Report & GraphStudio display contract and fail/pass verdict consistency."""
    report = payload["report"]
    build = payload["build"]
    scope_rels = build["request"]["documents"]
    wanted_rel_keys = {
        f"{r['document_sha256']}:{r['result_sha256']}:{r['version']}" for r in scope_rels
    }

    # 1) scopedReport() check from apps/workbench-web/src/ontology/model.ts
    material_keys: set[str] = set()
    for m in report["materials"]:
        rk = f"{m['release']['document_sha256']}:{m['release']['result_sha256']}:{m['release']['version']}"
        if rk not in wanted_rel_keys:
            raise ValueError(f"Material release {rk} outside build scope")
        material_keys.add(_cite_key(m))
        if not m["unit"]["sources"]:
            raise ValueError(f"Material {m['unit_id']} missing physical sources")
        for s in m["unit"]["sources"]:
            if s["physical_page"] < 1 or len(s["evidence"]["bbox"]) != 4:
                raise ValueError(f"Material {m['unit_id']} invalid page/bbox")

    stage_map = {o["stage"]: o for o in report["outputs"]}
    required_stages = ("terms", "cq", "tbox", "abox", "validation", "export")
    if tuple(stage_map.keys()) != required_stages:
        raise ValueError(f"Stage order mismatch: {tuple(stage_map.keys())}")

    for o in report["outputs"]:
        for c in o.get("evidence", []):
            if _cite_key(c) not in material_keys:
                raise ValueError(f"Stage {o['stage']} evidence unresolved: {c}")
        for row in o["items"]:
            if not row.get("evidence"):
                raise ValueError(f"Row {row.get('id')} in {o['stage']} has empty evidence")
            for c in row["evidence"]:
                if _cite_key(c) not in material_keys:
                    raise ValueError(f"Row {row.get('id')} cite unresolved: {c}")

    # 2) GraphStudio TBox Concept Tree & Label resolution check
    tbox_rows = stage_map["tbox"]["items"]
    abox_rows = stage_map["abox"]["items"]
    tbox_classes = {
        r["subject"] for r in tbox_rows if r["predicate"] == "rdf:type" and r["object"] == "owl:Class"
    }
    tbox_labels = {r["subject"]: r["object"] for r in tbox_rows if r["predicate"] == "rdfs:label"}
    if not tbox_classes.issubset(tbox_labels):
        raise ValueError("Some TBox classes lack rdfs:label for GraphStudio")

    # 3) GraphStudio Instance Panorama check
    abox_subjects = list(dict.fromkeys(r["subject"] for r in abox_rows))
    abox_by_subj: dict[str, list[dict[str, Any]]] = {s: [] for s in abox_subjects}
    for r in abox_rows:
        abox_by_subj[r["subject"]].append(r)
    for subj, rows in abox_by_subj.items():
        types = [r["object"] for r in rows if r["predicate"] == "rdf:type"]
        labels = [r["object"] for r in rows if r["predicate"] == "rdfs:label"]
        if not types or any(t not in tbox_classes for t in types):
            raise ValueError(f"ABox subject {subj} missing valid TBox rdf:type")
        if not labels:
            raise ValueError(f"ABox subject {subj} missing rdfs:label")

    # 4) Query & 3-pillar verdict consistency check (failed check MUST NEVER report succeeded/passed!)
    cq_ids_in_output = {r["id"] for r in stage_map["cq"]["items"]}
    queries = report["reports"]["queries"]
    answered_count = sum(1 for q in queries if q["status"] == "answered")
    locked_ids = {cq for _, _, cq, *_ in LOCKED_5_CQS}
    if (cq_ids_in_output != locked_ids or len(stage_map["cq"]["items"]) != len(locked_ids)
            or len(queries) != len(locked_ids)
            or {q["query"]["cq_id"] for q in queries} != locked_ids):
        raise ValueError("Missing or duplicate locked CQ")
    if report["reports"]["queries_attempted"] != sum(bool(q["query"]["sparql"]) for q in queries):
        raise ValueError("Query attempt counter mismatch")
    if report["reports"]["queries_passed"] != answered_count or report["reports"]["queries_executed"] != answered_count:
        raise ValueError(
            f"Query hit counter mismatch: queries={len(queries)}, queries_executed={report['reports']['queries_executed']}, answered={answered_count}"
        )
    for q in queries:
        if q["query"]["cq_id"] not in cq_ids_in_output:
            raise ValueError(f"Query cq_id {q['query']['cq_id']} not in cq output")
        if q["status"] == "answered":
            if (not q["query"]["sparql"] or not q["answer"] or q["answer"] != q["expected_answer"]
                    or len(q["answers"]) != 1 or q["answers"][0][-1] != q["answer"]):
                raise ValueError("Answered query missing execution or exact answer")
        else:
            if q.get("answer") or q.get("answers"):
                raise ValueError(f"Unanswered query {q['query']['cq_id']} must not display answer text")
            if "查询命中并核验原文溯源" in q.get("selection", ""):
                raise ValueError(f"Unanswered query {q['query']['cq_id']} must not display positive hit wording")

    val_items = stage_map["validation"]["items"]
    error_findings = [r for r in val_items if r["severity"] == "error"]
    suite_summaries = report["reports"].get("suite_summaries", {})
    any_suite_failed = any(not s.get("passed", False) for s in suite_summaries.values())
    any_query_unanswered = any(q["status"] != "answered" for q in queries)
    has_failure = bool(error_findings) or any_suite_failed or any_query_unanswered

    val_status = report["reports"]["validation"]
    if has_failure:
        if val_status != "failed" or build["status"] != "invalid":
            raise ValueError(
                f"Inconsistent verdict: failures present but validation={val_status}, build={build['status']}"
            )
        if not report["reports"].get("blocked"):
            raise ValueError("Failed validation must set reports.blocked to block export")
        if "export" in build["completed"] or stage_map["export"]["items"]:
            raise ValueError("Failed validation must block export stage and items")
    else:
        if val_status != "passed" or build["status"] != "succeeded":
            raise ValueError(
                f"Inconsistent verdict: no failures but validation={val_status}, build={build['status']}"
            )
        if not stage_map["export"]["items"]:
            raise ValueError("Passed validation must include export items")

    return {
        "contract_valid": True,
        "stages": list(required_stages),
        "materials_count": len(report["materials"]),
        "tbox_class_count": len(tbox_classes),
        "tbox_triple_rows": len(tbox_rows),
        "abox_instance_count": len(abox_subjects),
        "abox_triple_rows": len(abox_rows),
        "queries_answered": sum(1 for q in queries if q["status"] == "answered"),
        "error_findings_count": len(error_findings),
        "triples": report["reports"]["triples"],
        "validation_status": val_status,
        "build_status": build["status"],
        "export_blocked": bool(report["reports"].get("blocked")),
    }
