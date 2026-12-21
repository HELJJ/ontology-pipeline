"""Offline RAG handoff. Only the pass path can produce indexable chunks."""

from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Protocol

from pydantic import ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

from src.common.schemas import Digest, Evidence, Formula, Model

from ..processing.quality_gate import _verified_snapshot, fingerprint


class Record(Model):
    model_config = ConfigDict(frozen=True)


class Source(Record):
    block: str
    physical_page: PositiveInt
    printed: str | None
    type: str
    evidence: Evidence
    span: tuple[NonNegativeInt, NonNegativeInt]
    formulas: tuple[Formula, ...]
    image_source: str | None


class Term(Record):
    names: tuple[str, ...]
    definition: str


class Unit(Record):
    id: Digest
    order: NonNegativeInt
    role: str
    section: str
    section_path: tuple[str, ...]
    number: str
    text: str
    source_text: str
    sources: tuple[Source, ...] = Field(min_length=1)
    term: Term | None
    review_reasons: tuple[str, ...]
    status: Literal["ready", "review"]


class ReleasedUnit(Unit):
    status: Literal["ready"]


class Provenance(Record):
    version: Literal["1.0"]
    document_sha256: Digest
    result_sha256: Digest
    cleaner_mode: Literal["legacy", "v2"]
    semantic_digest: Digest
    report_digest: Digest


class RagChunk(Provenance):
    decision: Literal["pass"]
    units: tuple[ReleasedUnit, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def aligned(self):
        previous = -1
        for unit in self.units:
            if (
                unit.order <= previous
                or unit.review_reasons
                or not unit.text.strip()
                or unit.section_path != self.units[0].section_path
            ):
                raise ValueError("Expected ordered released units within one section")
            previous = unit.order
            for source in unit.sources:
                e = source.evidence
                start, end = source.span
                if (
                    e.document_sha256 != self.document_sha256
                    or e.result_sha256 != self.result_sha256
                    or source.physical_page != e.page_idx + 1
                    or source.block != f"/pages/{e.page_idx}/blocks/{e.block_idx}"
                    or not start <= end <= len(unit.source_text)
                ):
                    raise ValueError("M6 source mismatch")
        return self

    @property
    def text(self) -> str:
        return "\n".join(u.text for u in self.units)

    @property
    def chunk_id(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class ReviewPacket(Provenance):
    """For human inspection only. Scope is not a release."""

    decision: Literal["review"]
    reasons: tuple[str, ...]
    groups: tuple[int, ...]
    scope: tuple[Unit, ...]


def _load(directory: Path, report: Path, doc_dir: Path | None, required: str):
    artifact, saved, gate = _verified_snapshot(directory, report, doc_dir)
    if "gate" not in saved or gate["version"] != "1.0" or artifact["version"] != "1.0":
        raise ValueError("Explicit M6 and M7 v1 records required")
    rag = gate["purposes"]["rag"]
    if rag["decision"] != required:
        raise PermissionError(f"M7 rag={rag['decision']}, expected {required}")
    meta = {
        "version": "1.0",
        "document_sha256": artifact["document_sha256"],
        "result_sha256": artifact["result_sha256"],
        "cleaner_mode": gate["cleaner_mode"],
        "semantic_digest": gate["semantic_digest"],
        "report_digest": fingerprint(saved),
        "decision": required,
    }
    return meta, rag, {u["id"]: u for u in artifact["units"]}


def load_chunks(
    directory: Path, report: Path, *, doc_dir: Path | None = None
) -> tuple[RagChunk, ...]:
    """One whole M6 unit per baseline chunk. Fail closed before returning anything."""
    meta, rag, units = _load(directory, report, doc_dir, "pass")
    return tuple(RagChunk(**meta, units=(units[key],)) for key in rag["released"])


def load_review(
    directory: Path, report: Path, *, doc_dir: Path | None = None
) -> ReviewPacket:
    meta, rag, units = _load(directory, report, doc_dir, "review")
    return ReviewPacket(
        **meta,
        reasons=rag["reasons"],
        groups=rag["groups"],
        scope=[units[key] for key in rag["scope"]],
    )


class Chunker(Protocol):
    def chunk(self, released: Sequence[RagChunk]) -> Sequence[RagChunk]: ...


class Embedder(Protocol):
    model: str
    dimension: int

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...


class Hit(Record):
    chunk: RagChunk
    score: float


class HybridIndex(Protocol):
    def upsert(
        self, chunks: Sequence[RagChunk], vectors: Sequence[Sequence[float]]
    ) -> None: ...
    def search(
        self, query: str, vector: Sequence[float], *, limit: int
    ) -> Sequence[Hit]: ...


class Retriever(Protocol):
    def retrieve(self, query: str, *, limit: int = 10) -> Sequence[Hit]: ...
