from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt, PositiveInt, computed_field, model_validator

from src.common.schemas import BBox, Digest
from src.ontology.validation.graph import DATATYPES

from .base import Identified, IRRecord, Refs, Status, Text, identifier, norm


class PdfLocator(IRRecord):
    physical_page: PositiveInt
    page_idx: NonNegativeInt
    block_idx: NonNegativeInt
    block_path: Text
    bbox: BBox
    subpath: str | None = None
    printed: str | None = None

    @model_validator(mode="after")
    def check(self):
        if (
            self.physical_page != self.page_idx + 1
            or self.block_path != f"/pages/{self.page_idx}/blocks/{self.block_idx}"
            or self.bbox[0] > self.bbox[2]
            or self.bbox[1] > self.bbox[3]
        ):
            raise ValueError("invalid PDF locator")
        return self


class DoclingLocator(IRRecord):
    self_ref: Text
    prov: tuple[dict, ...]


class TableContext(IRRecord):
    headers: Refs
    caption: str | None = None
    notes: tuple[Text, ...] = ()
    is_continued: bool = False
    no_th_only_td: bool = False


class Evidence(Identified):
    schema_version: Literal["2.0"] = "2.0"
    document_sha256: Digest
    result_sha256: Digest
    release_version: int | None = None
    m7_status: Literal["PASS", "WARNING", "FAILED", "UNCHECKED"]
    waiver_ref: Text | None = None
    parser: Literal["mineru", "docling"]
    unit_id: Text
    unit_kind: Literal[
        "heading", "paragraph", "clause", "term", "table", "list", "caption"
    ]
    section_path: tuple[Text, ...]
    clause_no: Text | None = None
    locator: PdfLocator | DoclingLocator
    source_text: Text
    quote: Text
    span: tuple[int, int]
    table_context: TableContext | None = None
    fact_status: Literal[
        "normative_source",
        "process_source",
        "case_pending_verification",
        "reference_only",
    ]

    def identity(self):
        a, b = self.span
        if (
            not 0 <= a < b <= len(self.source_text)
            or self.source_text[a:b] != self.quote
        ):
            raise ValueError("quote/span mismatch")
        if (self.parser == "mineru") != isinstance(self.locator, PdfLocator):
            raise ValueError("parser/locator mismatch")
        if self.m7_status == "FAILED" and not self.waiver_ref:
            raise ValueError("missing waiver_ref")
        if (
            self.parser == "mineru"
            and self.m7_status in ("PASS", "WARNING")
            and self.release_version is None
        ):
            raise ValueError("missing release_version")
        return identifier(
            "ev",
            self.document_sha256,
            self.result_sha256,
            self.parser,
            self.locator.model_dump(mode="json"),
            a,
            b,
            sha256(self.quote.encode()).hexdigest(),
        )


class Derivation(IRRecord):
    module: Text
    skeleton_version: Text | None = None
    rules_version: Text | None = None
    source_concept_ids: tuple[Text, ...] = ()
    source_statement_ids: tuple[Text, ...] = ()
    model: Text | None = None
    prompt_version: Text | None = None


class Extracted(Identified):
    evidence_ids: Refs
    derivation: Derivation
    rule_id: Text
    subject: Text
    extraction_status: Literal["verified", "needs_review"] = "verified"
    review_reasons: tuple[Text, ...] = ()


class GeneralStatement(Extracted):
    statement_type: Literal["general"] = "general"
    kind: Literal[
        "definition",
        "taxonomy",
        "part_whole",
        "relation",
        "attribute",
        "process",
        "open_statement",
    ]
    predicate: Text
    object: Text
    aliases: tuple[Text, ...] = ()
    qualifiers: dict[str, str] = Field(default_factory=dict)

    def identity(self):
        return identifier(
            "stmt",
            self.kind,
            norm(self.subject),
            norm(self.predicate),
            norm(self.object),
            sorted(self.evidence_ids),
        )


class ConditionClause(IRRecord):
    condition_type: Text
    expression: Text
    raw_text: Text


class ExceptionClause(IRRecord):
    expression: Text
    raw_text: Text
    ref_clause: Text | None = None


class RequirementValue(IRRecord):
    scalar: int | float | bool | Text | None = None
    min_value: float | None = None
    max_value: float | None = None
    nominal: float | None = None
    plus_tol: float | None = None
    minus_tol: float | None = None
    enum_values: tuple[Text, ...] = ()
    raw_text: Text


class RequirementStatement(Extracted):
    statement_type: Literal["requirement"] = "requirement"
    parameter: Text | None = None
    action_requirement: Text | None = None
    comparator: Literal[
        "==",
        "!=",
        ">",
        ">=",
        "<",
        "<=",
        "range_closed",
        "range_open",
        "tolerance",
        "enum_in",
        "boolean",
        "none",
    ]
    value: RequirementValue | None = None
    unit: Text | None = None
    unit_raw: Text | None = None
    conditions: tuple[ConditionClause, ...] = ()
    modality: Literal[
        "mandatory",
        "prohibited",
        "required",
        "forbidden",
        "recommended",
        "discouraged",
        "optional",
        "unspecified",
    ]
    modality_raw: Text | None = None
    exceptions: tuple[ExceptionClause, ...] = ()
    inspection_method: Text | None = None
    inspection_frequency: Text | None = None

    def identity(self):
        if not (self.parameter or self.action_requirement):
            raise ValueError("parameter or action required")
        v = self.value
        c = self.comparator
        if c != "none" and not v:
            raise ValueError("missing value")
        if v:
            keys = set(v.model_dump(exclude_none=True)) - {"raw_text", "enum_values"}
            if v.enum_values:
                keys.add("enum_values")
            expected = {"scalar"}
            if c.startswith("range_"):
                expected = {"min_value", "max_value"}
                if keys == expected and v.min_value > v.max_value:
                    raise ValueError("reversed interval")
            elif c == "tolerance":
                expected = {"nominal", "plus_tol", "minus_tol"}
            elif c == "enum_in":
                expected = {"enum_values"}
            if keys != expected or (c == "boolean" and not isinstance(v.scalar, bool)):
                raise ValueError("non-atomic or incompatible value")
        data = self.model_dump(mode="json")
        return identifier(
            "req",
            *(
                norm(data[k])
                for k in (
                    "subject",
                    "parameter",
                    "action_requirement",
                    "comparator",
                    "value",
                    "unit",
                    "modality",
                    "conditions",
                    "exceptions",
                    "inspection_method",
                    "inspection_frequency",
                )
            ),
            sorted(self.evidence_ids),
        )


Statement = Annotated[
    GeneralStatement | RequirementStatement, Field(discriminator="statement_type")
]


class MergeTrace(IRRecord):
    candidate_id: Text
    strategy: Text
    basis: Text


Kind = Literal[
    "class_candidate", "object_property_candidate", "datatype_property_candidate"
]


class Concept(Identified):
    concept_kind: Kind
    canonical_label: Text
    aliases: tuple[Text, ...] = ()
    definition: str = ""
    skeleton_anchor_id: Text
    mount_confidence: Annotated[float, Field(ge=0, le=1)]
    statement_ids: Refs
    evidence_ids: Refs
    merge_history: tuple[MergeTrace, ...] = ()
    derivation: Derivation

    def identity(self):
        return identifier(
            "con",
            self.concept_kind,
            norm(self.canonical_label),
            self.skeleton_anchor_id,
        )


class UnclassifiedItem(Identified):
    candidate_kind: Kind
    surface_label: Text
    context_summary: Text
    statement_ids: Refs
    evidence_ids: Refs
    unclassified_reason: Literal[
        "no_matching_top_class",
        "ambiguous_multi_class",
        "missing_backbone_relation",
        "low_confidence",
    ]
    frequency: PositiveInt
    source_doc_count: PositiveInt
    proposed_skeleton_change: Text | None = None

    def identity(self):
        return identifier(
            "unc",
            self.candidate_kind,
            norm(self.surface_label),
            sorted(self.statement_ids),
        )


class ClassPayload(IRRecord):
    skeleton_class_id: Text
    parent_ids: tuple[Text, ...] = ()
    disjoint_with: tuple[Text, ...] = ()


class ObjectPropertyPayload(IRRecord):
    domain_ids: Refs
    range_ids: Refs
    inverse_of: Text | None = None
    characteristics: tuple[Literal["symmetric", "transitive", "functional"], ...] = ()


class DatatypePropertyPayload(IRRecord):
    domain_ids: Refs
    xsd_datatype: Text
    unit_hint: Text | None = None

    @model_validator(mode="after")
    def check(self):
        if self.xsd_datatype not in DATATYPES:
            raise ValueError("unsupported XSD")
        return self


class AxiomPayload(IRRecord):
    axiom_kind: Literal["subclass_restriction", "disjoint", "equivalent"]
    subject_id: Text
    object_id: Text | None = None
    on_property_id: Text | None = None
    min_cardinality: NonNegativeInt | None = None
    max_cardinality: NonNegativeInt | None = None

    @model_validator(mode="after")
    def check(self):
        lo, hi = self.min_cardinality, self.max_cardinality
        if self.axiom_kind == "subclass_restriction":
            if (
                not self.on_property_id
                or self.object_id
                or (lo is None and hi is None)
                or (lo is not None and hi is not None and lo > hi)
            ):
                raise ValueError("invalid restriction")
        elif (
            not self.object_id
            or self.on_property_id
            or lo is not None
            or hi is not None
        ):
            raise ValueError("invalid class axiom")
        return self


class Element(Identified):
    @computed_field
    @property
    def content_digest(self) -> Digest:
        return super().content_digest

    digest_input: Digest | None = Field(
        default=None, validation_alias="content_digest", exclude=True
    )

    @model_validator(mode="after")
    def verify_digest(self):
        if self.digest_input is not None and self.digest_input != self.content_digest:
            raise ValueError("corrupt element digest")
        object.__setattr__(self, "digest_input", None)
        return self

    canonical_key: Text
    label: Text
    definition: Text
    aliases: tuple[Text, ...] = ()
    evidence_ids: Refs
    cq_ids: tuple[Text, ...] = ()
    derivation: Derivation
    review_status: Status = "pending_review"
    version: Text

    def identity(self):
        if not self.derivation.skeleton_version:
            raise ValueError("missing skeleton version")
        prefix = {
            "class": "cls",
            "object_property": "op",
            "datatype_property": "dp",
            "axiom": "ax",
        }[self.type]
        return identifier(
            "el-" + prefix,
            self.type,
            self.canonical_key,
            self.derivation.skeleton_version,
        )


class ClassElement(Element):
    type: Literal["class"] = "class"
    payload: ClassPayload


class ObjectPropertyElement(Element):
    type: Literal["object_property"] = "object_property"
    payload: ObjectPropertyPayload


class DatatypePropertyElement(Element):
    type: Literal["datatype_property"] = "datatype_property"
    payload: DatatypePropertyPayload


class AxiomElement(Element):
    type: Literal["axiom"] = "axiom"
    payload: AxiomPayload


OntologyElement = Annotated[
    ClassElement | ObjectPropertyElement | DatatypePropertyElement | AxiomElement,
    Field(discriminator="type"),
]
