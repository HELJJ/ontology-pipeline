"""Offline RAG handoff. Only the pass path can produce indexable chunks."""

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Protocol

from pydantic import ConfigDict, Field, NonNegativeInt, PositiveInt, model_validator

from src.common.schemas import Digest, Document, Evidence, Formula, Model

from ..processing.quality_gate import _verified_snapshot, fingerprint
from .context import EMBED_VERSION, UnitContext, contexts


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


TRIAL_POLICY_HINTS = frozenset({"missing_section_parent"})


class TrialUnit(Unit):
    """Unit admitted into offline trial chunks; allows only digested policy hints."""

    @model_validator(mode="after")
    def trial_ready(self):
        if self.status == "ready" and not self.review_reasons:
            return self
        if (
            self.status == "review"
            and self.review_reasons
            and set(self.review_reasons) <= TRIAL_POLICY_HINTS
            and self.section_path
        ):
            return self
        raise ValueError("Unit carries undigested review reasons")


class Provenance(Record):
    version: Literal["1.0"]
    document_sha256: Digest
    result_sha256: Digest
    cleaner_mode: Literal["legacy", "v2"]
    semantic_digest: Digest
    report_digest: Digest


def intro(unit: ReleasedUnit) -> bool:
    return (
        unit.role == "body"
        and len(unit.text) < 25
        and bool(
            re.fullmatch(
                r"(?:下列|以下).*(?:适用于本(?:标准|文件)|如下|要求)[:：。]?",
                unit.text.strip(),
            )
        )
    )


def _short(unit: ReleasedUnit) -> bool:
    return (
        unit.role in {"term", "clause"}
        and len(unit.text) < 150
        and len(unit.section_path) >= 2
        and unit.section == unit.sources[0].block
        and bool(re.fullmatch(r"\d+(?:\.\d+)+", unit.number))
    )


def adjacent(
    left: ReleasedUnit, right: ReleasedUnit, context: UnitContext | None
) -> bool:
    if right.order != left.order + 1 and not (
        right.order > left.order + 1 and context and context.layout_after == left.id
    ):
        return False
    if not left.section_path or not right.section_path:
        return False
    if intro(right):
        return False
    if left.section_path == right.section_path and left.section == right.section:
        return True
    if not _short(right):
        return False
    parent, _, index = right.number.rpartition(".")
    if intro(left):
        return (
            left.section_path == right.section_path[:-1]
            and left.number == parent
            and index == "1"
        )
    if (
        not _short(left)
        or left.section_path[:-1] != right.section_path[:-1]
        or left.role != right.role
    ):
        return False
    prefix, _, previous = left.number.rpartition(".")
    return parent == prefix and int(previous) + 1 == int(index)


class _Chunk(Provenance):
    contexts: tuple[UnitContext, ...] = ()
    embed_version: Literal["titles-v1"] = EMBED_VERSION
    units: tuple[ReleasedUnit, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def aligned(self):
        if self.contexts and len(self.units) != len(self.contexts):
            raise ValueError("Missing unit context")
        previous = -1
        for i, unit in enumerate(self.units):
            context = self.contexts[i] if self.contexts else None
            if context and (
                context.unit_id != unit.id
                or len(context.section_titles) != len(unit.section_path)
                or context.document_blocks != self.contexts[0].document_blocks
                or context.document_title != self.contexts[0].document_title
            ):
                raise ValueError("Misaligned title context")
            if (
                unit.order <= previous
                or (
                    unit.review_reasons
                    and not (
                        isinstance(self, TrialChunk)
                        and set(unit.review_reasons) <= TRIAL_POLICY_HINTS
                    )
                )
                or not unit.text.strip()
                or (unit.section_path and unit.section != unit.section_path[-1])
                or (i and not adjacent(self.units[i - 1], unit, context))
            ):
                raise ValueError(
                    "Expected ordered released units with verified boundaries"
                )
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
    def document_title(self) -> str:
        return self.contexts[0].document_title if self.contexts else ""

    @property
    def section_titles(self) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(t for ctx in self.contexts for t in ctx.section_titles if t)
        )

    @property
    def embed_text(self) -> str:
        body = self.text
        headings = (
            [self.document_title]
            if self.document_title and self.document_title not in body
            else []
        )
        headings.extend(
            title
            for title in self.section_titles
            if title not in self.document_title and title not in body
        )
        return "\n".join([*headings, body])

    @property
    def low_weight(self) -> bool:
        return len(self.units) == 1 and intro(self.units[0])

    def export(self) -> dict:
        return dict(
            self.model_dump(mode="json"),
            chunk_id=self.chunk_id,
            text=self.text,
            embed_text=self.embed_text,
            document_title=self.document_title,
            section_titles=list(self.section_titles),
            low_weight=self.low_weight,
        )

    @property
    def chunk_id(self) -> str:
        return fingerprint(self.model_dump(mode="json"))


class RagChunk(_Chunk):
    decision: Literal["pass"]


class TrialChunk(_Chunk):
    """Isolated R2 only. Cannot validate as a pass or carry context."""

    decision: Literal["trial"]
    incomplete: Literal[True]
    contexts: tuple[()] = ()
    units: tuple[TrialUnit, ...] = Field(min_length=1)
    policy_digest: Digest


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
    info = {}
    if required == "pass":
        structured = Document.model_validate_json(
            (directory / "structured.json").read_bytes()
        ).model_dump(mode="json")
        if fingerprint(structured) != gate["document_digest"]:
            raise ValueError("Structured document changed")
        info = contexts(artifact, structured, gate)
    return meta, rag, {u["id"]: u for u in artifact["units"]}, info


def load_chunks(
    directory: Path, report: Path, *, doc_dir: Path | None = None
) -> tuple[RagChunk, ...]:
    """One whole M6 unit per baseline chunk. Fail closed before returning anything."""
    meta, rag, units, info = _load(directory, report, doc_dir, "pass")
    return tuple(
        RagChunk(**meta, units=(units[key],), contexts=(info[key],))
        for key in rag["released"]
    )


def load_review(
    directory: Path, report: Path, *, doc_dir: Path | None = None
) -> ReviewPacket:
    meta, rag, units, _ = _load(directory, report, doc_dir, "review")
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
