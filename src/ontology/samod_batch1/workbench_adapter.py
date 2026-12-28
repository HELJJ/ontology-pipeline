"""8546 Workbench & GraphStudio payload adapter and contract validator for SAMOD Batch 1.

Produces a payload strictly conforming to the live 8546 `/api/v1/ontology/builds/{key}/report`
and `apps/workbench-web/src/ontology/{model.ts, Results.vue, GraphStudio.vue, instancePanorama.ts}`
contracts without modifying or disturbing the running 8546 service.
"""

from __future__ import annotations

import json
from typing import Any

from .builder import SamodBatch1Bundle
from .models import EvidenceRecord, make_id, sha256_bytes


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
    executed_queries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Adapt SAMOD Batch 1 artifacts into the exact 8546 Report & Build contract."""
    ev_by_id = {e.id: e for e in bundle.evidences}
    cls_by_id = {c.elem_id: c for c in bundle.classes}
    op_by_id = {p.elem_id: p for p in bundle.object_properties}
    dp_by_id = {p.elem_id: p for p in bundle.datatype_properties}
    ins_by_id = {i.elem_id: i for i in bundle.instances}
    qs_by_code = {q.unit_code: q for q in bundle.query_skeletons}

    def cites_for(ev_ids: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        out: list[dict[str, Any]] = []
        for ev_id in ev_ids:
            ev = ev_by_id[ev_id]
            c = _cite_obj(ev)
            k = _cite_key(c)
            if k not in seen:
                seen.add(k)
                out.append(c)
        return out

    # 1) materials: exact 8546 Material structure supporting PDF page/block/bbox tracing
    materials: list[dict[str, Any]] = []
    for idx, ev in enumerate(bundle.evidences, start=1):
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

    # 2) terms output items (mapped from domain TBox classes so 术语表 & CQ term_ids populate cleanly)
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
    for qs in bundle.query_skeletons:
        linked_term_ids = [
            term_id_by_cls[eid] for eid in qs.target_elem_ids if eid in term_id_by_cls
        ]
        cq_items.append(
            {
                "id": qs.cq_id,
                "question": qs.question,
                "term_ids": linked_term_ids,
                "evidence": cites_for((qs.provenance.evidence_id,)),
            }
        )
        cq_meta[qs.cq_id] = [
            {
                "category": "constraint" if qs.unit_code in ("A112", "A101", "A057") else "relation",
                "answer_type": "number" if qs.unit_code in ("A112", "A101") else qs.answer_type,
                "anchor": qs.anchor,
            }
        ]

    # 4) tbox output items (structured as triples matching GraphStudio `concepts()` & `graphLayout.ts`)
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

    # 5) abox output items (all instances + all existing properties/links -> default full panorama in GraphStudio!)
    abox_items: list[dict[str, Any]] = []

    def add_abox(subj: str, pred: str, obj: str, ev_ids: tuple[str, ...]) -> None:
        abox_items.append(
            {
                "id": make_id("ax-abox", subj, pred, obj),
                "subject": subj,
                "predicate": pred,
                "object": obj,
                "evidence": cites_for(ev_ids),
            }
        )

    for ins in bundle.instances:
        add_abox(ins.iri, "rdf:type", cls_by_id[ins.class_elem_id].iri, ins.evidence_ids)
        add_abox(ins.iri, "rdfs:label", ins.label, ins.evidence_ids)
        for alias in ins.aliases:
            add_abox(ins.iri, "skos:altLabel", alias, ins.evidence_ids)

    for asrt in bundle.assertions:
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

    # 6) validation output items + reports.queries matching Results.vue & ontology_api.py
    validation_items: list[dict[str, Any]] = []
    report_queries: list[dict[str, Any]] = []
    all_ev_cites = cites_for(tuple(e.id for e in bundle.evidences))

    for eq in executed_queries:
        qs = qs_by_code[eq["unit_code"]]
        ans_triples = [
            [
                qs.unit_code,
                qs.target_category,
                eq["rendered_answer"],
            ]
        ]
        query_record = {
            "question": qs.question,
            "answer": eq["rendered_answer"],
            "expected_answer": qs.expected_answer,
            "selection": f"SAMOD Batch 1 ({qs.unit_code} §{qs.clause_no}) SPARQL 1.1 查询命中并核验原文溯源。",
            "code": "cq",
            "status": "answered" if eq["passed"] else "unanswered",
            "reason": "explicit_match" if eq["passed"] else "no_explicit_match",
            "query": {
                "cq_id": qs.cq_id,
                "elem_ids": list(qs.target_elem_ids),
                "intermediate_node_ids": list(qs.intermediate_node_ids),
                "sparql": qs.sparql_query,
            },
            "answers": ans_triples,
            "sparql_rows": eq["sparql_rows"],
        }
        report_queries.append(query_record)
        validation_items.append(
            {
                "id": make_id("finding", qs.cq_id, "answered"),
                "severity": "info" if eq["passed"] else "error",
                "target": qs.cq_id,
                "message": json.dumps(
                    {
                        "code": "cq",
                        "status": "answered" if eq["passed"] else "unanswered",
                        "reason": "explicit_match" if eq["passed"] else "no_explicit_match",
                        "query": {"cq_id": qs.cq_id},
                        "answers": ans_triples,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                "evidence": cites_for((eq["evidence_id"],)),
            }
        )

    # 7) export output items
    export_items = [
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

    all_passed = all(q["passed"] for q in executed_queries)
    primary_rel = _release_obj(bundle.evidences[0])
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
        "reports": {
            "validation": "passed" if all_passed else "failed",
            "queries_executed": len(report_queries),
            "triples": bundle.triple_count,
            "queries": report_queries,
            "terms": {"items": term_report_items},
            "cq": cq_meta,
            "draft_calls": [],
            "batch_metadata": bundle.metadata.model_dump(mode="json"),
        },
    }

    build_envelope = {
        "schema_version": "2.0",
        "build_id": build_id,
        "request": {
            "target": "export",
            "documents": [primary_rel],
        },
        "status": "succeeded" if all_passed else "invalid",
        "stage": "export",
        "completed": ["terms", "cq", "tbox", "abox", "validation", "export"],
        "percent": 100,
        "attempt": 1,
        "error": "",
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
    """Validate 8546 Report & GraphStudio display contract (Python mirror of model.ts & panorama)."""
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
    tbox_classes = {r["subject"] for r in tbox_rows if r["predicate"] == "rdf:type" and r["object"] == "owl:Class"}
    tbox_labels = {r["subject"]: r["object"] for r in tbox_rows if r["predicate"] == "rdfs:label"}
    if not tbox_classes.issubset(tbox_labels):
        raise ValueError("Some TBox classes lack rdfs:label for GraphStudio")

    # 3) GraphStudio Instance Panorama check: every ABox subject has rdf:type in TBox, rdfs:label, and proof cites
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

    # 4) Query summary & CQ alignment check
    cq_ids_in_output = {r["id"] for r in stage_map["cq"]["items"]}
    queries = report["reports"]["queries"]
    if len(queries) != 5 or report["reports"]["queries_executed"] != 5:
        raise ValueError(f"Expected 5 executed queries, got {len(queries)}")
    for q in queries:
        if q["query"]["cq_id"] not in cq_ids_in_output:
            raise ValueError(f"Query cq_id {q['query']['cq_id']} not in cq output")
        if q["status"] != "answered":
            raise ValueError(f"Query {q['query']['cq_id']} not answered")

    return {
        "contract_valid": True,
        "stages": list(required_stages),
        "materials_count": len(report["materials"]),
        "tbox_class_count": len(tbox_classes),
        "tbox_triple_rows": len(tbox_rows),
        "abox_instance_count": len(abox_subjects),
        "abox_triple_rows": len(abox_rows),
        "queries_answered": len(queries),
        "triples": report["reports"]["triples"],
        "validation_status": report["reports"]["validation"],
    }
