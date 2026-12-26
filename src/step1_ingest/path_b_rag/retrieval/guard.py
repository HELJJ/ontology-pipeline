"""R5.4 Release Guard & Retrieval API.

Enforces fail-closed release and provenance integrity checks (M7 rag=pass, V2 mode,
complete block/page/bbox/formula evidence chain) before returning immutable Pydantic
retrieval results, implements the R1 Retriever protocol, and provides assembly
factories including the approved 230 internal service entry point.
"""

import math
import os
from collections.abc import Mapping
from pathlib import Path

from pydantic import NonNegativeInt, PositiveInt, model_validator

from ..chunker import SectionChunker
from ..contracts import (
    Chunker,
    Embedder,
    Hit,
    RagChunk,
    Record,
    ReleasedUnit,
    load_chunks,
)
from ..contracts import HybridIndex as HybridIndexProtocol
from ..embedder import BASE_URL, MODEL, TEIEmbedder
from ..vector_store import HybridIndex
from .fusion import (
    DedupeStrategy,
    FusionConfig,
    FusionTrace,
    OverlapInfo,
    SearchMode,
    recall_and_fuse,
)
from .provenance import Citation, MiddleJsonArchiveCache, assemble_citation
from .query import RetrievalFilter, RetrievalQuery, encode_query, preprocess_query

DEFAULT_230_REVISION = "a46a13810c9d7f876fccd8d7017512ebc265d2c1"
DEFAULT_230_LOCAL_MODEL_ID = "/data/BAAI/bge-m3"


class RetrievalHit(Hit):
    """Immutable R5 retrieval hit conforming to contracts.Hit with trace and citation."""

    rank: PositiveInt
    trace: FusionTrace
    overlap: OverlapInfo
    citation: Citation

    @model_validator(mode="after")
    def verify_alignment(self):
        if self.chunk.chunk_id != self.citation.chunk_id:
            raise ValueError("RetrievalHit chunk_id does not match citation")
        if self.chunk.document_sha256 != self.citation.document_sha256:
            raise ValueError("RetrievalHit document_sha256 does not match citation")
        if self.chunk.report_digest != self.citation.report_digest:
            raise ValueError("RetrievalHit report_digest does not match citation")
        if not math.isclose(
            self.score, self.trace.rrf_score, rel_tol=1e-9, abs_tol=1e-12
        ):
            raise ValueError("RetrievalHit score must match trace.rrf_score")
        return self

    def to_hit(self) -> Hit:
        """Project down to the minimal R1 contracts.Hit record."""
        return Hit(chunk=self.chunk, score=self.score)


class RetrievalResponse(Record):
    """Immutable structured response returned by HybridRetriever.search()."""

    query: RetrievalQuery
    filters: RetrievalFilter
    mode: SearchMode
    limit: PositiveInt
    config: FusionConfig
    hits: tuple[RetrievalHit, ...]
    total_candidates: NonNegativeInt
    deduplicated_count: NonNegativeInt
    verified_release: bool = True


def verify_release_and_provenance(
    chunk: RagChunk,
    citation: Citation,
    *,
    expected_filter: RetrievalFilter | None = None,
    allowed_reports: Mapping[str, str] | None = None,
    archive_cache: MiddleJsonArchiveCache | None = None,
) -> None:
    """Fail-closed guard verifying M7 rag=pass release and full evidence self-consistency."""
    if not isinstance(chunk, RagChunk):
        raise PermissionError(
            "Expected released RagChunk; review/block payloads are forbidden"
        )
    validated = RagChunk.model_validate_json(chunk.model_dump_json())
    if validated.decision != "pass":
        raise PermissionError(
            f"M7 rag decision must be 'pass', got {validated.decision!r}"
        )
    if validated.cleaner_mode != "v2":
        raise PermissionError(
            f"Only V2 releases allowed, got {validated.cleaner_mode!r}"
        )

    if allowed_reports is not None:
        expected_report = allowed_reports.get(validated.document_sha256)
        if expected_report is None or expected_report != validated.report_digest:
            raise PermissionError(
                f"Document {validated.document_sha256} report_digest is not in authorized pass set"
            )

    if len(validated.units) != len(citation.units):
        raise ValueError("Citation unit count does not match chunk")
    if (
        citation.chunk_id != validated.chunk_id
        or citation.document_sha256 != validated.document_sha256
        or citation.result_sha256 != validated.result_sha256
        or citation.cleaner_mode != validated.cleaner_mode
        or citation.semantic_digest != validated.semantic_digest
        or citation.report_digest != validated.report_digest
        or citation.decision != "pass"
    ):
        raise ValueError("Citation document-level provenance diverges from RagChunk")

    for unit, unit_cit in zip(validated.units, citation.units, strict=True):
        if (
            not isinstance(unit, ReleasedUnit)
            or unit.status != "ready"
            or unit.review_reasons
            or not unit.text.strip()
        ):
            raise PermissionError(
                f"Unreleased or review unit {unit.id!r} cannot be returned"
            )
        if (
            unit_cit.unit_id != unit.id
            or unit_cit.order != unit.order
            or unit_cit.role != unit.role
            or unit_cit.section != unit.section
            or unit_cit.section_path != unit.section_path
            or unit_cit.number != unit.number
            or unit_cit.text != unit.text
            or unit_cit.source_text != unit.source_text
            or len(unit_cit.sources) != len(unit.sources)
        ):
            raise ValueError(f"Citation unit metadata diverges for unit {unit.id}")

        for src, src_cit in zip(unit.sources, unit_cit.sources, strict=True):
            ev = src.evidence
            expected_block = f"/pages/{ev.page_idx}/blocks/{ev.block_idx}"
            if (
                ev.document_sha256 != validated.document_sha256
                or ev.result_sha256 != validated.result_sha256
                or src.physical_page != ev.page_idx + 1
                or src.block != expected_block
                or ev.bbox is None
                or not 0 <= src.span[0] <= src.span[1] <= len(unit.source_text)
            ):
                raise ValueError(
                    f"Incomplete or inconsistent source evidence at {src.block!r}"
                )
            if (
                src_cit.block != src.block
                or src_cit.physical_page != src.physical_page
                or src_cit.printed != src.printed
                or src_cit.bbox != ev.bbox
                or src_cit.span != src.span
                or src_cit.formulas != src.formulas
                or src_cit.image_source != src.image_source
            ):
                raise ValueError(
                    f"Citation source diverges from chunk evidence at {src.block!r}"
                )

    if (
        expected_filter is not None
        and not expected_filter.is_empty
        and not expected_filter.matches(validated)
    ):
        raise ValueError("Returned chunk violates active RetrievalFilter constraints")

    if archive_cache is not None:
        if not citation.middle_json_verified:
            raise ValueError("Citation was not verified against M3 middle_json.json")
        archive_cache.verify_citation(citation)


class ReleaseGuard:
    """Output-side release & provenance verifier for R5 retrieval results."""

    def __init__(
        self,
        *,
        m3_root: Path | None = None,
        archive_cache: MiddleJsonArchiveCache | None = None,
        allowed_reports: Mapping[str, str] | None = None,
    ) -> None:
        self.archive_cache = archive_cache or (
            MiddleJsonArchiveCache(m3_root) if m3_root is not None else None
        )
        self.allowed_reports = (
            dict(allowed_reports) if allowed_reports is not None else None
        )

    def verify_hits(
        self,
        hits: tuple[RetrievalHit, ...],
        *,
        expected_filter: RetrievalFilter | None = None,
        dedupe_strategy: DedupeStrategy = "merge_overlap",
    ) -> None:
        seen_chunks: set[str] = set()
        seen_units: set[str] = set()
        prev_sort_key: tuple[float, str] | None = None

        for expected_rank, hit in enumerate(hits, start=1):
            if hit.rank != expected_rank:
                raise ValueError(
                    f"Non-contiguous hit rank: expected {expected_rank}, got {hit.rank}"
                )
            cid = hit.chunk.chunk_id
            if cid in seen_chunks:
                raise ValueError(f"Duplicate chunk_id in retrieval response: {cid}")
            seen_chunks.add(cid)

            sort_key = (-hit.score, cid)
            if prev_sort_key is not None and sort_key < prev_sort_key:
                raise ValueError("Retrieval hits are not sorted by (-score, chunk_id)")
            prev_sort_key = sort_key

            verify_release_and_provenance(
                hit.chunk,
                hit.citation,
                expected_filter=expected_filter,
                allowed_reports=self.allowed_reports,
                archive_cache=self.archive_cache,
            )

            if dedupe_strategy == "merge_overlap":
                for unit in hit.chunk.units:
                    if unit.id in seen_units:
                        raise ValueError(
                            f"Duplicate unit_id {unit.id} leaked past merge_overlap deduplication"
                        )
                    seen_units.add(unit.id)

    @staticmethod
    def load_verified_document(
        m6_dir: Path,
        m7_report: Path,
        *,
        doc_dir: Path | None = None,
        chunker: Chunker | None = None,
    ) -> tuple[RagChunk, ...]:
        """Load and optionally R2-pack a single M7 rag=pass V2 document.

        Review documents raise PermissionError; block or tampered archives raise ValueError.
        """
        baseline = load_chunks(m6_dir, m7_report, doc_dir=doc_dir)
        if any(c.cleaner_mode != "v2" or c.decision != "pass" for c in baseline):
            raise PermissionError(
                "Only V2 pass releases may enter the RAG retrieval pipeline"
            )
        if chunker is None:
            return baseline
        packed = tuple(chunker.chunk(baseline))
        if isinstance(chunker, SectionChunker):
            chunker.audit(baseline, packed)
        return packed


class HybridRetriever:
    """Unified R5 retriever implementing contracts.Retriever with R5.1–R5.4 guarantees."""

    def __init__(
        self,
        *,
        index: HybridIndexProtocol,
        embedder: Embedder | None = None,
        config: FusionConfig | None = None,
        m3_root: Path | None = None,
        allowed_reports: Mapping[str, str] | None = None,
    ) -> None:
        self.index = index
        self.embedder = embedder
        self.config = config or FusionConfig()
        self.archive_cache = (
            MiddleJsonArchiveCache(m3_root) if m3_root is not None else None
        )
        self.guard = ReleaseGuard(
            archive_cache=self.archive_cache,
            allowed_reports=allowed_reports,
        )

    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        filters: RetrievalFilter | None = None,
        mode: SearchMode = "hybrid",
        dedupe_strategy: DedupeStrategy | None = None,
        config: FusionConfig | None = None,
    ) -> RetrievalResponse:
        """Execute R5.1–R5.4 and return an immutable, release-verified RetrievalResponse."""
        if type(limit) is not int or limit <= 0:
            raise ValueError("limit must be a positive integer")
        if mode not in ("hybrid", "dense", "bm25"):
            raise ValueError(f"Unsupported search mode: {mode!r}")

        active_config = config or self.config
        active_filters = filters or RetrievalFilter()
        active_strategy = dedupe_strategy or active_config.dedupe_strategy

        # R5.1 Query preprocessing & dense vector encoding
        prepared = preprocess_query(query)
        vector: tuple[float, ...] | None = None
        if mode in ("hybrid", "dense"):
            if self.embedder is None:
                raise ValueError(f"Embedder is required for mode={mode!r}")
            vector = encode_query(prepared, self.embedder)

        # R5.2 Dual-branch recall, RRF fusion, and overlap unit deduplication
        candidates, total_candidates, deduplicated_count = recall_and_fuse(
            self.index,
            prepared,
            vector=vector,
            filters=active_filters,
            limit=limit,
            mode=mode,
            config=active_config,
            dedupe_strategy=active_strategy,
        )

        # R5.3 Unit- and bbox-level provenance assembly
        hits = tuple(
            RetrievalHit(
                chunk=cand.chunk,
                score=cand.score,
                rank=rank,
                trace=cand.trace,
                overlap=cand.overlap,
                citation=assemble_citation(
                    cand.chunk, archive_cache=self.archive_cache
                ),
            )
            for rank, cand in enumerate(candidates, start=1)
        )

        # R5.4 Release & provenance integrity guard
        self.guard.verify_hits(
            hits,
            expected_filter=active_filters,
            dedupe_strategy=active_strategy,
        )

        return RetrievalResponse(
            query=prepared,
            filters=active_filters,
            mode=mode,
            limit=limit,
            config=active_config,
            hits=hits,
            total_candidates=total_candidates,
            deduplicated_count=deduplicated_count,
            verified_release=True,
        )

    def retrieve(
        self,
        query: str,
        *,
        limit: int = 10,
        filters: RetrievalFilter | None = None,
        mode: SearchMode = "hybrid",
        dedupe_strategy: DedupeStrategy | None = None,
    ) -> tuple[RetrievalHit, ...]:
        """contracts.Retriever protocol entry point returning verified RetrievalHits."""
        return self.search(
            query,
            limit=limit,
            filters=filters,
            mode=mode,
            dedupe_strategy=dedupe_strategy,
        ).hits

    @classmethod
    def on_230(
        cls,
        index_path: Path,
        *,
        collection: str,
        cache_path: Path | None = None,
        batch_size: int = 4,
        config: FusionConfig | None = None,
        m3_root: Path | None = None,
        allowed_reports: Mapping[str, str] | None = None,
        revision: str | None = None,
        local_model_id: str | None = None,
    ) -> "HybridRetriever":
        """Shortcut factory targeting approved 230 internal TEI + Qdrant services.

        Reads TEI_API_KEY and QDRANT_API_KEY strictly from environment variables.
        """
        url = os.getenv("EMBEDDING_BASE_URL", BASE_URL).rstrip("/")
        if url not in (BASE_URL, BASE_URL + "/embeddings"):
            raise ValueError("Unexpected TEI endpoint")
        if os.getenv("EMBEDDING_MODEL", MODEL) != MODEL:
            raise ValueError("Expected BAAI/bge-m3")

        tei_key = os.environ.get("TEI_API_KEY")
        if not tei_key:
            raise ValueError("TEI_API_KEY required")

        resolved_revision = revision or os.getenv(
            "EMBEDDING_REVISION", DEFAULT_230_REVISION
        )
        resolved_local_model = (
            local_model_id
            if local_model_id is not None
            else os.getenv("TEI_LOCAL_MODEL_ID", DEFAULT_230_LOCAL_MODEL_ID)
        )
        resolved_cache = cache_path or Path(
            os.getenv("R3_CACHE_PATH", "data/outputs/step1_index/v2/pass/bge.sqlite3")
        )

        embedder = TEIEmbedder(
            BASE_URL,
            revision=resolved_revision,
            api_key=tei_key,
            local_model_id=resolved_local_model,
            cache_path=resolved_cache,
            batch_size=batch_size,
        )
        index = HybridIndex.on_230(
            Path(index_path),
            collection=collection,
            model=embedder.model,
        )
        return cls(
            index=index,
            embedder=embedder,
            config=config,
            m3_root=m3_root,
            allowed_reports=allowed_reports,
        )


def create_retriever(
    *,
    index: HybridIndexProtocol | None = None,
    embedder: Embedder | None = None,
    index_path: Path | None = None,
    collection: str | None = None,
    cache_path: Path | None = None,
    batch_size: int = 4,
    config: FusionConfig | None = None,
    m3_root: Path | None = None,
    allowed_reports: Mapping[str, str] | None = None,
) -> HybridRetriever:
    """Assemble a HybridRetriever from explicit backends or the approved 230 stack."""
    if index is not None:
        return HybridRetriever(
            index=index,
            embedder=embedder,
            config=config,
            m3_root=m3_root,
            allowed_reports=allowed_reports,
        )
    if index_path is None or collection is None:
        raise ValueError(
            "Provide either an explicit index or (index_path, collection) for 230 assembly"
        )
    return HybridRetriever.on_230(
        index_path,
        collection=collection,
        cache_path=cache_path,
        batch_size=batch_size,
        config=config,
        m3_root=m3_root,
        allowed_reports=allowed_reports,
    )
