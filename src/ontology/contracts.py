"""O1 v1. Wire format is UTF-8 JSON, including nested M6 evidence."""

import json
from collections.abc import Callable
from typing import Annotated, Literal, Protocol

from pydantic import (
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    StringConstraints,
    model_validator,
)

from src.common.schemas import Digest, Evidence, Formula, Model
from src.step1_ingest.path_b_rag.context import UnitContext
from src.step1_ingest.processing.quality_gate import fingerprint

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Purpose = Literal["terms", "cq", "rag"]
Stage = Literal["terms", "cq", "tbox", "abox", "validation", "export"]
STAGES: tuple[Stage, ...] = ("terms", "cq", "tbox", "abox", "validation", "export")


class Record(Model):
    model_config = ConfigDict(frozen=True, strict=True)


class Revision(Record):
    document_sha256: Digest
    result_sha256: Digest
    version: NonNegativeInt


class Release(Revision):
    semantic_digest: Digest
    report_digest: Digest
    cleaner_mode: Literal["v2", "legacy"]


class Source(Record):
    block: str
    physical_page: PositiveInt
    printed: str | None
    type: str
    evidence: Evidence
    span: tuple[NonNegativeInt, NonNegativeInt]
    formulas: tuple[Formula, ...]
    image_source: str | None


class Definition(Record):
    names: tuple[str, ...]
    definition: str


class Unit(Record):
    id: Digest
    order: NonNegativeInt
    role: str
    section: str
    section_path: tuple[str, ...]
    number: str
    text: Text
    source_text: str
    sources: tuple[Source, ...] = Field(min_length=1)
    term: Definition | None
    review_reasons: tuple[str, ...] = Field(max_length=0)
    status: Literal["ready"]

    @model_validator(mode="after")
    def locations(self):
        for s in self.sources:
            e = s.evidence
            if (
                not e.bbox
                or s.physical_page != e.page_idx + 1
                or s.block != f"/pages/{e.page_idx}/blocks/{e.block_idx}"
                or not s.span[0] <= s.span[1] <= len(self.source_text)
            ):
                raise ValueError("invalid source location")
        return self


class Citation(Record):
    release: Release
    unit_id: Digest


class Material(Citation):
    rag_context: UnitContext | None = None
    unit: Unit
    purposes: tuple[Purpose, ...] = Field(min_length=1)

    @property
    def citation(self):
        return Citation(release=self.release, unit_id=self.unit_id)


class Cited(Record):
    id: Text
    evidence: tuple[Citation, ...] = Field(min_length=1)


class Term(Cited):
    label: Text
    aliases: tuple[Text, ...] = ()
    definition: Text


class CQ(Cited):
    question: Text
    term_ids: tuple[Text, ...] = ()


class Axiom(Cited):
    subject: Text
    predicate: Text
    object: Text


class Finding(Cited):
    severity: Literal["error", "warning", "info"]
    message: Text
    target: Text


class ExportFile(Cited):
    media_type: Text
    uri: Text
    sha256: Digest
    size: PositiveInt


class Artifact(Record):
    schema_version: Literal["1.0"]


class Terms(Artifact):
    stage: Literal["terms"]
    items: tuple[Term, ...] = Field(min_length=1)


class Questions(Artifact):
    stage: Literal["cq"]
    items: tuple[CQ, ...] = Field(min_length=1)


class TBox(Artifact):
    stage: Literal["tbox"]
    items: tuple[Axiom, ...] = Field(min_length=1)


class ABox(Artifact):
    stage: Literal["abox"]
    items: tuple[Axiom, ...] = Field(min_length=1)


class Validation(Artifact):
    stage: Literal["validation"]
    checks: tuple[Text, ...] = Field(min_length=1)
    evidence: tuple[Citation, ...] = Field(min_length=1)
    items: tuple[Finding, ...]

    @property
    def executed(self) -> frozenset[str]:
        """Count only O6 findings produced after matching a confirmed pattern."""
        targets = set()
        for item in self.items:
            try:
                data = json.loads(item.message)
            except ValueError:
                continue
            if not isinstance(data, dict) or data.get("code") != "cq":
                continue
            query = data.get("query")
            if (
                isinstance(query, dict)
                and query.get("cq_id") == item.target
                and (data.get("status"), data.get("reason"))
                in (
                    ("answered", "explicit_match"),
                    ("missing_evidence", "no_explicit_match"),
                )
            ):
                targets.add(item.target)
        return frozenset(targets)

    @property
    def passed(self):
        count = len(self.executed)
        return (
            count > 0
            and f"cq={count}" in self.checks
            and "cq.unverified=0" in self.checks
            and all(i.severity != "error" for i in self.items)
        )


class Export(Artifact):
    stage: Literal["export"]
    items: tuple[ExportFile, ...] = Field(min_length=1)


Output = Annotated[
    Terms | Questions | TBox | ABox | Validation | Export,
    Field(discriminator="stage"),
]


def validation_status(outputs: tuple[Output, ...]):
    """Use the same committed stage prefix for the runner, UI and publication."""
    if tuple(o.stage for o in outputs[:5]) != STAGES[:5]:
        return "unverified"
    report = outputs[4]
    if any(i.severity == "error" for i in report.items):
        return "failed"
    if not report.passed or report.executed != {q.id for q in outputs[1].items}:
        return "unverified"
    return "passed"


class Request(Record):
    schema_version: Literal["1.0"]
    documents: tuple[Revision, ...] = Field(min_length=1)
    config_digest: Digest
    target: Stage = "export"

    @model_validator(mode="after")
    def unique(self):
        if len({d.document_sha256 for d in self.documents}) != len(self.documents):
            raise ValueError("one revision per document")
        return self

    @property
    def stages(self):
        if self.target == "cq":
            return ("cq",)
        return STAGES[: STAGES.index(self.target) + 1]


class Context(Record):
    schema_version: Literal["1.0"]
    build_id: Digest
    stage: Stage
    request: Request
    materials: tuple[Material, ...]
    previous: tuple[Output, ...]

    def rag_chunks(self, document_sha256: Digest, chunk_type):
        """Pass R1 RagChunk as chunk_type. Keep R2 input scoped to one document."""
        return tuple(
            chunk_type(
                version="1.0",
                decision="pass",
                **m.release.model_dump(exclude={"version"}),
                units=(m.unit.model_dump(mode="json"),),
                contexts=(m.rag_context,) if m.rag_context else (),
            )
            for m in self.materials
            if m.release.document_sha256 == document_sha256
            and "rag" in m.purposes
            and "cq" in m.purposes
        )

    def check_hit(self, chunk) -> tuple[Citation, ...]:
        """Validate a whole R1/R2 RagChunk (including R5 hit.chunk) for CQ."""
        allowed = {
            (m.release.document_sha256, m.unit_id): m
            for m in self.materials
            if "rag" in m.purposes and "cq" in m.purposes
        }
        refs = []
        for i, unit in enumerate(chunk.units):
            m = allowed.get((chunk.document_sha256, unit.id))
            if (
                not m
                or (chunk.contexts[i] if chunk.contexts else None) != m.rag_context
                or chunk.version != "1.0"
                or chunk.decision != "pass"
                or any(
                    getattr(chunk, k) != getattr(m.release, k)
                    for k in (
                        "result_sha256",
                        "semantic_digest",
                        "report_digest",
                        "cleaner_mode",
                    )
                )
                or fingerprint(unit.model_dump(mode="json"))
                != fingerprint(m.unit.model_dump(mode="json"))
            ):
                raise PermissionError("unreleased RAG/CQ evidence")
            refs.append(m.citation)
        if not refs:
            raise ValueError("empty chunk")
        return tuple(refs)


class Handler(Protocol):
    def __call__(self, context: Context, progress: Callable[[int], None]) -> Output: ...
