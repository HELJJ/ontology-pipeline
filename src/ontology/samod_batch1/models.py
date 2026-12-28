"""Strict Pydantic v2 schemas and deterministic ID utilities for SAMOD Batch 1 (O4-O9).

Aligns with S2 IR (`urn:ontology:<project_slug>:<id>`, 16-hex deterministic SHA-256 IDs),
O2 v0.8 top-level skeleton (`sk-cls-*` / `sk-rel-*`), and O4-O9 `elem_id` contracts.
Explicitly tagged as `experimental / samod_batch1` so future O2 v0.7/v0.8 expert reviews
can smoothly synchronize skeleton anchors and rules.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PROJECT_SLUG = "tunnel-secondary-lining"
ONT_NAMESPACE = f"urn:ontology:{PROJECT_SLUG}:"
RELEASE_STAGE = "experimental"
BATCH_TAG = "samod_batch1"
ALLOWED_XSD_DATATYPES: frozenset[str] = frozenset(
    {
        "xsd:string",
        "xsd:integer",
        "xsd:decimal",
        "xsd:boolean",
        "xsd:date",
        "xsd:dateTime",
        "xsd:anyURI",
    }
)


def norm_text(text: str) -> str:
    """NFKC + casefold + collapse whitespace normalization for deterministic hashing."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).strip()).casefold()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(obj: Any) -> str:
    return sha256_bytes(canonical_json(obj).encode("utf-8"))


def make_id(prefix: str, *keys: Any) -> str:
    """Generate deterministic `<prefix>-<16hex>` identifier (never LLM-invented)."""
    return f"{prefix}-{fingerprint(list(keys))[:16]}"


def elem_iri(elem_id: str) -> str:
    """Map deterministic ID to canonical project IRI."""
    return f"{ONT_NAMESPACE}{elem_id}"


class StrictRecord(BaseModel):
    """Frozen, strict, extra-forbid base model matching S2 IR conventions."""

    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
    )


class PdfLocator(StrictRecord):
    physical_page: int = Field(ge=1)
    page_idx: int = Field(ge=0)
    block_idx: int = Field(ge=0)
    block_path: str = Field(min_length=1)
    bbox: tuple[float, float, float, float]
    subpath: str | None = None
    printed: str | None = None

    @model_validator(mode="after")
    def _check_locator(self) -> PdfLocator:
        if self.physical_page != self.page_idx + 1:
            raise ValueError("physical_page must equal page_idx + 1")
        expected_path = f"/pages/{self.page_idx}/blocks/{self.block_idx}"
        if self.block_path != expected_path:
            raise ValueError(f"block_path mismatch: {self.block_path} != {expected_path}")
        x0, y0, x1, y1 = self.bbox
        if not (0.0 <= x0 <= x1 <= 1.0 and 0.0 <= y0 <= y1 <= 1.0):
            raise ValueError(f"invalid normalized bbox: {self.bbox}")
        return self


class EvidenceRecord(StrictRecord):
    """L1 physical provenance record grounded in real MinerU release artifacts."""

    id: str = Field(pattern=r"^ev-[0-9a-f]{16}$")
    schema_version: Literal["2.0"] = "2.0"
    standard_code: str = Field(min_length=1)
    document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    release_version: int = Field(ge=1)
    m7_status: Literal["PASS", "WARNING", "FAILED", "UNCHECKED"]
    parser: Literal["mineru", "docling"]
    unit_id: str = Field(min_length=1)
    unit_kind: Literal[
        "heading", "paragraph", "clause", "term", "table", "list", "caption"
    ]
    section_path: tuple[str, ...] = Field(min_length=1)
    clause_no: str | None = None
    locator: PdfLocator
    source_text: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    span: tuple[int, int]
    fact_status: Literal[
        "normative_source",
        "process_source",
        "case_pending_verification",
        "reference_only",
    ]
    source_grade: Literal["core", "quality_pending", "terms_process_only", "risk_cq_only"]

    @model_validator(mode="after")
    def _check_span(self) -> EvidenceRecord:
        a, b = self.span
        if not (0 <= a < b <= len(self.source_text)):
            raise ValueError(f"invalid span {self.span} for len {len(self.source_text)}")
        if self.source_text[a:b] != self.quote:
            raise ValueError("source_text[span] != quote")
        return self


class ProvenanceRef(StrictRecord):
    """Exact sub-clause citation pointing back to L1 Evidence + character offsets."""

    evidence_id: str = Field(pattern=r"^ev-[0-9a-f]{16}$")
    standard_code: str = Field(min_length=1)
    clause_no: str | None = None
    unit_id: str = Field(min_length=1)
    section_path: tuple[str, ...] = Field(min_length=1)
    physical_page: int = Field(ge=1)
    block_path: str = Field(min_length=1)
    bbox: tuple[float, float, float, float]
    span: tuple[int, int]
    quote_excerpt: str = Field(min_length=1)


class BatchMetadata(StrictRecord):
    release_stage: Literal["experimental"] = RELEASE_STAGE
    batch_tag: Literal["samod_batch1"] = BATCH_TAG
    ontology_version: str = "0.1.0-experimental-samod-batch1"
    project_slug: str = PROJECT_SLUG
    namespace: str = ONT_NAMESPACE
    skeleton_version: str = "v0.8"
    skeleton_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    rules_version: str = "v0.8"
    rules_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    scope_version: str = "v0.8"
    scope_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_round: Literal["o3_trial_v4"] = "o3_trial_v4"
    blind_test_used: Literal[False] = False
    llm_calls_made: Literal[0] = 0
    o2_sync_note: str = (
        "试验版（experimental / samod_batch1）；全部类与骨干关系通过 skeleton_anchor_id "
        "绑定 O2 骨架，若后续 O2 v0.7/v0.8 专家审核修订骨架或规则，可按锚点与确定性 ID 平滑同步。"
    )


class O4QuerySkeletonStep(StrictRecord):
    """Single hop in an O4 query skeleton referencing canonical `elem_id`."""

    step_no: int = Field(ge=1)
    subject_var: str = Field(min_length=2)
    subject_class_elem_id: str = Field(pattern=r"^el-cls-[0-9a-f]{16}$")
    predicate_elem_id: str = Field(pattern=r"^el-(op|dp)-[0-9a-f]{16}$")
    object_var: str = Field(min_length=2)
    object_type_or_datatype: str = Field(min_length=1)
    role_note: str = Field(min_length=1)


class O4QuerySkeleton(StrictRecord):
    """O4 structured query skeleton for one locked CQ, strictly referencing `elem_id`."""

    cq_id: str = Field(pattern=r"^cq-[0-9a-f]{16}$")
    unit_code: str = Field(pattern=r"^A\d{3}$")
    clause_no: str = Field(min_length=1)
    target_category: str = Field(min_length=1)
    coverage_status: str = Field(min_length=1)
    eval_partition: Literal["dev_check"] = "dev_check"
    source_type: Literal["llm_extracted"] = "llm_extracted"
    question: str = Field(min_length=1)
    expected_answer: str = Field(min_length=1)
    anchor: str = Field(min_length=2)
    answer_type: str = Field(min_length=1)
    uses_intermediate_node: bool
    intermediate_node_ids: tuple[str, ...] = ()
    target_elem_ids: tuple[str, ...] = Field(min_length=1)
    skeleton_class_anchors: tuple[str, ...] = Field(min_length=1)
    skeleton_relation_anchors: tuple[str, ...] = ()
    pattern_guards: tuple[str, ...] = Field(min_length=1)
    query_steps: tuple[O4QuerySkeletonStep, ...] = Field(min_length=1)
    sparql_query: str = Field(min_length=1)
    expected_structured_result: dict[str, Any]
    provenance: ProvenanceRef


class LimitSpec(StrictRecord):
    kind: Literal["upper_bound", "range_closed", "lower_bound", "exact"]
    comparator: Literal["<=", "range_closed", ">=", "=="]
    comparator_raw: str = Field(min_length=1)
    numeric_value: float | None = None
    min_value: float | None = None
    max_value: float | None = None
    unit: str = Field(min_length=1)
    raw_text: str = Field(min_length=1)

    @model_validator(mode="after")
    def _check_values(self) -> LimitSpec:
        if self.comparator == "range_closed":
            if self.min_value is None or self.max_value is None:
                raise ValueError("range_closed requires min_value and max_value")
            if self.min_value > self.max_value:
                raise ValueError("min_value must be <= max_value")
        else:
            if self.numeric_value is None:
                raise ValueError(f"{self.comparator} requires numeric_value")
        return self


class ConditionBindingNode(StrictRecord):
    """O4/O7 intermediate node (`cnd-<16hex>`) preventing condition loss & Cartesian products."""

    node_id: str = Field(pattern=r"^cnd-[0-9a-f]{16}$")
    elem_id: str = Field(pattern=r"^el-req-[0-9a-f]{16}$")
    cq_id: str | None = None
    unit_id: str = Field(min_length=1)
    clause_no: str = Field(min_length=1)
    branch: int = Field(ge=1)
    skeleton_class_id: str = Field(pattern=r"^sk-cls-[0-9a-f]{16}$")
    target_subject_elem_id: str = Field(pattern=r"^el-ins-[0-9a-f]{16}$")
    target_parameter_elem_id: str | None = None
    condition_kind: Literal["unconditional", "general", "special_isolated"]
    condition_raw: str
    condition_logic_status: Literal["NONE", "SINGLE", "AMBIGUOUS_PENDING"]
    is_quarantined_exception: bool
    priority_over_node_ids: tuple[str, ...] = ()
    modality_level: Literal["mandatory", "required", "recommended", "prohibited", "unspecified"]
    modality_raw: str | None = None
    polarity: Literal[
        "positive", "preventive_mandatory", "prohibition_isolated_pending"
    ]
    limit_spec: LimitSpec | None = None
    review_flags: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    provenance: ProvenanceRef


class TBoxClassElement(StrictRecord):
    elem_id: str = Field(pattern=r"^el-cls-[0-9a-f]{16}$")
    iri: str = Field(min_length=1)
    type: Literal["class"] = "class"
    label: str = Field(min_length=1)
    english_label: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    aliases: tuple[str, ...] = ()
    skeleton_anchor_id: str = Field(pattern=r"^sk-cls-[0-9a-f]{16}$")
    parent_elem_ids: tuple[str, ...] = ()
    disjoint_elem_ids: tuple[str, ...] = ()
    is_intermediate_node_class: bool = False
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    cq_ids: tuple[str, ...] = ()
    review_status: Literal["experimental_draft"] = "experimental_draft"
    version: str = "0.1.0-experimental-samod-batch1"


class TBoxObjectPropertyElement(StrictRecord):
    elem_id: str = Field(pattern=r"^el-op-[0-9a-f]{16}$")
    iri: str = Field(min_length=1)
    type: Literal["object_property"] = "object_property"
    label: str = Field(min_length=1)
    english_label: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    skeleton_relation_anchor_id: str | None = None
    domain_elem_id: str = Field(pattern=r"^el-cls-[0-9a-f]{16}$")
    range_elem_id: str = Field(pattern=r"^el-cls-[0-9a-f]{16}$")
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    cq_ids: tuple[str, ...] = ()
    review_status: Literal["experimental_draft"] = "experimental_draft"
    version: str = "0.1.0-experimental-samod-batch1"


class TBoxDatatypePropertyElement(StrictRecord):
    elem_id: str = Field(pattern=r"^el-dp-[0-9a-f]{16}$")
    iri: str = Field(min_length=1)
    type: Literal["datatype_property"] = "datatype_property"
    label: str = Field(min_length=1)
    english_label: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    domain_elem_id: str = Field(pattern=r"^el-cls-[0-9a-f]{16}$")
    xsd_datatype: str = Field(min_length=1)
    unit_hint: str | None = None
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    cq_ids: tuple[str, ...] = ()
    review_status: Literal["experimental_draft"] = "experimental_draft"
    version: str = "0.1.0-experimental-samod-batch1"

    @model_validator(mode="after")
    def _check_xsd(self) -> TBoxDatatypePropertyElement:
        if self.xsd_datatype not in ALLOWED_XSD_DATATYPES:
            raise ValueError(f"unsupported xsd_datatype: {self.xsd_datatype}")
        return self


class ABoxInstance(StrictRecord):
    """Real ABox individual (`el-ins-*` or `el-req-*`) with full provenance."""

    elem_id: str = Field(pattern=r"^el-(ins|req)-[0-9a-f]{16}$")
    iri: str = Field(min_length=1)
    class_elem_id: str = Field(pattern=r"^el-cls-[0-9a-f]{16}$")
    label: str = Field(min_length=1)
    aliases: tuple[str, ...] = ()
    instance_role: Literal[
        "clause",
        "process",
        "equipment",
        "capability",
        "material",
        "component",
        "parameter",
        "hazard",
        "requirement_node",
        "condition_node",
        "quantity_limit_node",
    ]
    condition_node_id: str | None = None
    cq_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    provenance: tuple[ProvenanceRef, ...] = Field(min_length=1)


class ABoxAssertion(StrictRecord):
    """Object or datatype assertion on an ABox individual with exact provenance."""

    assertion_id: str = Field(pattern=r"^asrt-[0-9a-f]{16}$")
    subject_elem_id: str = Field(pattern=r"^el-(ins|req)-[0-9a-f]{16}$")
    predicate_elem_id: str = Field(pattern=r"^el-(op|dp)-[0-9a-f]{16}$")
    kind: Literal["object", "datatype"]
    object_elem_id: str | None = None
    literal_value: str | int | float | bool | None = None
    xsd_datatype: str | None = None
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    provenance: ProvenanceRef

    @model_validator(mode="after")
    def _check_kind(self) -> ABoxAssertion:
        if self.kind == "object":
            if not self.object_elem_id or self.literal_value is not None:
                raise ValueError("object assertion requires object_elem_id only")
        else:
            if self.literal_value is None or not self.xsd_datatype:
                raise ValueError("datatype assertion requires literal_value and xsd_datatype")
            if self.xsd_datatype not in ALLOWED_XSD_DATATYPES:
                raise ValueError(f"unsupported xsd_datatype: {self.xsd_datatype}")
        return self


class SamodCheckResult(StrictRecord):
    check_id: str = Field(min_length=1)
    suite: Literal["model", "data", "query"]
    passed: bool
    detail: str = Field(min_length=1)
    metrics: dict[str, Any] = Field(default_factory=dict)


class SamodSuiteSummary(StrictRecord):
    suite: Literal["model", "data", "query"]
    passed: bool
    total_checks: int = Field(ge=1)
    passed_checks: int = Field(ge=0)
    failed_checks: int = Field(ge=0)
    checks: tuple[SamodCheckResult, ...] = Field(min_length=1)
