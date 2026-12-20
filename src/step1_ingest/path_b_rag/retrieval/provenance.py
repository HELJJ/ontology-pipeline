"""R5.3 Provenance & Citation Assembler.

Expands matched RagChunks down to M6 ReleasedUnits and M4/M3 Sources, assembling
immutable structured Citations anchored to middle_json.json block pointers and PDF
bounding boxes, with optional fail-closed verification against on-disk M3 archives.
"""

import hashlib
import json
import math
from pathlib import Path
from typing import Literal

from pydantic import Field, NonNegativeInt, PositiveInt, model_validator

from src.common.schemas import BBox, Digest, Evidence, Formula

from ..contracts import RagChunk, Record, ReleasedUnit, Source, Term

_BBOX_TOL = 1e-6


class SourceCitation(Record):
    """Block- and coordinate-level citation anchored to middle_json.json."""

    block: str
    page_idx: NonNegativeInt
    block_idx: NonNegativeInt
    physical_page: PositiveInt
    printed: str | None
    block_type: str
    evidence: Evidence
    bbox: BBox
    span: tuple[NonNegativeInt, NonNegativeInt]
    formulas: tuple[Formula, ...] = ()
    image_source: str | None = None

    @model_validator(mode="after")
    def verify_source_geometry(self):
        expected_block = f"/pages/{self.page_idx}/blocks/{self.block_idx}"
        if self.block != expected_block:
            raise ValueError(
                f"Block pointer mismatch: {self.block!r} != {expected_block!r}"
            )
        if self.physical_page != self.page_idx + 1:
            raise ValueError(
                f"Physical page mismatch: {self.physical_page} != {self.page_idx + 1}"
            )
        if (
            self.evidence.page_idx != self.page_idx
            or self.evidence.block_idx != self.block_idx
        ):
            raise ValueError("Evidence page/block index mismatch")
        if self.evidence.bbox is None or self.evidence.bbox != self.bbox:
            raise ValueError(
                "Source citation requires non-null evidence.bbox matching bbox"
            )
        if self.span[0] > self.span[1]:
            raise ValueError("Invalid character span: start > end")
        for formula in self.formulas:
            fe = formula.evidence
            if (
                fe.document_sha256 != self.evidence.document_sha256
                or fe.result_sha256 != self.evidence.result_sha256
                or fe.page_idx != self.page_idx
                or fe.block_idx != self.block_idx
            ):
                raise ValueError(
                    "Formula evidence mismatch against parent source block"
                )
        return self

    @property
    def latex_formulas(self) -> tuple[str, ...]:
        """Return the ordered LaTeX content tuple for formulas in this source block."""
        return tuple(formula.content for formula in self.formulas)


class UnitCitation(Record):
    """M6 ReleasedUnit-level provenance entry."""

    unit_id: Digest
    order: NonNegativeInt
    role: str
    section: str
    section_path: tuple[str, ...] = Field(min_length=1)
    number: str
    text: str
    source_text: str
    span: tuple[NonNegativeInt, NonNegativeInt]
    sources: tuple[SourceCitation, ...] = Field(min_length=1)
    physical_pages: tuple[PositiveInt, ...] = Field(min_length=1)
    printed_pages: tuple[str, ...] = ()
    term: Term | None = None

    @model_validator(mode="after")
    def verify_unit_spans(self):
        if not self.text.strip():
            raise ValueError("Unit citation text must be non-blank")
        text_len = len(self.source_text)
        if not 0 <= self.span[0] <= self.span[1] <= text_len:
            raise ValueError("Unit span exceeds source_text bounds")
        for source in self.sources:
            if not 0 <= source.span[0] <= source.span[1] <= text_len:
                raise ValueError("Source span exceeds unit source_text bounds")
        return self

    @property
    def all_formulas(self) -> tuple[Formula, ...]:
        return tuple(f for src in self.sources for f in src.formulas)


class Citation(Record):
    """Immutable document-, unit-, and bbox-level provenance bundle for a RagChunk."""

    chunk_id: Digest
    version: Literal["1.0"]
    document_sha256: Digest
    result_sha256: Digest
    cleaner_mode: Literal["v2"]
    semantic_digest: Digest
    report_digest: Digest
    decision: Literal["pass"]
    units: tuple[UnitCitation, ...] = Field(min_length=1)
    physical_pages: tuple[PositiveInt, ...] = Field(min_length=1)
    printed_pages: tuple[str, ...] = ()
    middle_json_verified: bool = False

    @property
    def all_sources(self) -> tuple[SourceCitation, ...]:
        return tuple(src for unit in self.units for src in unit.sources)

    @property
    def all_formulas(self) -> tuple[Formula, ...]:
        return tuple(f for unit in self.units for f in unit.all_formulas)


class MiddleJsonArchiveCache:
    """Read-only cache of M3 raw/middle_json.json payloads and result.zip digests."""

    def __init__(self, m3_root: Path):
        self.m3_root = Path(m3_root)
        self._pages: dict[str, list[dict]] = {}
        self._result_digests: dict[str, str | None] = {}

    def _doc_dir(self, document_sha256: str) -> Path:
        return self.m3_root / document_sha256

    def load_pages(self, document_sha256: str, result_sha256: str) -> list[dict]:
        doc_dir = self._doc_dir(document_sha256)
        if document_sha256 not in self._result_digests:
            result_zip = doc_dir / "result.zip"
            if result_zip.is_file():
                self._result_digests[document_sha256] = hashlib.sha256(
                    result_zip.read_bytes()
                ).hexdigest()
            else:
                self._result_digests[document_sha256] = None

        archived_digest = self._result_digests[document_sha256]
        if archived_digest is not None and archived_digest != result_sha256:
            raise ValueError(
                f"M3 result.zip digest mismatch for {document_sha256}: "
                f"{archived_digest} != {result_sha256}"
            )

        if document_sha256 not in self._pages:
            middle_path = doc_dir / "raw" / "middle_json.json"
            if not middle_path.is_file():
                raise ValueError(f"Missing M3 middle_json.json at {middle_path}")
            payload = json.loads(middle_path.read_bytes())
            pages = payload.get("pages")
            if not isinstance(pages, list) or not pages:
                raise ValueError(f"Invalid middle_json.json pages in {middle_path}")
            self._pages[document_sha256] = pages
        return self._pages[document_sha256]

    def verify_citation(self, citation: Citation) -> None:
        """Fail closed if any block pointer, bbox, or image resource diverges from M3."""
        pages = self.load_pages(citation.document_sha256, citation.result_sha256)
        raw_dir = self._doc_dir(citation.document_sha256) / "raw"

        for unit in citation.units:
            for src in unit.sources:
                if src.page_idx >= len(pages):
                    raise ValueError(
                        f"Page index out of range in middle_json.json: {src.block}"
                    )
                blocks = pages[src.page_idx].get("blocks")
                if not isinstance(blocks, list) or src.block_idx >= len(blocks):
                    raise ValueError(
                        f"Block index out of range in middle_json.json: {src.block}"
                    )
                raw_block = blocks[src.block_idx]
                raw_bbox = raw_block.get("bbox")
                if (
                    not isinstance(raw_bbox, list)
                    or len(raw_bbox) != 4
                    or any(
                        not math.isclose(float(a), float(b), abs_tol=_BBOX_TOL)
                        for a, b in zip(raw_bbox, src.bbox, strict=True)
                    )
                ):
                    raise ValueError(
                        f"middle_json.json bbox mismatch at {src.block}: "
                        f"{raw_bbox!r} != {list(src.bbox)!r}"
                    )
                if src.image_source is not None:
                    image_path = raw_dir / src.image_source
                    if not image_path.is_file():
                        raise ValueError(
                            f"Missing image_source {src.image_source!r} at {image_path}"
                        )


def _assemble_source(
    source: Source, *, document_sha256: str, result_sha256: str
) -> SourceCitation:
    ev = source.evidence
    if ev.document_sha256 != document_sha256 or ev.result_sha256 != result_sha256:
        raise ValueError("Source evidence document/result digest mismatch")
    if ev.bbox is None:
        raise ValueError(f"Source {source.block!r} is missing required PDF bbox")
    return SourceCitation(
        block=source.block,
        page_idx=ev.page_idx,
        block_idx=ev.block_idx,
        physical_page=source.physical_page,
        printed=source.printed,
        block_type=source.type,
        evidence=ev,
        bbox=ev.bbox,
        span=source.span,
        formulas=source.formulas,
        image_source=source.image_source,
    )


def _assemble_unit(
    unit: ReleasedUnit, *, document_sha256: str, result_sha256: str
) -> UnitCitation:
    if unit.status != "ready" or unit.review_reasons:
        raise PermissionError(f"Unit {unit.id} is not an unrestricted ready release")
    source_citations = tuple(
        _assemble_source(
            src, document_sha256=document_sha256, result_sha256=result_sha256
        )
        for src in unit.sources
    )
    span_start = min(src.span[0] for src in source_citations)
    span_end = max(src.span[1] for src in source_citations)
    physical_pages = tuple(sorted({src.physical_page for src in source_citations}))
    printed_pages = tuple(
        dict.fromkeys(
            src.printed for src in source_citations if src.printed is not None
        )
    )
    return UnitCitation(
        unit_id=unit.id,
        order=unit.order,
        role=unit.role,
        section=unit.section,
        section_path=unit.section_path,
        number=unit.number,
        text=unit.text,
        source_text=unit.source_text,
        span=(span_start, span_end),
        sources=source_citations,
        physical_pages=physical_pages,
        printed_pages=printed_pages,
        term=unit.term,
    )


def assemble_citation(
    chunk: RagChunk,
    *,
    m3_root: Path | None = None,
    archive_cache: MiddleJsonArchiveCache | None = None,
) -> Citation:
    """Expand a released V2 RagChunk into a complete immutable Citation bundle."""
    if not isinstance(chunk, RagChunk):
        raise TypeError("Expected released RagChunk")
    if chunk.decision != "pass" or chunk.cleaner_mode != "v2":
        raise PermissionError(
            f"Only V2 pass RagChunks can be cited (got mode={chunk.cleaner_mode!r}, decision={chunk.decision!r})"
        )

    unit_citations = tuple(
        _assemble_unit(
            unit,
            document_sha256=chunk.document_sha256,
            result_sha256=chunk.result_sha256,
        )
        for unit in chunk.units
    )
    physical_pages = tuple(
        sorted({page for unit in unit_citations for page in unit.physical_pages})
    )
    printed_pages = tuple(
        dict.fromkeys(
            printed for unit in unit_citations for printed in unit.printed_pages
        )
    )

    verifier = archive_cache or (
        MiddleJsonArchiveCache(m3_root) if m3_root is not None else None
    )
    citation = Citation(
        chunk_id=chunk.chunk_id,
        version=chunk.version,
        document_sha256=chunk.document_sha256,
        result_sha256=chunk.result_sha256,
        cleaner_mode=chunk.cleaner_mode,
        semantic_digest=chunk.semantic_digest,
        report_digest=chunk.report_digest,
        decision=chunk.decision,
        units=unit_citations,
        physical_pages=physical_pages,
        printed_pages=printed_pages,
        middle_json_verified=False,
    )
    if verifier is not None:
        verifier.verify_citation(citation)
        citation = citation.model_copy(update={"middle_json_verified": True})
    return citation
