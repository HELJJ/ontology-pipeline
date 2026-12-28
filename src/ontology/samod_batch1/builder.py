"""Offline builder for SAMOD Batch 1 (5 locked CQs, O4-O9 minimal ontology & ABox).

Strictly offline:
- Zero external LLM or network calls.
- Strictly read-only access to `o3_trial_v4` and `o2-v08` snapshots; never modifies
  `o3_trial_v1..v4` or `o3_trial_v3_rerun`.
- Only uses real evidence from `DB61/T 1770—2023` (A guide) verified in O3 Round 4.
- Zero blind-test CQs, zero synthetic examples, zero manufacturer/model instances.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pyoxigraph as ox
import yaml

from .models import (
    ONT_NAMESPACE,
    ABoxAssertion,
    ABoxInstance,
    BatchMetadata,
    ConditionBindingNode,
    EvidenceRecord,
    LimitSpec,
    O4QuerySkeleton,
    O4QuerySkeletonStep,
    PdfLocator,
    ProvenanceRef,
    TBoxClassElement,
    TBoxDatatypePropertyElement,
    TBoxObjectPropertyElement,
    canonical_json,
    elem_iri,
    make_id,
    norm_text,
    sha256_bytes,
)

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT_DIR = ROOT / "runs" / "evidence_pipeline" / "samod_batch1"

# The 5 locked CQs confirmed by the user (strictly dev_check, core, DB61/T 1770—2023).
LOCKED_5_CQS: tuple[tuple[int, str, str, str, str], ...] = (
    (112, "A112", "cq-9ca41c51bd5a258b", "数值限值", "direct"),
    (111, "A111", "cq-65e09a25df01ed95", "材料", "direct"),
    (45, "A045", "cq-14a8fbe88f2942d9", "设备", "direct"),
    (101, "A101", "cq-e5c74a8fd695bdcc", "多条件工况", "partial_general_branch"),
    (
        57,
        "A057",
        "cq-3def0de2167ae3d2",
        "强制性防风险约束（严禁/不得缺类替代）",
        "substitute_missing_strict_prohibition",
    ),
)

# Real O2 v0.8 skeleton top-level class & backbone relation IDs (from skeleton_v0.8_9c3a4971.yaml).
SK_CLS = {
    "依据": "sk-cls-66d4e1bbacfa6b3a",
    "工序": "sk-cls-f1760729fdc00dc8",
    "指标": "sk-cls-967aead5161ccb7b",
    "材料": "sk-cls-54ec4ddaf6235b37",
    "构件": "sk-cls-c436ab931a0bd0db",
    "检验活动": "sk-cls-9d8c8d69fc016482",
    "要求": "sk-cls-042efde3dc3b8b17",
    "设备": "sk-cls-b79264b70c2a44c5",
    "质量偏差": "sk-cls-435808c64f98aecf",
}
SK_REL = {
    "规定": "sk-rel-0c06ee49b56f5938",
    "作用于": "sk-rel-97dd115bca3c8e42",
    "使用材料": "sk-rel-af56fd2d3b6c9811",
    "使用设备": "sk-rel-10ed396ad38f6c89",
    "预防": "sk-rel-5e67054c81574dad",
    "约束工序": "sk-rel-b6673750b434a36a",
    "适用材料": "sk-rel-33c5cb278361b155",
    "适用构件": "sk-rel-851b53d0b82654d9",
    "适用设备": "sk-rel-820924eb773bac14",
    "限定参数": "sk-rel-2d4567aa017a301b",
    "具备": "sk-rel-deb9f196865fd834",
}

RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RDFS_NS = "http://www.w3.org/2000/01/rdf-schema#"
OWL_NS = "http://www.w3.org/2002/07/owl#"
XSD_NS = "http://www.w3.org/2001/XMLSchema#"
SKOS_NS = "http://www.w3.org/2004/02/skos/core#"

PREFIXES = {
    "ont": ONT_NAMESPACE,
    "rdf": RDF_NS,
    "rdfs": RDFS_NS,
    "owl": OWL_NS,
    "xsd": XSD_NS,
    "skos": SKOS_NS,
}


@dataclass(frozen=True)
class SamodBatch1Bundle:
    """Complete in-memory + serialized bundle for SAMOD Batch 1."""

    metadata: BatchMetadata
    history_digests_before: dict[str, str]
    history_digests_after: dict[str, str]
    evidences: tuple[EvidenceRecord, ...]
    classes: tuple[TBoxClassElement, ...]
    object_properties: tuple[TBoxObjectPropertyElement, ...]
    datatype_properties: tuple[TBoxDatatypePropertyElement, ...]
    condition_nodes: tuple[ConditionBindingNode, ...]
    query_skeletons: tuple[O4QuerySkeleton, ...]
    instances: tuple[ABoxInstance, ...]
    assertions: tuple[ABoxAssertion, ...]
    ttl_text: str
    owl_text: str
    jsonld_text: str
    triple_count: int
    skeleton_raw: dict[str, Any]
    o3_rows: dict[int, dict[str, Any]]
    o3_registry: dict[str, dict[str, Any]]
    o3_expected: dict[str, dict[str, Any]]


def resolve_o3_runs_root(base_root: Path = ROOT) -> Path:
    """Resolve real O3 runs folder read-only (current worktree or sibling pearlside)."""
    local = base_root / "runs" / "evidence_pipeline"
    if (local / "o3_trial_v4" / "summary.json").is_file():
        return local
    sibling = base_root.parent / "pearlside" / "runs" / "evidence_pipeline"
    if (sibling / "o3_trial_v4" / "summary.json").is_file():
        return sibling
    raise FileNotFoundError(
        f"Real o3_trial_v4 artifacts not found under {local} or {sibling}"
    )


def resolve_o3_v4_dir(base_root: Path = ROOT) -> Path:
    return resolve_o3_runs_root(base_root) / "o3_trial_v4"


def resolve_o2_dir(base_root: Path = ROOT) -> Path:
    """Resolve real O2 v0.8 snapshot folder read-only."""
    sibling = base_root.parent / "dagon" / "data" / "o2-v08"
    if (sibling / "ir" / "evidence.jsonl").is_file():
        return sibling
    local = base_root / "data" / "o2-v08"
    if (local / "ir" / "evidence.jsonl").is_file():
        return local
    raise FileNotFoundError(f"Real O2 v0.8 snapshot not found under {sibling} or {local}")


def snapshot_o3_history(runs_root: Path) -> dict[str, str]:
    """Compute immutable SHA-256 tree digests of all 5 O3 historical run folders."""
    out: dict[str, str] = {}
    for name in (
        "o3_trial_v1",
        "o3_trial_v2",
        "o3_trial_v3",
        "o3_trial_v3_rerun",
        "o3_trial_v4",
    ):
        folder = runs_root / name
        if not folder.is_dir():
            out[name] = "absent"
            continue
        entries = {
            p.relative_to(folder).as_posix(): sha256_bytes(p.read_bytes())
            for p in sorted(folder.rglob("*"))
            if p.is_file()
        }
        out[name] = sha256_bytes(canonical_json(entries).encode("utf-8"))
    return out


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text("utf-8").splitlines()
        if line.strip()
    ]


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def _atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _atomic_write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    content = "".join(canonical_json(r) + "\n" for r in rows)
    _atomic_write_text(path, content)


def _sub_prov(ev: EvidenceRecord, excerpt: str) -> ProvenanceRef:
    """Create exact verbatim ProvenanceRef locating `excerpt` inside `ev.source_text`."""
    idx = ev.source_text.find(excerpt)
    if idx < 0:
        raise ValueError(
            f"Excerpt {excerpt!r} not verbatim in evidence {ev.id} ({ev.source_text!r})"
        )
    span = (idx, idx + len(excerpt))
    if ev.source_text[span[0] : span[1]] != excerpt:
        raise ValueError(f"Span verification failed for {excerpt!r}")
    return ProvenanceRef(
        evidence_id=ev.id,
        standard_code=ev.standard_code,
        clause_no=ev.clause_no,
        unit_id=ev.unit_id,
        section_path=ev.section_path,
        physical_page=ev.locator.physical_page,
        block_path=ev.locator.block_path,
        bbox=ev.locator.bbox,
        span=span,
        quote_excerpt=excerpt,
    )


def _xsd_iri(short_xsd: str) -> str:
    if not short_xsd.startswith("xsd:"):
        raise ValueError(f"Expected xsd:* datatype, got {short_xsd}")
    return XSD_NS + short_xsd.split(":", 1)[1]


def _to_ox_literal(value: str | float | bool, xsd_datatype: str) -> ox.Literal:
    if xsd_datatype == "xsd:boolean":
        lex = "true" if bool(value) else "false"
    elif xsd_datatype == "xsd:integer":
        lex = str(int(value))
    elif xsd_datatype == "xsd:decimal":
        # Preserve clean decimal representation without scientific notation.
        lex = f"{value:g}" if isinstance(value, float) else str(value)
    else:
        lex = str(value)
    return ox.Literal(lex, datatype=ox.NamedNode(_xsd_iri(xsd_datatype)))


def _compile_rdf(
    metadata: BatchMetadata,
    classes: tuple[TBoxClassElement, ...],
    obj_props: tuple[TBoxObjectPropertyElement, ...],
    data_props: tuple[TBoxDatatypePropertyElement, ...],
    instances: tuple[ABoxInstance, ...],
    assertions: tuple[ABoxAssertion, ...],
) -> tuple[str, str, str, int]:
    """Deterministically compile TBox + ABox to TTL, RDF/XML, and JSON-LD via pyoxigraph."""
    quads: list[ox.Quad] = []

    def add_iri(s: str, p: str, o: str) -> None:
        quads.append(ox.Quad(ox.NamedNode(s), ox.NamedNode(p), ox.NamedNode(o)))

    def add_lit(
        s: str,
        p: str,
        value: str | float | bool,
        *,
        lang: str | None = None,
        xsd: str | None = None,
    ) -> None:
        if lang is not None:
            lit = ox.Literal(str(value), language=lang)
        elif xsd is not None:
            lit = _to_ox_literal(value, xsd)
        else:
            lit = ox.Literal(str(value))
        quads.append(ox.Quad(ox.NamedNode(s), ox.NamedNode(p), lit))

    # Ontology header + annotation properties (S2 D-S2-07: TTL binds evidence IRIs only)
    ont_header = elem_iri(
        make_id("ontology", metadata.project_slug, metadata.batch_tag, metadata.skeleton_digest)
    )
    has_ev_iri = f"{ONT_NAMESPACE}hasEvidence"
    sk_anchor_iri = f"{ONT_NAMESPACE}skeletonAnchor"
    covers_cq_iri = f"{ONT_NAMESPACE}coversCQ"
    cond_node_iri = f"{ONT_NAMESPACE}conditionNodeId"
    release_stage_iri = f"{ONT_NAMESPACE}releaseStage"
    batch_tag_iri = f"{ONT_NAMESPACE}batchTag"

    add_iri(ont_header, RDF_NS + "type", OWL_NS + "Ontology")
    add_lit(ont_header, OWL_NS + "versionInfo", metadata.ontology_version)
    add_lit(ont_header, release_stage_iri, metadata.release_stage)
    add_lit(ont_header, batch_tag_iri, metadata.batch_tag)
    add_lit(ont_header, f"{ONT_NAMESPACE}skeletonVersion", metadata.skeleton_version)
    add_lit(ont_header, f"{ONT_NAMESPACE}skeletonDigest", metadata.skeleton_digest)
    add_lit(ont_header, f"{ONT_NAMESPACE}rulesVersion", metadata.rules_version)
    add_lit(ont_header, f"{ONT_NAMESPACE}rulesDigest", metadata.rules_digest)
    add_lit(ont_header, f"{ONT_NAMESPACE}isExperimental", True, xsd="xsd:boolean")

    for ann in (
        has_ev_iri,
        sk_anchor_iri,
        covers_cq_iri,
        cond_node_iri,
        release_stage_iri,
        batch_tag_iri,
    ):
        add_iri(ann, RDF_NS + "type", OWL_NS + "AnnotationProperty")

    # Declare O2 v0.8 top-level skeleton classes used as superclasses
    used_sk_ids = sorted({c.skeleton_anchor_id for c in classes})
    sk_labels_by_id = {v: k for k, v in SK_CLS.items()}
    for sk_id in used_sk_ids:
        sk_uri = elem_iri(sk_id)
        add_iri(sk_uri, RDF_NS + "type", OWL_NS + "Class")
        add_lit(sk_uri, RDFS_NS + "label", sk_labels_by_id[sk_id], lang="zh")

    # TBox classes
    for c in classes:
        add_iri(c.iri, RDF_NS + "type", OWL_NS + "Class")
        add_lit(c.iri, RDFS_NS + "label", c.label, lang="zh")
        add_lit(c.iri, RDFS_NS + "label", c.english_label, lang="en")
        add_lit(c.iri, SKOS_NS + "definition", c.definition, lang="zh")
        for alias in c.aliases:
            add_lit(c.iri, SKOS_NS + "altLabel", alias, lang="zh")
        add_iri(c.iri, sk_anchor_iri, elem_iri(c.skeleton_anchor_id))
        if c.parent_elem_ids:
            for pid in c.parent_elem_ids:
                add_iri(c.iri, RDFS_NS + "subClassOf", elem_iri(pid))
        else:
            add_iri(c.iri, RDFS_NS + "subClassOf", elem_iri(c.skeleton_anchor_id))
        for disj in c.disjoint_elem_ids:
            add_iri(c.iri, OWL_NS + "disjointWith", elem_iri(disj))
        for ev_id in c.evidence_ids:
            add_iri(c.iri, has_ev_iri, elem_iri(ev_id))
        for cq_id in c.cq_ids:
            add_lit(c.iri, covers_cq_iri, cq_id)

    # TBox object properties
    for op in obj_props:
        add_iri(op.iri, RDF_NS + "type", OWL_NS + "ObjectProperty")
        add_lit(op.iri, RDFS_NS + "label", op.label, lang="zh")
        add_lit(op.iri, RDFS_NS + "label", op.english_label, lang="en")
        add_lit(op.iri, SKOS_NS + "definition", op.definition, lang="zh")
        add_iri(op.iri, RDFS_NS + "domain", elem_iri(op.domain_elem_id))
        add_iri(op.iri, RDFS_NS + "range", elem_iri(op.range_elem_id))
        if op.skeleton_relation_anchor_id:
            add_iri(op.iri, sk_anchor_iri, elem_iri(op.skeleton_relation_anchor_id))
        for ev_id in op.evidence_ids:
            add_iri(op.iri, has_ev_iri, elem_iri(ev_id))
        for cq_id in op.cq_ids:
            add_lit(op.iri, covers_cq_iri, cq_id)

    # TBox datatype properties
    for dp in data_props:
        add_iri(dp.iri, RDF_NS + "type", OWL_NS + "DatatypeProperty")
        add_lit(dp.iri, RDFS_NS + "label", dp.label, lang="zh")
        add_lit(dp.iri, RDFS_NS + "label", dp.english_label, lang="en")
        add_lit(dp.iri, SKOS_NS + "definition", dp.definition, lang="zh")
        add_iri(dp.iri, RDFS_NS + "domain", elem_iri(dp.domain_elem_id))
        add_iri(dp.iri, RDFS_NS + "range", _xsd_iri(dp.xsd_datatype))
        for ev_id in dp.evidence_ids:
            add_iri(dp.iri, has_ev_iri, elem_iri(ev_id))
        for cq_id in dp.cq_ids:
            add_lit(dp.iri, covers_cq_iri, cq_id)

    # ABox individuals
    for ins in instances:
        add_iri(ins.iri, RDF_NS + "type", OWL_NS + "NamedIndividual")
        add_iri(ins.iri, RDF_NS + "type", elem_iri(ins.class_elem_id))
        add_lit(ins.iri, RDFS_NS + "label", ins.label, lang="zh")
        for alias in ins.aliases:
            add_lit(ins.iri, SKOS_NS + "altLabel", alias, lang="zh")
        if ins.condition_node_id:
            add_lit(ins.iri, cond_node_iri, ins.condition_node_id)
        for ev_id in ins.evidence_ids:
            add_iri(ins.iri, has_ev_iri, elem_iri(ev_id))
        for cq_id in ins.cq_ids:
            add_lit(ins.iri, covers_cq_iri, cq_id)

    # ABox assertions
    for asrt in assertions:
        s_iri = elem_iri(asrt.subject_elem_id)
        p_iri = elem_iri(asrt.predicate_elem_id)
        if asrt.kind == "object":
            assert asrt.object_elem_id is not None
            add_iri(s_iri, p_iri, elem_iri(asrt.object_elem_id))
        else:
            assert asrt.literal_value is not None and asrt.xsd_datatype is not None
            add_lit(s_iri, p_iri, asrt.literal_value, xsd=asrt.xsd_datatype)

    # Deterministic deduplication & sorting
    unique_quads = sorted(
        set(quads),
        key=lambda q: (str(q.subject), str(q.predicate), str(q.object)),
    )

    ttl_bytes = ox.serialize(unique_quads, format=ox.RdfFormat.TURTLE, prefixes=PREFIXES)
    owl_bytes = ox.serialize(unique_quads, format=ox.RdfFormat.RDF_XML, prefixes=PREFIXES)
    jsonld_bytes = ox.serialize(unique_quads, format=ox.RdfFormat.JSON_LD, prefixes=PREFIXES)

    # Roundtrip verification for all three formats
    for fmt, blob in (
        (ox.RdfFormat.TURTLE, ttl_bytes),
        (ox.RdfFormat.RDF_XML, owl_bytes),
        (ox.RdfFormat.JSON_LD, jsonld_bytes),
    ):
        parsed = set(ox.parse(blob, format=fmt))
        if len(parsed) != len(unique_quads):
            raise ValueError(
                f"RDF roundtrip mismatch for {fmt}: expected {len(unique_quads)}, got {len(parsed)}"
            )

    return (
        ttl_bytes.decode("utf-8"),
        owl_bytes.decode("utf-8"),
        jsonld_bytes.decode("utf-8"),
        len(unique_quads),
    )


def build_samod_batch1(
    out_dir: Path | None = DEFAULT_OUT_DIR,
    *,
    base_root: Path = ROOT,
    write_outputs: bool = True,
) -> SamodBatch1Bundle:
    """Build the complete SAMOD Batch 1 minimal ontology, ABox, O4 skeletons, and RDF exports."""
    runs_root = resolve_o3_runs_root(base_root)
    o3_v4_dir = runs_root / "o3_trial_v4"
    o2_dir = resolve_o2_dir(base_root)

    history_before = snapshot_o3_history(runs_root)

    # 1) Load O2 v0.8 config snapshots (read-only)
    o2_index = json.loads((o2_dir / "index.json").read_text("utf-8"))
    cfg_meta = o2_index["configs"]
    sk_path = (
        o2_dir
        / "configs"
        / "versions"
        / "skeleton"
        / f"skeleton_{cfg_meta['skeleton']['version']}_{cfg_meta['skeleton']['digest'][:8]}.yaml"
    )
    skeleton_raw = yaml.safe_load(sk_path.read_text("utf-8"))

    # Verify O2 v0.8 top-class and backbone-relation IDs exist in real skeleton
    sk_top_ids = {c["id"] for c in skeleton_raw["top_classes"]}
    sk_rel_ids = {r["id"] for r in skeleton_raw["backbone_relations"]}
    if not set(SK_CLS.values()).issubset(sk_top_ids):
        raise ValueError("SK_CLS mismatch with real O2 v0.8 skeleton_v0.8 YAML")
    if not set(SK_REL.values()).issubset(sk_rel_ids):
        raise ValueError("SK_REL mismatch with real O2 v0.8 skeleton_v0.8 YAML")

    metadata = BatchMetadata(
        skeleton_version=cfg_meta["skeleton"]["version"],
        skeleton_digest=cfg_meta["skeleton"]["digest"],
        rules_version=cfg_meta["extraction_rules"]["version"],
        rules_digest=cfg_meta["extraction_rules"]["digest"],
        scope_version=cfg_meta["scope"]["version"],
        scope_digest=cfg_meta["scope"]["digest"],
    )

    # 2) Load O3 Round 4 real records (read-only) and verify strict non-blind provenance
    o3_all = {r["n"]: r for r in _read_jsonl(o3_v4_dir / "all.jsonl")}
    o3_reg = {r["cq_id"]: r for r in _read_jsonl(o3_v4_dir / "cq_registry.jsonl")}
    o3_exp = {r["cq_id"]: r for r in _read_jsonl(o3_v4_dir / "expected_answers.jsonl")}
    o2_ev_by_id = {
        r["id"]: r for r in _read_jsonl(o2_dir / "ir" / "evidence.jsonl")
    }
    o2_routes_by_unit = {
        r["unit_id"]: r for r in _read_jsonl(o2_dir / "routes.jsonl")
    }

    ev_by_n: dict[int, EvidenceRecord] = {}
    selected_o3_rows: dict[int, dict[str, Any]] = {}
    selected_reg: dict[str, dict[str, Any]] = {}
    selected_exp: dict[str, dict[str, Any]] = {}

    for n, unit_code, cq_id, _cat, _cov in LOCKED_5_CQS:
        row = o3_all[n]
        reg = o3_reg[cq_id]
        exp = o3_exp[cq_id]
        if row["cq_id"] != cq_id or row["verdict"] != "usable":
            raise ValueError(f"{unit_code} does not match usable CQ {cq_id}")
        if reg["eval_partition"] != "dev_check" or reg["source_type"] != "llm_extracted":
            raise ValueError(f"{unit_code} failed blind-test isolation guard")
        if reg["source_grade_ceiling"] != "core" or exp["standard_code"] != "DB61/T 1770—2023":
            raise ValueError(f"{unit_code} failed core standard guard")

        raw_ev = o2_ev_by_id[row["evidence_id"]]
        route = o2_routes_by_unit[row["unit_id"]]
        loc = raw_ev["locator"]
        ev_rec = EvidenceRecord(
            id=raw_ev["id"],
            standard_code=exp["standard_code"],
            document_sha256=raw_ev["document_sha256"],
            result_sha256=raw_ev["result_sha256"],
            release_version=raw_ev["release_version"],
            m7_status=raw_ev["m7_status"],
            parser=raw_ev["parser"],
            unit_id=raw_ev["unit_id"],
            unit_kind=raw_ev["unit_kind"],
            section_path=tuple(raw_ev["section_path"]),
            clause_no=row["clause"],
            locator=PdfLocator(
                physical_page=loc["physical_page"],
                page_idx=loc["page_idx"],
                block_idx=loc["block_idx"],
                block_path=loc["block_path"],
                bbox=tuple(loc["bbox"]),
                subpath=loc.get("subpath"),
                printed=loc.get("printed"),
            ),
            source_text=raw_ev["source_text"],
            quote=raw_ev["quote"],
            span=tuple(raw_ev["span"]),
            fact_status=raw_ev["fact_status"],
            source_grade=route["source_grade"],
        )
        ev_by_n[n] = ev_rec
        selected_o3_rows[n] = row
        selected_reg[cq_id] = reg
        selected_exp[cq_id] = exp

    # Also load real document-level scope evidence (`ev-05300b45e81c7aee`, §1 范围) referenced in O2 routes
    scope_ev_raw = o2_ev_by_id["ev-05300b45e81c7aee"]
    scope_loc = scope_ev_raw["locator"]
    ev_scope = EvidenceRecord(
        id=scope_ev_raw["id"],
        standard_code="DB61/T 1770—2023",
        document_sha256=scope_ev_raw["document_sha256"],
        result_sha256=scope_ev_raw["result_sha256"],
        release_version=scope_ev_raw["release_version"],
        m7_status=scope_ev_raw["m7_status"],
        parser=scope_ev_raw["parser"],
        unit_id=scope_ev_raw["unit_id"],
        unit_kind=scope_ev_raw["unit_kind"],
        section_path=tuple(scope_ev_raw["section_path"]),
        clause_no="1",
        locator=PdfLocator(
            physical_page=scope_loc["physical_page"],
            page_idx=scope_loc["page_idx"],
            block_idx=scope_loc["block_idx"],
            block_path=scope_loc["block_path"],
            bbox=tuple(scope_loc["bbox"]),
            subpath=scope_loc.get("subpath"),
            printed=scope_loc.get("printed"),
        ),
        source_text=scope_ev_raw["source_text"],
        quote=scope_ev_raw["quote"],
        span=tuple(scope_ev_raw["span"]),
        fact_status=scope_ev_raw["fact_status"],
        source_grade="core",
    )

    ev_112 = ev_by_n[112]
    ev_111 = ev_by_n[111]
    ev_045 = ev_by_n[45]
    ev_101 = ev_by_n[101]
    ev_057 = ev_by_n[57]
    all_5_ev_ids = (ev_112.id, ev_111.id, ev_045.id, ev_101.id, ev_057.id)
    all_5_cq_ids = tuple(x[2] for x in LOCKED_5_CQS)

    cq_112 = "cq-9ca41c51bd5a258b"
    cq_111 = "cq-65e09a25df01ed95"
    cq_045 = "cq-14a8fbe88f2942d9"
    cq_101 = "cq-e5c74a8fd695bdcc"
    cq_057 = "cq-3def0de2167ae3d2"

    # 3) Build minimal TBox (Classes, ObjectProperties, DatatypeProperties)
    sk_ver = metadata.skeleton_version

    def cid(key: str) -> str:
        return make_id("el-cls", "class", norm_text(key), sk_ver)

    def opid(key: str) -> str:
        return make_id("el-op", "object_property", norm_text(key), sk_ver)

    def dpid(key: str) -> str:
        return make_id("el-dp", "datatype_property", norm_text(key), sk_ver)

    cls_specs = [
        # (key, label, en_label, definition, aliases, sk_cls_name, parents, disjoints, is_intermediate, ev_ids, cq_ids)
        (
            "NormativeClause",
            "规范条款",
            "NormativeClause",
            "标准规范文档中承载具体施工质量控制要求的独立条款。",
            ("条款",),
            "依据",
            (),
            (),
            False,
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "NormativeRequirement",
            "规范要求",
            "NormativeRequirement",
            "从标准条款结构化出的中间约束节点，统一关联对象、工序、参数、工况、量值限值与规范强度，防止多工况丢条件与笛卡尔积。",
            ("要求节点",),
            "要求",
            (),
            (),
            True,
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "ParameterLimitRequirement",
            "参数限值要求",
            "ParameterLimitRequirement",
            "对施工参数或设备几何指标给出定量上限或范围限值的规范要求中间节点。",
            ("数值限值要求",),
            "要求",
            ("NormativeRequirement",),
            (),
            True,
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "MixDesignRequirement",
            "配比组成要求",
            "MixDesignRequirement",
            "对混凝土配合比设计中需同时加入的材料类别与组合关系做出规定的规范要求中间节点。",
            ("配合比材料要求",),
            "要求",
            ("NormativeRequirement",),
            (),
            True,
            (ev_111.id,),
            (cq_111,),
        ),
        (
            "EquipmentSelectionRequirement",
            "设备选用要求",
            "EquipmentSelectionRequirement",
            "对施工工序推荐采用的装备及其功能特征做出规定的规范要求中间节点。",
            ("装备选用要求",),
            "要求",
            ("NormativeRequirement",),
            (),
            True,
            (ev_045.id,),
            (cq_045,),
        ),
        (
            "PreventiveRequirement",
            "强制防范要求",
            "PreventiveRequirement",
            "以强制性情态（如“应防止”）规定施工阶段须避免特定损害行为的防范约束节点（区分于严格禁止词“严禁/不得”）。",
            ("风险防范约束",),
            "要求",
            ("NormativeRequirement",),
            (),
            True,
            (ev_057.id,),
            (cq_057,),
        ),
        (
            "OperatingCondition",
            "适用工况",
            "OperatingCondition",
            "限定规范要求生效边界的适用条件中间节点（如一般工况与已隔离的特殊工况边界）。",
            ("工况条件",),
            "要求",
            (),
            (),
            True,
            (ev_101.id, ev_112.id),
            (cq_101, cq_112),
        ),
        (
            "QuantityLimit",
            "量值限值",
            "QuantityLimit",
            "承载工程参数比较符、数值或区间上下限及单位的结构化量值节点。",
            ("定量限值",),
            "指标",
            (),
            (),
            True,
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "ConstructionProcess",
            "施工工序",
            "ConstructionProcess",
            "公路隧道二次衬砌施工及配合比设计过程中的具体作业活动或阶段。",
            ("工序",),
            "工序",
            (),
            (),
            False,
            (ev_112.id, ev_111.id, ev_045.id, ev_057.id),
            (cq_112, cq_111, cq_045, cq_057),
        ),
        (
            "ConcreteMixDesignProcess",
            "混凝土配合比设计工序",
            "ConcreteMixDesignProcess",
            "拱墙衬砌混凝土配合比设计活动。",
            ("配合比设计",),
            "工序",
            ("ConstructionProcess",),
            (),
            False,
            (ev_111.id,),
            (cq_111,),
        ),
        (
            "ConcretePouringProcess",
            "混凝土浇筑工序",
            "ConcretePouringProcess",
            "拱墙衬砌混凝土经输送管与软管浇筑的作业活动。",
            ("二次衬砌混凝土施工",),
            "工序",
            ("ConstructionProcess",),
            (),
            False,
            (ev_112.id, ev_045.id),
            (cq_112, cq_045),
        ),
        (
            "RebarInstallationProcess",
            "钢筋安装工序",
            "RebarInstallationProcess",
            "二次衬砌钢筋现场安装过程。",
            ("钢筋安装",),
            "工序",
            ("ConstructionProcess",),
            (),
            False,
            (ev_057.id,),
            (cq_057,),
        ),
        (
            "ConstructionEquipment",
            "施工设备",
            "ConstructionEquipment",
            "二次衬砌施工所采用的模板台车与输送机具（粒度止于装备类型，严禁建立厂商型号实例）。",
            ("施工机具",),
            "设备",
            (),
            (),
            False,
            (ev_045.id, ev_101.id, ev_112.id),
            (cq_045, cq_101, cq_112),
        ),
        (
            "LiningTrolley",
            "衬砌台车",
            "LiningTrolley",
            "用于公路隧道二次衬砌混凝土成型的模板台车类施工装备。",
            ("模板台车", "整体衬砌台车", "拱墙衬砌模板台车"),
            "设备",
            ("ConstructionEquipment",),
            (),
            False,
            (ev_045.id, ev_101.id),
            (cq_045, cq_101),
        ),
        (
            "DeliveryHose",
            "输送软管",
            "DeliveryHose",
            "连接于混凝土输送管端部的浇筑软管。",
            ("软管",),
            "设备",
            ("ConstructionEquipment",),
            (),
            False,
            (ev_112.id,),
            (cq_112,),
        ),
        (
            "EquipmentCapability",
            "设备功能特征",
            "EquipmentCapability",
            "施工设备具备的结构或作业功能特性（按 O2 规则仅表达能力特征，不等同于规范许可）。",
            ("功能要求",),
            "设备",
            (),
            (),
            False,
            (ev_045.id,),
            (cq_045,),
        ),
        (
            "ConstructionMaterial",
            "施工材料",
            "ConstructionMaterial",
            "拌合或投入拱墙衬砌混凝土施工中的材料类别与拌合物。",
            ("材料",),
            "材料",
            (),
            ("ConstructionEquipment",),
            False,
            (ev_111.id, ev_112.id),
            (cq_111, cq_112),
        ),
        (
            "MineralAdmixture",
            "掺和料",
            "MineralAdmixture",
            "混凝土配合比中加入的矿物掺和料类材料（如原文所列硅粉等）。",
            ("硅粉等掺和料",),
            "材料",
            ("ConstructionMaterial",),
            (),
            False,
            (ev_111.id,),
            (cq_111,),
        ),
        (
            "ChemicalAdmixture",
            "外加剂",
            "ChemicalAdmixture",
            "混凝土配合比中加入的化学外加剂类材料（如原文所列减水剂等）。",
            ("减水剂等外加剂",),
            "材料",
            ("ConstructionMaterial",),
            (),
            False,
            (ev_111.id,),
            (cq_111,),
        ),
        (
            "EngineeringComponent",
            "工程构件",
            "EngineeringComponent",
            "隧道衬砌体系中已铺设或受保护的实体构件。",
            ("受保护构件",),
            "构件",
            (),
            ("ConstructionEquipment",),
            False,
            (ev_057.id, ev_112.id),
            (cq_057, cq_112),
        ),
        (
            "WaterproofingSheet",
            "防水板",
            "WaterproofingSheet",
            "二次衬砌背后铺设的防水构件，在钢筋安装及混凝土浇筑中均需防损保护。",
            (),
            "构件",
            ("EngineeringComponent",),
            (),
            False,
            (ev_057.id, ev_112.id),
            (cq_057, cq_112),
        ),
        (
            "ControlParameter",
            "控制指标",
            "ControlParameter",
            "施工质量控制中被定量约束的几何或工艺参数。",
            ("质量控制参数",),
            "指标",
            (),
            (),
            False,
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "DamageHazard",
            "施工损害风险",
            "DamageHazard",
            "施工过程中需防范的对受保护构件造成的物理或热力损害行为。",
            ("损害行为",),
            "质量偏差",
            (),
            (),
            False,
            (ev_057.id, ev_112.id),
            (cq_057, cq_112),
        ),
    ]

    cls_map: dict[str, TBoxClassElement] = {}
    for (
        key,
        label,
        en_label,
        defn,
        aliases,
        sk_name,
        parent_keys,
        disj_keys,
        is_inter,
        ev_ids,
        cq_ids,
    ) in cls_specs:
        eid = cid(key)
        cls_map[key] = TBoxClassElement(
            elem_id=eid,
            iri=elem_iri(eid),
            label=label,
            english_label=en_label,
            definition=defn,
            aliases=aliases,
            skeleton_anchor_id=SK_CLS[sk_name],
            parent_elem_ids=tuple(cid(p) for p in parent_keys),
            disjoint_elem_ids=tuple(cid(d) for d in disj_keys),
            is_intermediate_node_class=is_inter,
            evidence_ids=ev_ids,
            cq_ids=cq_ids,
        )

    op_specs = [
        # (key, label, en, defn, sk_rel_name, domain_key, range_key, ev_ids, cq_ids)
        (
            "prescribes",
            "规定",
            "prescribes",
            "规范条款规定具体的规范要求中间节点。",
            "规定",
            "NormativeClause",
            "NormativeRequirement",
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "constrainsProcess",
            "约束工序",
            "constrainsProcess",
            "规范要求约束特定施工工序或配合比设计工序。",
            "约束工序",
            "NormativeRequirement",
            "ConstructionProcess",
            (ev_112.id, ev_111.id, ev_045.id, ev_057.id),
            (cq_112, cq_111, cq_045, cq_057),
        ),
        (
            "appliesToEquipment",
            "适用设备",
            "appliesToEquipment",
            "规范要求适用于特定施工设备。",
            "适用设备",
            "NormativeRequirement",
            "ConstructionEquipment",
            (ev_045.id, ev_101.id, ev_112.id),
            (cq_045, cq_101, cq_112),
        ),
        (
            "constrainsParameter",
            "限定参数",
            "constrainsParameter",
            "参数限值要求限定特定工程控制指标。",
            "限定参数",
            "ParameterLimitRequirement",
            "ControlParameter",
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "hasOperatingCondition",
            "绑定适用工况",
            "hasOperatingCondition",
            "规范要求绑定生效的适用工况中间节点，隔离一般工况与特殊例外工况。",
            None,
            "NormativeRequirement",
            "OperatingCondition",
            (ev_101.id, ev_112.id),
            (cq_101, cq_112),
        ),
        (
            "hasQuantityLimit",
            "绑定量值限值",
            "hasQuantityLimit",
            "参数限值要求绑定结构化的量值限值节点（含比较符、数值/上下限、单位）。",
            None,
            "ParameterLimitRequirement",
            "QuantityLimit",
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "priorityOver",
            "优先覆盖",
            "priorityOver",
            "特殊工况要求节点在优先语义上覆盖一般工况要求节点（用于隔离边界表达）。",
            None,
            "NormativeRequirement",
            "NormativeRequirement",
            (ev_101.id,),
            (cq_101,),
        ),
        (
            "recommendsEquipment",
            "推荐采用设备",
            "recommendsEquipment",
            "设备选用要求指向该工序推荐采用的施工设备。",
            "使用设备",
            "EquipmentSelectionRequirement",
            "ConstructionEquipment",
            (ev_045.id,),
            (cq_045,),
        ),
        (
            "hasCapability",
            "具备功能特征",
            "hasCapability",
            "施工设备具备的关键作业或结构功能特征。",
            "具备",
            "ConstructionEquipment",
            "EquipmentCapability",
            (ev_045.id,),
            (cq_045,),
        ),
        (
            "coRequiresMaterial",
            "同时加入材料",
            "coRequiresMaterial",
            "配比组成要求指向需同时加入的混凝土材料类别。",
            "适用材料",
            "MixDesignRequirement",
            "ConstructionMaterial",
            (ev_111.id,),
            (cq_111,),
        ),
        (
            "preventsHazard",
            "防范损害风险",
            "preventsHazard",
            "强制防范要求指向施工过程中须避免的损害行为。",
            "预防",
            "PreventiveRequirement",
            "DamageHazard",
            (ev_057.id,),
            (cq_057,),
        ),
        (
            "endangersComponent",
            "危害受保护构件",
            "endangersComponent",
            "损害风险所指向的潜在受损工程构件。",
            None,
            "DamageHazard",
            "EngineeringComponent",
            (ev_057.id, ev_112.id),
            (cq_057, cq_112),
        ),
        (
            "protectsComponent",
            "保护构件",
            "protectsComponent",
            "规范要求在施工防损目标上保护的工程构件。",
            "适用构件",
            "NormativeRequirement",
            "EngineeringComponent",
            (ev_057.id, ev_112.id),
            (cq_057, cq_112),
        ),
    ]

    op_map: dict[str, TBoxObjectPropertyElement] = {}
    for key, label, en, defn, sk_rel_name, dom_key, rng_key, ev_ids, cq_ids in op_specs:
        eid = opid(key)
        op_map[key] = TBoxObjectPropertyElement(
            elem_id=eid,
            iri=elem_iri(eid),
            label=label,
            english_label=en,
            definition=defn,
            skeleton_relation_anchor_id=SK_REL[sk_rel_name] if sk_rel_name else None,
            domain_elem_id=cls_map[dom_key].elem_id,
            range_elem_id=cls_map[rng_key].elem_id,
            evidence_ids=ev_ids,
            cq_ids=cq_ids,
        )

    dp_specs = [
        # (key, label, en, defn, dom_key, xsd, unit_hint, ev_ids, cq_ids)
        (
            "standardCode",
            "标准编号",
            "standardCode",
            "条款所属工程标准或指南的编号。",
            "NormativeClause",
            "xsd:string",
            None,
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "clauseNo",
            "条款号",
            "clauseNo",
            "规范条款在标准正文中的精确条款编号。",
            "NormativeClause",
            "xsd:string",
            None,
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "modalityLevel",
            "规范强度等级",
            "modalityLevel",
            "标准化规范约束强度等级（mandatory/required/recommended/prohibited/unspecified）。",
            "NormativeRequirement",
            "xsd:string",
            None,
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "modalityRaw",
            "规范强度原文",
            "modalityRaw",
            "原文逐字出现的强弱情态词（如宜、应、不应、一般为）。",
            "NormativeRequirement",
            "xsd:string",
            None,
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "polarity",
            "约束极性",
            "polarity",
            "规范要求的语义极性（positive/preventive_mandatory/prohibition_isolated_pending）。",
            "NormativeRequirement",
            "xsd:string",
            None,
            all_5_ev_ids,
            all_5_cq_ids,
        ),
        (
            "coAdditionSemantics",
            "组合加入语义",
            "coAdditionSemantics",
            "配合比中多类材料需同时加入的组合关系标识。",
            "MixDesignRequirement",
            "xsd:string",
            None,
            (ev_111.id,),
            (cq_111,),
        ),
        (
            "representativeExampleRaw",
            "代表示例原文",
            "representativeExampleRaw",
            "原文中以“等”字列举的代表性材料名称（如硅粉等、减水剂等），保留开放列举语义。",
            "ConstructionMaterial",
            "xsd:string",
            None,
            (ev_111.id,),
            (cq_111,),
        ),
        (
            "comparator",
            "比较符",
            "comparator",
            "标准化数值比较符（<=、range_closed 等）。",
            "QuantityLimit",
            "xsd:string",
            None,
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "comparatorRaw",
            "比较符原文",
            "comparatorRaw",
            "原文中实际出现的比较或区间表达（如以内、～、不应大于）。",
            "QuantityLimit",
            "xsd:string",
            None,
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "numericValue",
            "单值限值",
            "numericValue",
            "单边界数值限值的数值部分。",
            "QuantityLimit",
            "xsd:decimal",
            "m",
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "minValue",
            "区间下限",
            "minValue",
            "闭区间限值的下限数值。",
            "QuantityLimit",
            "xsd:decimal",
            "m",
            (ev_101.id,),
            (cq_101,),
        ),
        (
            "maxValue",
            "区间上限",
            "maxValue",
            "闭区间限值的上限数值。",
            "QuantityLimit",
            "xsd:decimal",
            "m",
            (ev_101.id,),
            (cq_101,),
        ),
        (
            "unit",
            "计量单位",
            "unit",
            "量值限值的工程计量单位符号。",
            "QuantityLimit",
            "xsd:string",
            "m",
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "valueRaw",
            "量值原文",
            "valueRaw",
            "原文逐字量值与比较表述（如 2.2 m 以内、9 m～12 m）。",
            "QuantityLimit",
            "xsd:string",
            None,
            (ev_112.id, ev_101.id),
            (cq_112, cq_101),
        ),
        (
            "conditionKind",
            "工况类型",
            "conditionKind",
            "适用工况类别（unconditional/general/special_isolated）。",
            "OperatingCondition",
            "xsd:string",
            None,
            (ev_101.id, ev_112.id),
            (cq_101, cq_112),
        ),
        (
            "conditionRaw",
            "工况原文",
            "conditionRaw",
            "原文中的工况或适用条件表述。",
            "OperatingCondition",
            "xsd:string",
            None,
            (ev_101.id, ev_112.id),
            (cq_101, cq_112),
        ),
        (
            "conditionLogicStatus",
            "工况逻辑状态",
            "conditionLogicStatus",
            "多条件连接逻辑判定状态（NONE/SINGLE/AMBIGUOUS_PENDING）。",
            "OperatingCondition",
            "xsd:string",
            None,
            (ev_101.id, ev_112.id),
            (cq_101, cq_112),
        ),
        (
            "isQuarantinedException",
            "是否已隔离例外分支",
            "isQuarantinedException",
            "布尔标记：true 表示该分支为待业务裁定且已从一般工况查询中严格隔离的例外分支。",
            "OperatingCondition",
            "xsd:boolean",
            None,
            (ev_101.id, ev_112.id),
            (cq_101, cq_112),
        ),
    ]

    dp_map: dict[str, TBoxDatatypePropertyElement] = {}
    for key, label, en, defn, dom_key, xsd, unit_hint, ev_ids, cq_ids in dp_specs:
        eid = dpid(key)
        dp_map[key] = TBoxDatatypePropertyElement(
            elem_id=eid,
            iri=elem_iri(eid),
            label=label,
            english_label=en,
            definition=defn,
            domain_elem_id=cls_map[dom_key].elem_id,
            xsd_datatype=xsd,
            unit_hint=unit_hint,
            evidence_ids=ev_ids,
            cq_ids=cq_ids,
        )

    # 4) Build Real ABox Instances + Intermediate ConditionBindingNodes + Assertions
    instances_by_key: dict[str, ABoxInstance] = {}
    assertions: list[ABoxAssertion] = []
    condition_nodes: list[ConditionBindingNode] = []

    def add_ins(
        key: str,
        cls_key: str,
        label: str,
        role: str,
        provs: list[ProvenanceRef],
        *,
        prefix: str = "el-ins",
        aliases: tuple[str, ...] = (),
        cq_ids: tuple[str, ...] = (),
        condition_node_id: str | None = None,
    ) -> ABoxInstance:
        eid = make_id(prefix, cls_map[cls_key].elem_id, norm_text(key), metadata.batch_tag)
        ev_ids = tuple(dict.fromkeys(p.evidence_id for p in provs))
        ins = ABoxInstance(
            elem_id=eid,
            iri=elem_iri(eid),
            class_elem_id=cls_map[cls_key].elem_id,
            label=label,
            aliases=aliases,
            instance_role=role,  # type: ignore[arg-type]
            condition_node_id=condition_node_id,
            cq_ids=cq_ids,
            evidence_ids=ev_ids,
            provenance=tuple(provs),
        )
        instances_by_key[key] = ins
        return ins

    def add_obj(subj_key: str, op_key: str, obj_key: str, prov: ProvenanceRef) -> None:
        s_id = instances_by_key[subj_key].elem_id
        p_id = op_map[op_key].elem_id
        o_id = instances_by_key[obj_key].elem_id
        assertions.append(
            ABoxAssertion(
                assertion_id=make_id("asrt", s_id, p_id, o_id),
                subject_elem_id=s_id,
                predicate_elem_id=p_id,
                kind="object",
                object_elem_id=o_id,
                evidence_ids=(prov.evidence_id,),
                provenance=prov,
            )
        )

    def add_dat(
        subj_key: str,
        dp_key: str,
        val: str | float | bool,
        prov: ProvenanceRef,
    ) -> None:
        s_id = instances_by_key[subj_key].elem_id
        p_id = dp_map[dp_key].elem_id
        xsd = dp_map[dp_key].xsd_datatype
        assertions.append(
            ABoxAssertion(
                assertion_id=make_id("asrt", s_id, p_id, str(val), xsd),
                subject_elem_id=s_id,
                predicate_elem_id=p_id,
                kind="datatype",
                literal_value=val,
                xsd_datatype=xsd,
                evidence_ids=(prov.evidence_id,),
                provenance=prov,
            )
        )

    # Shared cross-clause component: 防水板 (appears in both A057 §5.2.5 and A112 §7.2.9!)
    p_wp_057 = _sub_prov(ev_057, "防水板")
    p_wp_112 = _sub_prov(ev_112, "防水板")
    add_ins(
        "waterproofing_sheet",
        "WaterproofingSheet",
        "防水板",
        "component",
        [p_wp_057, p_wp_112],
        cq_ids=(cq_057, cq_112),
    )

    # --- CQ 1: A112 (§7.2.9) 数值限值 2.2 m 以内 ---
    p112_full = _sub_prov(ev_112, ev_112.quote)
    p112_ans = _sub_prov(ev_112, "软管口与浇筑面垂直距离宜控制在 2.2 m 以内")
    p112_param = _sub_prov(ev_112, "软管口与浇筑面垂直距离")
    p112_hose = _sub_prov(ev_112, "软管")
    p112_lim = _sub_prov(ev_112, "2.2 m 以内")
    p112_impact = _sub_prov(ev_112, "防止混凝土拌合物直接冲击防水板")

    add_ins("clause_7_2_9", "NormativeClause", "DB61/T 1770—2023 §7.2.9", "clause", [p112_full], cq_ids=(cq_112,))
    add_dat("clause_7_2_9", "standardCode", "DB61/T 1770—2023", p112_full)
    add_dat("clause_7_2_9", "clauseNo", "7.2.9", p112_full)

    add_ins("proc_arch_pouring", "ConcretePouringProcess", "拱墙混凝土浇筑", "process", [p112_ans], cq_ids=(cq_112,))
    add_ins("equip_delivery_hose", "DeliveryHose", "输送管端部软管", "equipment", [p112_hose], cq_ids=(cq_112,))
    add_ins("param_vertical_dist", "ControlParameter", "软管口与浇筑面垂直距离", "parameter", [p112_param], cq_ids=(cq_112,))
    add_ins("hazard_direct_impact", "DamageHazard", "混凝土拌合物直接冲击防水板", "hazard", [p112_impact], cq_ids=(cq_112,))
    add_obj("hazard_direct_impact", "endangersComponent", "waterproofing_sheet", p112_impact)

    cnd_112_id = make_id("cnd", ev_112.result_sha256, ev_112.unit_id, 1, p112_ans.span, norm_text(p112_ans.quote_excerpt))
    req_112 = add_ins(
        "req_a112_vertical_dist",
        "ParameterLimitRequirement",
        "软管口与浇筑面垂直距离上限要求（§7.2.9）",
        "requirement_node",
        [p112_ans],
        prefix="el-req",
        cq_ids=(cq_112,),
        condition_node_id=cnd_112_id,
    )
    add_ins("cond_a112_uncond", "OperatingCondition", "拱墙衬砌软管浇筑常规条件", "condition_node", [p112_ans], cq_ids=(cq_112,))
    add_dat("cond_a112_uncond", "conditionKind", "unconditional", p112_ans)
    add_dat("cond_a112_uncond", "conditionRaw", "无附加条件", p112_ans)
    add_dat("cond_a112_uncond", "conditionLogicStatus", "NONE", p112_ans)
    add_dat("cond_a112_uncond", "isQuarantinedException", False, p112_ans)

    add_ins("lim_a112_2_2m", "QuantityLimit", "2.2 m 以内（<= 2.2 m）", "quantity_limit_node", [p112_lim], cq_ids=(cq_112,))
    add_dat("lim_a112_2_2m", "comparator", "<=", p112_lim)
    add_dat("lim_a112_2_2m", "comparatorRaw", "以内", p112_lim)
    add_dat("lim_a112_2_2m", "numericValue", 2.2, p112_lim)
    add_dat("lim_a112_2_2m", "unit", "m", p112_lim)
    add_dat("lim_a112_2_2m", "valueRaw", "2.2 m 以内", p112_lim)

    add_obj("clause_7_2_9", "prescribes", "req_a112_vertical_dist", p112_ans)
    add_obj("req_a112_vertical_dist", "constrainsProcess", "proc_arch_pouring", p112_ans)
    add_obj("req_a112_vertical_dist", "appliesToEquipment", "equip_delivery_hose", p112_full)
    add_obj("req_a112_vertical_dist", "constrainsParameter", "param_vertical_dist", p112_param)
    add_obj("req_a112_vertical_dist", "hasOperatingCondition", "cond_a112_uncond", p112_ans)
    add_obj("req_a112_vertical_dist", "hasQuantityLimit", "lim_a112_2_2m", p112_lim)
    add_obj("req_a112_vertical_dist", "protectsComponent", "waterproofing_sheet", p112_impact)
    add_dat("req_a112_vertical_dist", "modalityLevel", "recommended", p112_ans)
    add_dat("req_a112_vertical_dist", "modalityRaw", "宜", p112_ans)
    add_dat("req_a112_vertical_dist", "polarity", "positive", p112_ans)

    condition_nodes.append(
        ConditionBindingNode(
            node_id=cnd_112_id,
            elem_id=req_112.elem_id,
            cq_id=cq_112,
            unit_id=ev_112.unit_id,
            clause_no="7.2.9",
            branch=1,
            skeleton_class_id=SK_CLS["要求"],
            target_subject_elem_id=instances_by_key["equip_delivery_hose"].elem_id,
            target_parameter_elem_id=instances_by_key["param_vertical_dist"].elem_id,
            condition_kind="unconditional",
            condition_raw="无附加条件",
            condition_logic_status="NONE",
            is_quarantined_exception=False,
            modality_level="recommended",
            modality_raw="宜",
            polarity="positive",
            limit_spec=LimitSpec(
                kind="upper_bound",
                comparator="<=",
                comparator_raw="以内",
                numeric_value=2.2,
                unit="m",
                raw_text="2.2 m 以内",
            ),
            evidence_ids=(ev_112.id, ev_scope.id),
            provenance=p112_ans,
        )
    )

    # --- CQ 2: A111 (§7.2.8) 材料：拱墙混凝土配合比外加剂与掺和料 ---
    p111_full = _sub_prov(ev_111, ev_111.quote)
    p111_ans = _sub_prov(ev_111, "拱墙混凝土配合比设计宜同时加入硅粉等掺和料及减水剂等外加剂")
    p111_proc = _sub_prov(ev_111, "拱墙混凝土配合比设计")
    p111_mineral = _sub_prov(ev_111, "硅粉等掺和料")
    p111_chem = _sub_prov(ev_111, "减水剂等外加剂")

    add_ins("clause_7_2_8", "NormativeClause", "DB61/T 1770—2023 §7.2.8", "clause", [p111_full], cq_ids=(cq_111,))
    add_dat("clause_7_2_8", "standardCode", "DB61/T 1770—2023", p111_full)
    add_dat("clause_7_2_8", "clauseNo", "7.2.8", p111_full)

    add_ins("proc_mix_design", "ConcreteMixDesignProcess", "拱墙混凝土配合比设计", "process", [p111_proc], aliases=("拱墙混凝土配合比",), cq_ids=(cq_111,))
    add_ins("mat_mineral_admixture", "MineralAdmixture", "硅粉等掺和料", "material", [p111_mineral], aliases=("掺和料",), cq_ids=(cq_111,))
    add_dat("mat_mineral_admixture", "representativeExampleRaw", "硅粉等", p111_mineral)
    add_ins("mat_chemical_admixture", "ChemicalAdmixture", "减水剂等外加剂", "material", [p111_chem], aliases=("外加剂",), cq_ids=(cq_111,))
    add_dat("mat_chemical_admixture", "representativeExampleRaw", "减水剂等", p111_chem)

    cnd_111_id = make_id("cnd", ev_111.result_sha256, ev_111.unit_id, 1, p111_ans.span, norm_text(p111_ans.quote_excerpt))
    req_111 = add_ins(
        "req_a111_mix_materials",
        "MixDesignRequirement",
        "拱墙混凝土配合比同时加入掺和料与外加剂要求（§7.2.8）",
        "requirement_node",
        [p111_ans],
        prefix="el-req",
        cq_ids=(cq_111,),
        condition_node_id=cnd_111_id,
    )
    add_obj("clause_7_2_8", "prescribes", "req_a111_mix_materials", p111_ans)
    add_obj("req_a111_mix_materials", "constrainsProcess", "proc_mix_design", p111_proc)
    add_obj("req_a111_mix_materials", "coRequiresMaterial", "mat_mineral_admixture", p111_mineral)
    add_obj("req_a111_mix_materials", "coRequiresMaterial", "mat_chemical_admixture", p111_chem)
    add_dat("req_a111_mix_materials", "modalityLevel", "recommended", p111_ans)
    add_dat("req_a111_mix_materials", "modalityRaw", "宜", p111_ans)
    add_dat("req_a111_mix_materials", "polarity", "positive", p111_ans)
    add_dat("req_a111_mix_materials", "coAdditionSemantics", "simultaneous_co_addition", p111_ans)

    condition_nodes.append(
        ConditionBindingNode(
            node_id=cnd_111_id,
            elem_id=req_111.elem_id,
            cq_id=cq_111,
            unit_id=ev_111.unit_id,
            clause_no="7.2.8",
            branch=1,
            skeleton_class_id=SK_CLS["要求"],
            target_subject_elem_id=instances_by_key["proc_mix_design"].elem_id,
            target_parameter_elem_id=None,
            condition_kind="unconditional",
            condition_raw="无附加条件",
            condition_logic_status="NONE",
            is_quarantined_exception=False,
            modality_level="recommended",
            modality_raw="宜",
            polarity="positive",
            limit_spec=None,
            evidence_ids=(ev_111.id, ev_scope.id),
            provenance=p111_ans,
        )
    )

    # --- CQ 3: A045 (§4.4) 设备：二次衬砌整体衬砌台车 ---
    p045_full = _sub_prov(ev_045, ev_045.quote)
    p045_ans = _sub_prov(ev_045, "宜采用全液压自动行走、满足分仓布料的整体衬砌台车")
    p045_proc = _sub_prov(ev_045, "二次衬砌混凝土施工")
    p045_eq = _sub_prov(ev_045, "整体衬砌台车")
    p045_cap1 = _sub_prov(ev_045, "全液压自动行走")
    p045_cap2 = _sub_prov(ev_045, "满足分仓布料")

    add_ins("clause_4_4", "NormativeClause", "DB61/T 1770—2023 §4.4", "clause", [p045_full], cq_ids=(cq_045,))
    add_dat("clause_4_4", "standardCode", "DB61/T 1770—2023", p045_full)
    add_dat("clause_4_4", "clauseNo", "4.4", p045_full)

    add_ins("proc_sec_lining_concrete", "ConcretePouringProcess", "二次衬砌混凝土施工", "process", [p045_proc], cq_ids=(cq_045,))
    add_ins("equip_integral_trolley", "LiningTrolley", "整体衬砌台车", "equipment", [p045_eq], cq_ids=(cq_045,))
    add_ins("cap_hydraulic_walking", "EquipmentCapability", "全液压自动行走", "capability", [p045_cap1], cq_ids=(cq_045,))
    add_ins("cap_compartment_pouring", "EquipmentCapability", "满足分仓布料", "capability", [p045_cap2], cq_ids=(cq_045,))
    add_obj("equip_integral_trolley", "hasCapability", "cap_hydraulic_walking", p045_cap1)
    add_obj("equip_integral_trolley", "hasCapability", "cap_compartment_pouring", p045_cap2)

    cnd_045_id = make_id("cnd", ev_045.result_sha256, ev_045.unit_id, 1, p045_ans.span, norm_text(p045_ans.quote_excerpt))
    req_045 = add_ins(
        "req_a045_trolley_selection",
        "EquipmentSelectionRequirement",
        "二次衬砌混凝土施工推荐采用整体衬砌台车要求（§4.4）",
        "requirement_node",
        [p045_ans],
        prefix="el-req",
        cq_ids=(cq_045,),
        condition_node_id=cnd_045_id,
    )
    add_obj("clause_4_4", "prescribes", "req_a045_trolley_selection", p045_ans)
    add_obj("req_a045_trolley_selection", "constrainsProcess", "proc_sec_lining_concrete", p045_proc)
    add_obj("req_a045_trolley_selection", "recommendsEquipment", "equip_integral_trolley", p045_ans)
    add_dat("req_a045_trolley_selection", "modalityLevel", "recommended", p045_ans)
    add_dat("req_a045_trolley_selection", "modalityRaw", "宜", p045_ans)
    add_dat("req_a045_trolley_selection", "polarity", "positive", p045_ans)

    condition_nodes.append(
        ConditionBindingNode(
            node_id=cnd_045_id,
            elem_id=req_045.elem_id,
            cq_id=cq_045,
            unit_id=ev_045.unit_id,
            clause_no="4.4",
            branch=1,
            skeleton_class_id=SK_CLS["要求"],
            target_subject_elem_id=instances_by_key["equip_integral_trolley"].elem_id,
            target_parameter_elem_id=None,
            condition_kind="unconditional",
            condition_raw="无附加条件",
            condition_logic_status="NONE",
            is_quarantined_exception=False,
            modality_level="recommended",
            modality_raw="宜",
            polarity="positive",
            limit_spec=None,
            evidence_ids=(ev_045.id, ev_scope.id),
            provenance=p045_ans,
        )
    )

    # --- CQ 4: A101 (§7.2.1) 多条件工况：一般工况 9 m～12 m（严格隔离黄土/小半径例外分支） ---
    p101_full = _sub_prov(ev_101, ev_101.quote)
    p101_gen = _sub_prov(ev_101, "拱墙衬砌模板台车的长度一般为 9 m～12 m")
    p101_eq = _sub_prov(ev_101, "拱墙衬砌模板台车")
    p101_param = _sub_prov(ev_101, "拱墙衬砌模板台车的长度")
    p101_gen_lim = _sub_prov(ev_101, "9 m～12 m")
    p101_exc = _sub_prov(ev_101, "黄土隧道及平曲线半径小于 1200 m 的隧道台车长度不应大于 9 m")
    p101_exc_cond = _sub_prov(ev_101, "黄土隧道及平曲线半径小于 1200 m 的隧道")
    p101_exc_lim = _sub_prov(ev_101, "不应大于 9 m")

    add_ins("clause_7_2_1", "NormativeClause", "DB61/T 1770—2023 §7.2.1", "clause", [p101_full], cq_ids=(cq_101,))
    add_dat("clause_7_2_1", "standardCode", "DB61/T 1770—2023", p101_full)
    add_dat("clause_7_2_1", "clauseNo", "7.2.1", p101_full)

    add_ins("equip_arch_formwork_trolley", "LiningTrolley", "拱墙衬砌模板台车", "equipment", [p101_eq], cq_ids=(cq_101,))
    add_ins("param_trolley_length", "ControlParameter", "拱墙衬砌模板台车的长度", "parameter", [p101_param], aliases=("台车长度",), cq_ids=(cq_101,))

    # Branch 1: General operating condition (active target of CQ A101)
    cnd_101_gen_id = make_id("cnd", ev_101.result_sha256, ev_101.unit_id, 1, p101_gen.span, norm_text(p101_gen.quote_excerpt))
    req_101_gen = add_ins(
        "req_a101_general_length",
        "ParameterLimitRequirement",
        "拱墙衬砌模板台车一般工况长度要求（§7.2.1 分支 1）",
        "requirement_node",
        [p101_gen],
        prefix="el-req",
        cq_ids=(cq_101,),
        condition_node_id=cnd_101_gen_id,
    )
    add_ins("cond_a101_general", "OperatingCondition", "一般工况（§7.2.1）", "condition_node", [p101_gen], cq_ids=(cq_101,))
    add_dat("cond_a101_general", "conditionKind", "general", p101_gen)
    add_dat("cond_a101_general", "conditionRaw", "一般", p101_gen)
    add_dat("cond_a101_general", "conditionLogicStatus", "SINGLE", p101_gen)
    add_dat("cond_a101_general", "isQuarantinedException", False, p101_gen)

    add_ins("lim_a101_9_12m", "QuantityLimit", "9 m～12 m（一般工况区间）", "quantity_limit_node", [p101_gen_lim], cq_ids=(cq_101,))
    add_dat("lim_a101_9_12m", "comparator", "range_closed", p101_gen_lim)
    add_dat("lim_a101_9_12m", "comparatorRaw", "～", p101_gen_lim)
    add_dat("lim_a101_9_12m", "minValue", 9, p101_gen_lim)
    add_dat("lim_a101_9_12m", "maxValue", 12, p101_gen_lim)
    add_dat("lim_a101_9_12m", "unit", "m", p101_gen_lim)
    add_dat("lim_a101_9_12m", "valueRaw", "9 m～12 m", p101_gen_lim)

    add_obj("clause_7_2_1", "prescribes", "req_a101_general_length", p101_gen)
    add_obj("req_a101_general_length", "appliesToEquipment", "equip_arch_formwork_trolley", p101_eq)
    add_obj("req_a101_general_length", "constrainsParameter", "param_trolley_length", p101_param)
    add_obj("req_a101_general_length", "hasOperatingCondition", "cond_a101_general", p101_gen)
    add_obj("req_a101_general_length", "hasQuantityLimit", "lim_a101_9_12m", p101_gen_lim)
    add_dat("req_a101_general_length", "modalityLevel", "unspecified", p101_gen)
    add_dat("req_a101_general_length", "modalityRaw", "一般为", p101_gen)
    add_dat("req_a101_general_length", "polarity", "positive", p101_gen)

    condition_nodes.append(
        ConditionBindingNode(
            node_id=cnd_101_gen_id,
            elem_id=req_101_gen.elem_id,
            cq_id=cq_101,
            unit_id=ev_101.unit_id,
            clause_no="7.2.1",
            branch=1,
            skeleton_class_id=SK_CLS["要求"],
            target_subject_elem_id=instances_by_key["equip_arch_formwork_trolley"].elem_id,
            target_parameter_elem_id=instances_by_key["param_trolley_length"].elem_id,
            condition_kind="general",
            condition_raw="一般",
            condition_logic_status="SINGLE",
            is_quarantined_exception=False,
            modality_level="unspecified",
            modality_raw="一般为",
            polarity="positive",
            limit_spec=LimitSpec(
                kind="range_closed",
                comparator="range_closed",
                comparator_raw="～",
                min_value=9.0,
                max_value=12.0,
                unit="m",
                raw_text="9 m～12 m",
            ),
            evidence_ids=(ev_101.id, ev_scope.id),
            provenance=p101_gen,
        )
    )

    # Branch 2: Isolated / quarantined special exception boundary (NOT returned by general CQ!)
    cnd_101_exc_id = make_id("cnd", ev_101.result_sha256, ev_101.unit_id, 2, p101_exc.span, norm_text(p101_exc.quote_excerpt))
    req_101_exc = add_ins(
        "req_a101_special_isolated",
        "ParameterLimitRequirement",
        "拱墙衬砌模板台车特殊工况长度边界（§7.2.1 分支 2·隔离待裁定）",
        "requirement_node",
        [p101_exc],
        prefix="el-req",
        cq_ids=(),  # Strictly NOT mapped to general-condition CQ cq_101
        condition_node_id=cnd_101_exc_id,
    )
    add_ins("cond_a101_special_isolated", "OperatingCondition", "黄土隧道及平曲线半径小于 1200 m 的隧道（待裁定隔离边界）", "condition_node", [p101_exc_cond], cq_ids=())
    add_dat("cond_a101_special_isolated", "conditionKind", "special_isolated", p101_exc_cond)
    add_dat("cond_a101_special_isolated", "conditionRaw", "黄土隧道及平曲线半径小于 1200 m 的隧道", p101_exc_cond)
    add_dat("cond_a101_special_isolated", "conditionLogicStatus", "AMBIGUOUS_PENDING", p101_exc_cond)
    add_dat("cond_a101_special_isolated", "isQuarantinedException", True, p101_exc_cond)

    add_ins("lim_a101_le_9m_isolated", "QuantityLimit", "不应大于 9 m（特殊工况隔离限值）", "quantity_limit_node", [p101_exc_lim], cq_ids=())
    add_dat("lim_a101_le_9m_isolated", "comparator", "<=", p101_exc_lim)
    add_dat("lim_a101_le_9m_isolated", "comparatorRaw", "不应大于", p101_exc_lim)
    add_dat("lim_a101_le_9m_isolated", "numericValue", 9, p101_exc_lim)
    add_dat("lim_a101_le_9m_isolated", "unit", "m", p101_exc_lim)
    add_dat("lim_a101_le_9m_isolated", "valueRaw", "不应大于 9 m", p101_exc_lim)

    add_obj("clause_7_2_1", "prescribes", "req_a101_special_isolated", p101_exc)
    add_obj("req_a101_special_isolated", "appliesToEquipment", "equip_arch_formwork_trolley", p101_eq)
    add_obj("req_a101_special_isolated", "constrainsParameter", "param_trolley_length", p101_param)
    add_obj("req_a101_special_isolated", "hasOperatingCondition", "cond_a101_special_isolated", p101_exc_cond)
    add_obj("req_a101_special_isolated", "hasQuantityLimit", "lim_a101_le_9m_isolated", p101_exc_lim)
    add_obj("req_a101_special_isolated", "priorityOver", "req_a101_general_length", p101_exc)
    add_dat("req_a101_special_isolated", "modalityLevel", "prohibited", p101_exc)
    add_dat("req_a101_special_isolated", "modalityRaw", "不应", p101_exc)
    add_dat("req_a101_special_isolated", "polarity", "prohibition_isolated_pending", p101_exc)

    condition_nodes.append(
        ConditionBindingNode(
            node_id=cnd_101_exc_id,
            elem_id=req_101_exc.elem_id,
            cq_id=None,
            unit_id=ev_101.unit_id,
            clause_no="7.2.1",
            branch=2,
            skeleton_class_id=SK_CLS["要求"],
            target_subject_elem_id=instances_by_key["equip_arch_formwork_trolley"].elem_id,
            target_parameter_elem_id=instances_by_key["param_trolley_length"].elem_id,
            condition_kind="special_isolated",
            condition_raw="黄土隧道及平曲线半径小于 1200 m 的隧道",
            condition_logic_status="AMBIGUOUS_PENDING",
            is_quarantined_exception=True,
            priority_over_node_ids=(cnd_101_gen_id,),
            modality_level="prohibited",
            modality_raw="不应",
            polarity="prohibition_isolated_pending",
            limit_spec=LimitSpec(
                kind="upper_bound",
                comparator="<=",
                comparator_raw="不应大于",
                numeric_value=9.0,
                unit="m",
                raw_text="不应大于 9 m",
            ),
            review_flags=("scope_coordination", "isolated_exception_branch_pending_ruling"),
            evidence_ids=(ev_101.id, ev_scope.id),
            provenance=p101_exc,
        )
    )

    # --- CQ 5: A057 (§5.2.5) 强制性防风险约束：应防止划伤、刺破、烧伤防水板 ---
    p057_full = _sub_prov(ev_057, ev_057.quote)
    p057_ans = _sub_prov(ev_057, "应防止划伤、刺破、烧伤防水板")
    p057_proc = _sub_prov(ev_057, "钢筋安装")
    p057_h1 = _sub_prov(ev_057, "划伤")
    p057_h2 = _sub_prov(ev_057, "刺破")
    p057_h3 = _sub_prov(ev_057, "烧伤")

    add_ins("clause_5_2_5", "NormativeClause", "DB61/T 1770—2023 §5.2.5", "clause", [p057_full], cq_ids=(cq_057,))
    add_dat("clause_5_2_5", "standardCode", "DB61/T 1770—2023", p057_full)
    add_dat("clause_5_2_5", "clauseNo", "5.2.5", p057_full)

    add_ins("proc_rebar_install", "RebarInstallationProcess", "钢筋安装", "process", [p057_proc], aliases=("钢筋安装过程",), cq_ids=(cq_057,))
    add_ins("hazard_scratch", "DamageHazard", "划伤", "hazard", [p057_h1], cq_ids=(cq_057,))
    add_ins("hazard_puncture", "DamageHazard", "刺破", "hazard", [p057_h2], cq_ids=(cq_057,))
    add_ins("hazard_burn", "DamageHazard", "烧伤", "hazard", [p057_h3], cq_ids=(cq_057,))
    for hk, hp in (("hazard_scratch", p057_h1), ("hazard_puncture", p057_h2), ("hazard_burn", p057_h3)):
        add_obj(hk, "endangersComponent", "waterproofing_sheet", hp)

    cnd_057_id = make_id("cnd", ev_057.result_sha256, ev_057.unit_id, 1, p057_ans.span, norm_text(p057_ans.quote_excerpt))
    req_057 = add_ins(
        "req_a057_prevent_wp_damage",
        "PreventiveRequirement",
        "钢筋安装过程中应防止划伤、刺破、烧伤防水板约束（§5.2.5）",
        "requirement_node",
        [p057_ans],
        prefix="el-req",
        cq_ids=(cq_057,),
        condition_node_id=cnd_057_id,
    )
    add_obj("clause_5_2_5", "prescribes", "req_a057_prevent_wp_damage", p057_ans)
    add_obj("req_a057_prevent_wp_damage", "constrainsProcess", "proc_rebar_install", p057_proc)
    add_obj("req_a057_prevent_wp_damage", "preventsHazard", "hazard_scratch", p057_h1)
    add_obj("req_a057_prevent_wp_damage", "preventsHazard", "hazard_puncture", p057_h2)
    add_obj("req_a057_prevent_wp_damage", "preventsHazard", "hazard_burn", p057_h3)
    add_obj("req_a057_prevent_wp_damage", "protectsComponent", "waterproofing_sheet", p_wp_057)
    add_dat("req_a057_prevent_wp_damage", "modalityLevel", "required", p057_ans)
    add_dat("req_a057_prevent_wp_damage", "modalityRaw", "应", p057_ans)
    add_dat("req_a057_prevent_wp_damage", "polarity", "preventive_mandatory", p057_ans)

    condition_nodes.append(
        ConditionBindingNode(
            node_id=cnd_057_id,
            elem_id=req_057.elem_id,
            cq_id=cq_057,
            unit_id=ev_057.unit_id,
            clause_no="5.2.5",
            branch=1,
            skeleton_class_id=SK_CLS["要求"],
            target_subject_elem_id=instances_by_key["proc_rebar_install"].elem_id,
            target_parameter_elem_id=None,
            condition_kind="unconditional",
            condition_raw="无附加条件",
            condition_logic_status="NONE",
            is_quarantined_exception=False,
            modality_level="required",
            modality_raw="应",
            polarity="preventive_mandatory",
            limit_spec=None,
            review_flags=("substitute_for_missing_strict_prohibition_in_o3_v4",),
            evidence_ids=(ev_057.id, ev_scope.id),
            provenance=p057_ans,
        )
    )

    # 5) Build O4 Query Skeletons (every step strictly references canonical `elem_id`!)
    sparql_prefix_header = (
        f"PREFIX ont: <{ONT_NAMESPACE}>\n"
        f"PREFIX rdf: <{RDF_NS}>\n"
        f"PREFIX rdfs: <{RDFS_NS}>\n"
        f"PREFIX xsd: <{XSD_NS}>\n"
    )

    q_a112 = (
        sparql_prefix_header
        + "SELECT ?req ?paramLabel ?condKind ?quarantined ?comp ?compRaw ?val ?unit ?mod ?modRaw ?ev WHERE {\n"
        + f"  ?req rdf:type ont:{cls_map['ParameterLimitRequirement'].elem_id} ;\n"
        + f"       ont:{op_map['constrainsParameter'].elem_id} ?param ;\n"
        + f"       ont:{op_map['hasOperatingCondition'].elem_id} ?cond ;\n"
        + f"       ont:{op_map['hasQuantityLimit'].elem_id} ?lim ;\n"
        + f"       ont:{dp_map['modalityLevel'].elem_id} ?mod ;\n"
        + f"       ont:{dp_map['modalityRaw'].elem_id} ?modRaw ;\n"
        + "       ont:hasEvidence ?ev .\n"
        + '  ?param rdfs:label ?paramLabel . FILTER(STR(?paramLabel) = "软管口与浇筑面垂直距离")\n'
        + f"  ?cond ont:{dp_map['conditionKind'].elem_id} ?condKind ;\n"
        + f"        ont:{dp_map['isQuarantinedException'].elem_id} ?quarantined .\n"
        + '  FILTER(?condKind = "unconditional" && ?quarantined = false)\n'
        + f"  ?lim ont:{dp_map['comparator'].elem_id} ?comp ;\n"
        + f"       ont:{dp_map['comparatorRaw'].elem_id} ?compRaw ;\n"
        + f"       ont:{dp_map['numericValue'].elem_id} ?val ;\n"
        + f"       ont:{dp_map['unit'].elem_id} ?unit .\n"
        + "}"
    )

    q_a111 = (
        sparql_prefix_header
        + "SELECT ?req ?procLabel ?matLabel ?repRaw ?coAdd ?mod ?modRaw ?ev WHERE {\n"
        + f"  ?req rdf:type ont:{cls_map['MixDesignRequirement'].elem_id} ;\n"
        + f"       ont:{op_map['constrainsProcess'].elem_id} ?proc ;\n"
        + f"       ont:{op_map['coRequiresMaterial'].elem_id} ?mat ;\n"
        + f"       ont:{dp_map['coAdditionSemantics'].elem_id} ?coAdd ;\n"
        + f"       ont:{dp_map['modalityLevel'].elem_id} ?mod ;\n"
        + f"       ont:{dp_map['modalityRaw'].elem_id} ?modRaw ;\n"
        + "       ont:hasEvidence ?ev .\n"
        + '  ?proc rdfs:label ?procLabel . FILTER(STR(?procLabel) = "拱墙混凝土配合比设计")\n'
        + "  ?mat rdfs:label ?matLabel ;\n"
        + f"       ont:{dp_map['representativeExampleRaw'].elem_id} ?repRaw .\n"
        + "} ORDER BY ?matLabel"
    )

    q_a045 = (
        sparql_prefix_header
        + "SELECT ?req ?procLabel ?eqLabel ?capLabel ?mod ?modRaw ?ev WHERE {\n"
        + f"  ?req rdf:type ont:{cls_map['EquipmentSelectionRequirement'].elem_id} ;\n"
        + f"       ont:{op_map['constrainsProcess'].elem_id} ?proc ;\n"
        + f"       ont:{op_map['recommendsEquipment'].elem_id} ?eq ;\n"
        + f"       ont:{dp_map['modalityLevel'].elem_id} ?mod ;\n"
        + f"       ont:{dp_map['modalityRaw'].elem_id} ?modRaw ;\n"
        + "       ont:hasEvidence ?ev .\n"
        + '  ?proc rdfs:label ?procLabel . FILTER(STR(?procLabel) = "二次衬砌混凝土施工")\n'
        + "  ?eq rdfs:label ?eqLabel ;\n"
        + f"      ont:{op_map['hasCapability'].elem_id} ?cap .\n"
        + "  ?cap rdfs:label ?capLabel .\n"
        + "} ORDER BY ?capLabel"
    )

    q_a101 = (
        sparql_prefix_header
        + "SELECT ?req ?eqLabel ?paramLabel ?condKind ?condRaw ?comp ?minVal ?maxVal ?unit ?mod ?modRaw ?ev WHERE {\n"
        + f"  ?req rdf:type ont:{cls_map['ParameterLimitRequirement'].elem_id} ;\n"
        + f"       ont:{op_map['appliesToEquipment'].elem_id} ?eq ;\n"
        + f"       ont:{op_map['constrainsParameter'].elem_id} ?param ;\n"
        + f"       ont:{op_map['hasOperatingCondition'].elem_id} ?cond ;\n"
        + f"       ont:{op_map['hasQuantityLimit'].elem_id} ?lim ;\n"
        + f"       ont:{dp_map['modalityLevel'].elem_id} ?mod ;\n"
        + f"       ont:{dp_map['modalityRaw'].elem_id} ?modRaw ;\n"
        + "       ont:hasEvidence ?ev .\n"
        + '  ?eq rdfs:label ?eqLabel . FILTER(STR(?eqLabel) = "拱墙衬砌模板台车")\n'
        + '  ?param rdfs:label ?paramLabel . FILTER(STR(?paramLabel) = "拱墙衬砌模板台车的长度")\n'
        + f"  ?cond ont:{dp_map['conditionKind'].elem_id} ?condKind ;\n"
        + f"        ont:{dp_map['conditionRaw'].elem_id} ?condRaw ;\n"
        + f"        ont:{dp_map['isQuarantinedException'].elem_id} false .\n"
        + '  FILTER(?condKind = "general")\n'
        + f"  ?lim ont:{dp_map['comparator'].elem_id} ?comp ;\n"
        + f"       ont:{dp_map['minValue'].elem_id} ?minVal ;\n"
        + f"       ont:{dp_map['maxValue'].elem_id} ?maxVal ;\n"
        + f"       ont:{dp_map['unit'].elem_id} ?unit .\n"
        + "}"
    )

    q_a057 = (
        sparql_prefix_header
        + "SELECT ?req ?procLabel ?hazLabel ?compLabel ?mod ?modRaw ?pol ?ev WHERE {\n"
        + f"  ?req rdf:type ont:{cls_map['PreventiveRequirement'].elem_id} ;\n"
        + f"       ont:{op_map['constrainsProcess'].elem_id} ?proc ;\n"
        + f"       ont:{op_map['preventsHazard'].elem_id} ?haz ;\n"
        + f"       ont:{op_map['protectsComponent'].elem_id} ?comp ;\n"
        + f"       ont:{dp_map['modalityLevel'].elem_id} ?mod ;\n"
        + f"       ont:{dp_map['modalityRaw'].elem_id} ?modRaw ;\n"
        + f"       ont:{dp_map['polarity'].elem_id} ?pol ;\n"
        + "       ont:hasEvidence ?ev .\n"
        + '  ?proc rdfs:label ?procLabel . FILTER(STR(?procLabel) = "钢筋安装")\n'
        + f"  ?haz rdfs:label ?hazLabel ; ont:{op_map['endangersComponent'].elem_id} ?comp .\n"
        + "  ?comp rdfs:label ?compLabel .\n"
        + "} ORDER BY ?hazLabel"
    )

    query_skeletons = (
        O4QuerySkeleton(
            cq_id=cq_112,
            unit_code="A112",
            clause_no="7.2.9",
            target_category="数值限值",
            coverage_status="direct",
            question=selected_o3_rows[112]["question"],
            expected_answer=selected_o3_rows[112]["display_answer"],
            anchor=selected_o3_rows[112]["anchor"],
            answer_type=selected_reg[cq_112]["answer_type"],
            uses_intermediate_node=True,
            intermediate_node_ids=(cnd_112_id,),
            target_elem_ids=(
                cls_map["ParameterLimitRequirement"].elem_id,
                cls_map["ControlParameter"].elem_id,
                cls_map["QuantityLimit"].elem_id,
                op_map["constrainsParameter"].elem_id,
                op_map["hasQuantityLimit"].elem_id,
                dp_map["comparator"].elem_id,
                dp_map["numericValue"].elem_id,
                dp_map["unit"].elem_id,
                dp_map["modalityRaw"].elem_id,
            ),
            skeleton_class_anchors=(SK_CLS["要求"], SK_CLS["指标"], SK_CLS["设备"], SK_CLS["构件"]),
            skeleton_relation_anchors=(SK_REL["限定参数"], SK_REL["适用设备"], SK_REL["适用构件"]),
            pattern_guards=("quantity_value", "normative_requirement"),
            query_steps=(
                O4QuerySkeletonStep(
                    step_no=1,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["ParameterLimitRequirement"].elem_id,
                    predicate_elem_id=op_map["constrainsParameter"].elem_id,
                    object_var="?param",
                    object_type_or_datatype=cls_map["ControlParameter"].elem_id,
                    role_note="定位参数「软管口与浇筑面垂直距离」",
                ),
                O4QuerySkeletonStep(
                    step_no=2,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["ParameterLimitRequirement"].elem_id,
                    predicate_elem_id=op_map["hasQuantityLimit"].elem_id,
                    object_var="?lim",
                    object_type_or_datatype=cls_map["QuantityLimit"].elem_id,
                    role_note="经中间节点读取结构化量值限值节点",
                ),
                O4QuerySkeletonStep(
                    step_no=3,
                    subject_var="?lim",
                    subject_class_elem_id=cls_map["QuantityLimit"].elem_id,
                    predicate_elem_id=dp_map["numericValue"].elem_id,
                    object_var="?val",
                    object_type_or_datatype="xsd:decimal",
                    role_note="读取上限数值 2.2，配对比较符 <=（以内）与单位 m",
                ),
            ),
            sparql_query=q_a112,
            expected_structured_result={
                "parameter": "软管口与浇筑面垂直距离",
                "condition_kind": "unconditional",
                "is_quarantined_exception": False,
                "comparator": "<=",
                "comparator_raw": "以内",
                "numeric_value": 2.2,
                "unit": "m",
                "modality_level": "recommended",
                "modality_raw": "宜",
                "evidence_id": ev_112.id,
            },
            provenance=p112_ans,
        ),
        O4QuerySkeleton(
            cq_id=cq_111,
            unit_code="A111",
            clause_no="7.2.8",
            target_category="材料",
            coverage_status="direct",
            question=selected_o3_rows[111]["question"],
            expected_answer=selected_o3_rows[111]["display_answer"],
            anchor=selected_o3_rows[111]["anchor"],
            answer_type=selected_reg[cq_111]["answer_type"],
            uses_intermediate_node=True,
            intermediate_node_ids=(cnd_111_id,),
            target_elem_ids=(
                cls_map["MixDesignRequirement"].elem_id,
                cls_map["ConcreteMixDesignProcess"].elem_id,
                cls_map["MineralAdmixture"].elem_id,
                cls_map["ChemicalAdmixture"].elem_id,
                op_map["constrainsProcess"].elem_id,
                op_map["coRequiresMaterial"].elem_id,
                dp_map["coAdditionSemantics"].elem_id,
                dp_map["representativeExampleRaw"].elem_id,
                dp_map["modalityRaw"].elem_id,
            ),
            skeleton_class_anchors=(SK_CLS["要求"], SK_CLS["工序"], SK_CLS["材料"]),
            skeleton_relation_anchors=(SK_REL["约束工序"], SK_REL["适用材料"]),
            pattern_guards=("normative_requirement", "process_participation"),
            query_steps=(
                O4QuerySkeletonStep(
                    step_no=1,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["MixDesignRequirement"].elem_id,
                    predicate_elem_id=op_map["constrainsProcess"].elem_id,
                    object_var="?proc",
                    object_type_or_datatype=cls_map["ConcreteMixDesignProcess"].elem_id,
                    role_note="定位工序「拱墙混凝土配合比设计」",
                ),
                O4QuerySkeletonStep(
                    step_no=2,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["MixDesignRequirement"].elem_id,
                    predicate_elem_id=op_map["coRequiresMaterial"].elem_id,
                    object_var="?mat",
                    object_type_or_datatype=cls_map["ConstructionMaterial"].elem_id,
                    role_note="枚举需同时加入的两类材料（掺和料、外加剂）",
                ),
                O4QuerySkeletonStep(
                    step_no=3,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["MixDesignRequirement"].elem_id,
                    predicate_elem_id=dp_map["coAdditionSemantics"].elem_id,
                    object_var="?coAdd",
                    object_type_or_datatype="xsd:string",
                    role_note="核验同时加入语义与情态词「宜」",
                ),
            ),
            sparql_query=q_a111,
            expected_structured_result={
                "process": "拱墙混凝土配合比设计",
                "materials": ["减水剂等外加剂", "硅粉等掺和料"],
                "representative_examples": ["减水剂等", "硅粉等"],
                "material_examples": {
                    "硅粉等掺和料": "硅粉等",
                    "减水剂等外加剂": "减水剂等",
                },
                "co_addition_semantics": "simultaneous_co_addition",
                "modality_level": "recommended",
                "modality_raw": "宜",
                "evidence_id": ev_111.id,
            },
            provenance=p111_ans,
        ),
        O4QuerySkeleton(
            cq_id=cq_045,
            unit_code="A045",
            clause_no="4.4",
            target_category="设备",
            coverage_status="direct",
            question=selected_o3_rows[45]["question"],
            expected_answer=selected_o3_rows[45]["display_answer"],
            anchor=selected_o3_rows[45]["anchor"],
            answer_type=selected_reg[cq_045]["answer_type"],
            uses_intermediate_node=True,
            intermediate_node_ids=(cnd_045_id,),
            target_elem_ids=(
                cls_map["EquipmentSelectionRequirement"].elem_id,
                cls_map["ConcretePouringProcess"].elem_id,
                cls_map["LiningTrolley"].elem_id,
                cls_map["EquipmentCapability"].elem_id,
                op_map["constrainsProcess"].elem_id,
                op_map["recommendsEquipment"].elem_id,
                op_map["hasCapability"].elem_id,
                dp_map["modalityRaw"].elem_id,
            ),
            skeleton_class_anchors=(SK_CLS["要求"], SK_CLS["工序"], SK_CLS["设备"]),
            skeleton_relation_anchors=(SK_REL["约束工序"], SK_REL["使用设备"], SK_REL["具备"]),
            pattern_guards=("normative_requirement", "process_participation"),
            query_steps=(
                O4QuerySkeletonStep(
                    step_no=1,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["EquipmentSelectionRequirement"].elem_id,
                    predicate_elem_id=op_map["constrainsProcess"].elem_id,
                    object_var="?proc",
                    object_type_or_datatype=cls_map["ConcretePouringProcess"].elem_id,
                    role_note="定位工序「二次衬砌混凝土施工」",
                ),
                O4QuerySkeletonStep(
                    step_no=2,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["EquipmentSelectionRequirement"].elem_id,
                    predicate_elem_id=op_map["recommendsEquipment"].elem_id,
                    object_var="?eq",
                    object_type_or_datatype=cls_map["LiningTrolley"].elem_id,
                    role_note="获取推荐主设备「整体衬砌台车」",
                ),
                O4QuerySkeletonStep(
                    step_no=3,
                    subject_var="?eq",
                    subject_class_elem_id=cls_map["LiningTrolley"].elem_id,
                    predicate_elem_id=op_map["hasCapability"].elem_id,
                    object_var="?cap",
                    object_type_or_datatype=cls_map["EquipmentCapability"].elem_id,
                    role_note="获取设备两项功能特征（全液压自动行走、满足分仓布料）",
                ),
            ),
            sparql_query=q_a045,
            expected_structured_result={
                "process": "二次衬砌混凝土施工",
                "equipment": "整体衬砌台车",
                "capabilities": ["全液压自动行走", "满足分仓布料"],
                "modality_level": "recommended",
                "modality_raw": "宜",
                "evidence_id": ev_045.id,
            },
            provenance=p045_ans,
        ),
        O4QuerySkeleton(
            cq_id=cq_101,
            unit_code="A101",
            clause_no="7.2.1",
            target_category="多条件工况",
            coverage_status="partial_general_branch",
            question=selected_o3_rows[101]["question"],
            expected_answer=selected_o3_rows[101]["display_answer"],
            anchor=selected_o3_rows[101]["anchor"],
            answer_type=selected_reg[cq_101]["answer_type"],
            uses_intermediate_node=True,
            intermediate_node_ids=(cnd_101_gen_id, cnd_101_exc_id),
            target_elem_ids=(
                cls_map["ParameterLimitRequirement"].elem_id,
                cls_map["LiningTrolley"].elem_id,
                cls_map["ControlParameter"].elem_id,
                cls_map["OperatingCondition"].elem_id,
                cls_map["QuantityLimit"].elem_id,
                op_map["appliesToEquipment"].elem_id,
                op_map["constrainsParameter"].elem_id,
                op_map["hasOperatingCondition"].elem_id,
                op_map["hasQuantityLimit"].elem_id,
                dp_map["conditionKind"].elem_id,
                dp_map["isQuarantinedException"].elem_id,
                dp_map["minValue"].elem_id,
                dp_map["maxValue"].elem_id,
                dp_map["unit"].elem_id,
            ),
            skeleton_class_anchors=(SK_CLS["要求"], SK_CLS["设备"], SK_CLS["指标"]),
            skeleton_relation_anchors=(SK_REL["适用设备"], SK_REL["限定参数"]),
            pattern_guards=("nary_condition", "quantity_value", "normative_requirement"),
            query_steps=(
                O4QuerySkeletonStep(
                    step_no=1,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["ParameterLimitRequirement"].elem_id,
                    predicate_elem_id=op_map["appliesToEquipment"].elem_id,
                    object_var="?eq",
                    object_type_or_datatype=cls_map["LiningTrolley"].elem_id,
                    role_note="定位设备「拱墙衬砌模板台车」与指标「长度」",
                ),
                O4QuerySkeletonStep(
                    step_no=2,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["ParameterLimitRequirement"].elem_id,
                    predicate_elem_id=op_map["hasOperatingCondition"].elem_id,
                    object_var="?cond",
                    object_type_or_datatype=cls_map["OperatingCondition"].elem_id,
                    role_note="经中间节点过滤 conditionKind=general 且 isQuarantinedException=false，隔离黄土/小半径特例",
                ),
                O4QuerySkeletonStep(
                    step_no=3,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["ParameterLimitRequirement"].elem_id,
                    predicate_elem_id=op_map["hasQuantityLimit"].elem_id,
                    object_var="?lim",
                    object_type_or_datatype=cls_map["QuantityLimit"].elem_id,
                    role_note="读取一般工况闭区间 [9, 12] m，严禁串入 <= 9 m 特例值",
                ),
            ),
            sparql_query=q_a101,
            expected_structured_result={
                "equipment": "拱墙衬砌模板台车",
                "parameter": "拱墙衬砌模板台车的长度",
                "condition_kind": "general",
                "condition_raw": "一般",
                "comparator": "range_closed",
                "min_value": 9.0,
                "max_value": 12.0,
                "unit": "m",
                "modality_level": "unspecified",
                "modality_raw": "一般为",
                "excluded_exception_markers": ["黄土隧道", "平曲线半径小于", "1200"],
                "evidence_id": ev_101.id,
            },
            provenance=p101_gen,
        ),
        O4QuerySkeleton(
            cq_id=cq_057,
            unit_code="A057",
            clause_no="5.2.5",
            target_category="强制性防风险约束（严禁/不得缺类替代）",
            coverage_status="substitute_missing_strict_prohibition",
            question=selected_o3_rows[57]["question"],
            expected_answer=selected_o3_rows[57]["display_answer"],
            anchor=selected_o3_rows[57]["anchor"],
            answer_type=selected_reg[cq_057]["answer_type"],
            uses_intermediate_node=True,
            intermediate_node_ids=(cnd_057_id,),
            target_elem_ids=(
                cls_map["PreventiveRequirement"].elem_id,
                cls_map["RebarInstallationProcess"].elem_id,
                cls_map["DamageHazard"].elem_id,
                cls_map["WaterproofingSheet"].elem_id,
                op_map["constrainsProcess"].elem_id,
                op_map["preventsHazard"].elem_id,
                op_map["protectsComponent"].elem_id,
                dp_map["modalityRaw"].elem_id,
                dp_map["polarity"].elem_id,
            ),
            skeleton_class_anchors=(SK_CLS["要求"], SK_CLS["工序"], SK_CLS["质量偏差"], SK_CLS["构件"]),
            skeleton_relation_anchors=(SK_REL["约束工序"], SK_REL["预防"], SK_REL["适用构件"]),
            pattern_guards=("normative_requirement", "process_participation"),
            query_steps=(
                O4QuerySkeletonStep(
                    step_no=1,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["PreventiveRequirement"].elem_id,
                    predicate_elem_id=op_map["constrainsProcess"].elem_id,
                    object_var="?proc",
                    object_type_or_datatype=cls_map["RebarInstallationProcess"].elem_id,
                    role_note="定位施工阶段「钢筋安装」",
                ),
                O4QuerySkeletonStep(
                    step_no=2,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["PreventiveRequirement"].elem_id,
                    predicate_elem_id=op_map["preventsHazard"].elem_id,
                    object_var="?haz",
                    object_type_or_datatype=cls_map["DamageHazard"].elem_id,
                    role_note="枚举三类受防范损害行为（划伤、刺破、烧伤）",
                ),
                O4QuerySkeletonStep(
                    step_no=3,
                    subject_var="?req",
                    subject_class_elem_id=cls_map["PreventiveRequirement"].elem_id,
                    predicate_elem_id=op_map["protectsComponent"].elem_id,
                    object_var="?comp",
                    object_type_or_datatype=cls_map["WaterproofingSheet"].elem_id,
                    role_note="确认受保护构件「防水板」与强制情态「应」",
                ),
            ),
            sparql_query=q_a057,
            expected_structured_result={
                "process": "钢筋安装",
                "hazards": ["划伤", "刺破", "烧伤"],
                "protected_component": "防水板",
                "modality_level": "required",
                "modality_raw": "应",
                "polarity": "preventive_mandatory",
                "evidence_id": ev_057.id,
            },
            provenance=p057_ans,
        ),
    )

    evidences = (ev_112, ev_111, ev_045, ev_101, ev_057, ev_scope)
    classes_t = tuple(cls_map.values())
    obj_props_t = tuple(op_map.values())
    data_props_t = tuple(dp_map.values())
    instances_t = tuple(instances_by_key.values())
    assertions_t = tuple(assertions)
    cond_nodes_t = tuple(condition_nodes)

    ttl_text, owl_text, jsonld_text, triple_count = _compile_rdf(
        metadata, classes_t, obj_props_t, data_props_t, instances_t, assertions_t
    )

    history_after = snapshot_o3_history(runs_root)
    if history_after != history_before:
        raise RuntimeError("O3 historical cache mutated during SAMOD Batch 1 build")

    bundle = SamodBatch1Bundle(
        metadata=metadata,
        history_digests_before=history_before,
        history_digests_after=history_after,
        evidences=evidences,
        classes=classes_t,
        object_properties=obj_props_t,
        datatype_properties=data_props_t,
        condition_nodes=cond_nodes_t,
        query_skeletons=query_skeletons,
        instances=instances_t,
        assertions=assertions_t,
        ttl_text=ttl_text,
        owl_text=owl_text,
        jsonld_text=jsonld_text,
        triple_count=triple_count,
        skeleton_raw=skeleton_raw,
        o3_rows=selected_o3_rows,
        o3_registry=selected_reg,
        o3_expected=selected_exp,
    )

    if write_outputs and out_dir is not None:
        write_samod_bundle_outputs(bundle, out_dir)

    return bundle


def write_samod_bundle_outputs(bundle: SamodBatch1Bundle, out_dir: Path) -> None:
    """Also protect direct builder callers, which do not go through the CLI."""
    from .tests_runner import run_all_samod_tests

    if not run_all_samod_tests(bundle)["overall_passed"]:
        raise ValueError("SAMOD validation failed; refusing to publish")
    _publish_validated_bundle(bundle, out_dir)


def _publish_validated_bundle(bundle: SamodBatch1Bundle, out_dir: Path) -> None:
    """Verify staged bytes against the parsed strings before touching formal files."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out_dir, prefix=".samod-") as tmp:
        staged = {
            Path(tmp) / "ontology.ttl": bundle.ttl_text,
            Path(tmp) / "ontology.owl": bundle.owl_text,
            Path(tmp) / "ontology.jsonld": bundle.jsonld_text,
        }
        for path, text in staged.items():
            _atomic_write_text(path, text)
        for path, text in staged.items():
            if path.read_bytes() != text.encode("utf-8"):
                raise OSError(f"Staged RDF differs from validated bytes: {path.name}")
        _write_source_files(bundle, out_dir)
        compiled = out_dir / "compiled"
        compiled.mkdir(exist_ok=True)
        for path in staged:
            path.replace(compiled / path.name)


def _write_source_files(bundle: SamodBatch1Bundle, out_dir: Path) -> None:
    _atomic_write_json(out_dir / "batch_metadata.json", bundle.metadata.model_dump(mode="json"))
    _atomic_write_jsonl(
        out_dir / "ir" / "evidence.jsonl",
        [e.model_dump(mode="json") for e in bundle.evidences],
    )
    _atomic_write_json(
        out_dir / "o4" / "o4_query_skeletons.json",
        [q.model_dump(mode="json") for q in bundle.query_skeletons],
    )
    _atomic_write_jsonl(
        out_dir / "o4" / "condition_nodes.jsonl",
        [c.model_dump(mode="json") for c in bundle.condition_nodes],
    )
    _atomic_write_jsonl(
        out_dir / "tbox" / "classes.jsonl",
        [c.model_dump(mode="json") for c in bundle.classes],
    )
    _atomic_write_jsonl(
        out_dir / "tbox" / "object_properties.jsonl",
        [p.model_dump(mode="json") for p in bundle.object_properties],
    )
    _atomic_write_jsonl(
        out_dir / "tbox" / "datatype_properties.jsonl",
        [p.model_dump(mode="json") for p in bundle.datatype_properties],
    )
    _atomic_write_jsonl(
        out_dir / "abox" / "instances.jsonl",
        [i.model_dump(mode="json") for i in bundle.instances],
    )
    _atomic_write_jsonl(
        out_dir / "abox" / "assertions.jsonl",
        [a.model_dump(mode="json") for a in bundle.assertions],
    )
