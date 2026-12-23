"""R5.2 Dual-Branch Recall & RRF Fusion.

Coordinates R4 HybridIndex dense (Qdrant) and lexical (Chinese BM25) recall under
identical filter predicates, fuses heterogeneous rankings via configurable Reciprocal
Rank Fusion (RRF) with per-branch explainability traces, and handles R2 overlap unit
deduplication/merging.
"""

import inspect
from collections.abc import Sequence
from typing import Literal

from pydantic import Field, PositiveInt

from src.common.schemas import Digest

from ..contracts import Hit, HybridIndex, RagChunk, Record
from ..vector_store import _terms, bm25
from .query import RetrievalFilter, RetrievalQuery

SearchMode = Literal["hybrid", "dense", "bm25"]
DedupeStrategy = Literal["merge_overlap", "mark_only", "none"]
BranchName = Literal["dense", "bm25"]


class FusionConfig(Record):
    """Configuration for dual-branch prefetching, RRF fusion, and overlap dedupe."""

    rrf_k: PositiveInt = 60
    prefetch_k: PositiveInt = 30
    dense_weight: float = Field(default=1.0, gt=0)
    bm25_weight: float = Field(default=1.0, gt=0)
    preserve_exact_id_priority: bool = True
    dedupe_strategy: DedupeStrategy = "merge_overlap"


class FusionTrace(Record):
    """Explainable per-hit trace recording ranks, raw scores, and RRF breakdown."""

    mode: SearchMode
    dense_rank: PositiveInt | None = None
    dense_score: float | None = None
    bm25_rank: PositiveInt | None = None
    bm25_score: float | None = None
    rrf_score: float
    exact_identifier_match: bool = False
    exact_boost: float = 0.0
    matched_branches: tuple[BranchName, ...] = Field(min_length=1)
    rrf_k: PositiveInt
    dense_weight: float
    bm25_weight: float


class OverlapInfo(Record):
    """Annotation for R2 adjacent-chunk unit overlaps across sibling chunks."""

    strategy: DedupeStrategy
    overlap_unit_ids: tuple[Digest, ...] = ()
    merged_chunk_ids: tuple[Digest, ...] = ()
    sibling_chunk_ids: tuple[Digest, ...] = ()


class FusedCandidate(Record):
    """Intermediate fused hit before R5.3 provenance expansion and R5.4 guarding."""

    chunk: RagChunk
    score: float
    trace: FusionTrace
    overlap: OverlapInfo


def _dedupe_branch(hits: Sequence[Hit]) -> list[Hit]:
    seen: set[str] = set()
    ordered: list[Hit] = []
    for hit in hits:
        key = hit.chunk.chunk_id
        if key in seen:
            continue
        seen.add(key)
        ordered.append(hit)
    return ordered


def _accepts_kwarg(fn, name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    return name in sig.parameters or any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in sig.parameters.values()
    )


def recall_branches(
    index: HybridIndex,
    query: RetrievalQuery,
    *,
    vector: Sequence[float] | None,
    filters: RetrievalFilter,
    mode: SearchMode = "hybrid",
    prefetch_k: int = 30,
) -> tuple[list[Hit], list[Hit]]:
    """Invoke R4 dense and/or lexical branches under strictly identical filter semantics."""
    if type(prefetch_k) is not int or prefetch_k <= 0:
        raise ValueError("prefetch_k must be a positive integer")
    if mode not in ("hybrid", "dense", "bm25"):
        raise ValueError(f"Unsupported search mode: {mode!r}")

    predicate = filters.matches if filters.has_chunk_predicate else None

    if mode == "bm25":
        search_lexical = getattr(index, "search_lexical", None)
        if callable(search_lexical):
            kwargs: dict = {"limit": prefetch_k}
            if _accepts_kwarg(search_lexical, "document_sha256"):
                kwargs["document_sha256"] = filters.document_sha256
            if _accepts_kwarg(search_lexical, "report_digest"):
                kwargs["report_digest"] = filters.report_digest
            if _accepts_kwarg(search_lexical, "predicate"):
                kwargs["predicate"] = predicate
            lexical_hits = list(search_lexical(query.lexical, **kwargs))
            if not _accepts_kwarg(search_lexical, "predicate") and not filters.is_empty:
                lexical_hits = [h for h in lexical_hits if filters.matches(h.chunk)]
            return [], _dedupe_branch(lexical_hits)[:prefetch_k]
        if vector is None:
            raise ValueError(
                "Index does not implement search_lexical(); provide an embedder or lexical-capable index"
            )

    if vector is None:
        raise ValueError(f"Query vector is required for mode={mode!r}")

    search_branches = getattr(index, "search_branches", None)
    if callable(search_branches):
        has_predicate_param = _accepts_kwarg(search_branches, "predicate")
        branch_limit = (
            prefetch_k
            if (has_predicate_param or not filters.has_chunk_predicate)
            else max(prefetch_k * 8, 1024)
        )
        kwargs = {"limit": branch_limit}
        if _accepts_kwarg(search_branches, "document_sha256"):
            kwargs["document_sha256"] = filters.document_sha256
        if _accepts_kwarg(search_branches, "report_digest"):
            kwargs["report_digest"] = filters.report_digest
        if has_predicate_param:
            kwargs["predicate"] = predicate

        dense_raw, lexical_raw = search_branches(query.lexical, vector, **kwargs)
        dense_hits = _dedupe_branch(dense_raw)
        lexical_hits = _dedupe_branch(lexical_raw)

        if not filters.is_empty and not has_predicate_param:
            dense_hits = [h for h in dense_hits if filters.matches(h.chunk)]
            filtered_chunks = [h.chunk for h in dense_hits]
            lexical_hits = (
                bm25(query.lexical, filtered_chunks, limit=prefetch_k)
                if filtered_chunks
                else []
            )

        if mode == "dense":
            return dense_hits[:prefetch_k], []
        if mode == "bm25":
            return [], lexical_hits[:prefetch_k]
        return dense_hits[:prefetch_k], lexical_hits[:prefetch_k]

    # Minimal contracts.HybridIndex fallback when only search() is implemented.
    fallback_limit = prefetch_k if filters.is_empty else max(prefetch_k * 8, 1024)
    raw_hits = _dedupe_branch(index.search(query.lexical, vector, limit=fallback_limit))
    if not filters.is_empty:
        raw_hits = [h for h in raw_hits if filters.matches(h.chunk)]
    if mode == "dense":
        return raw_hits[:prefetch_k], []
    lexical_hits = (
        bm25(query.lexical, [h.chunk for h in raw_hits], limit=prefetch_k)
        if raw_hits
        else []
    )
    if mode == "bm25":
        return [], lexical_hits
    return raw_hits[:prefetch_k], lexical_hits


def fuse_rrf(
    dense_hits: Sequence[Hit],
    bm25_hits: Sequence[Hit],
    *,
    mode: SearchMode = "hybrid",
    config: FusionConfig | None = None,
    query: RetrievalQuery | None = None,
) -> tuple[FusedCandidate, ...]:
    """Fuse dense and lexical candidate lists via Reciprocal Rank Fusion (RRF)."""
    cfg = config or FusionConfig()
    if mode not in ("hybrid", "dense", "bm25"):
        raise ValueError(f"Unsupported search mode: {mode!r}")

    dense_list = _dedupe_branch(dense_hits) if mode in ("hybrid", "dense") else []
    bm25_list = _dedupe_branch(bm25_hits) if mode in ("hybrid", "bm25") else []

    dense_map: dict[str, tuple[int, Hit]] = {
        hit.chunk.chunk_id: (rank, hit) for rank, hit in enumerate(dense_list, start=1)
    }
    bm25_map: dict[str, tuple[int, Hit]] = {
        hit.chunk.chunk_id: (rank, hit) for rank, hit in enumerate(bm25_list, start=1)
    }

    all_ids = dict.fromkeys((*dense_map.keys(), *bm25_map.keys()))
    query_std_ids = (
        set(query.features.standard_ids)
        if query is not None and query.features.standard_ids
        else set()
    )

    candidates: list[FusedCandidate] = []
    for chunk_id in all_ids:
        dense_entry = dense_map.get(chunk_id)
        bm25_entry = bm25_map.get(chunk_id)
        chunk = dense_entry[1].chunk if dense_entry is not None else bm25_entry[1].chunk

        rrf_score = 0.0
        branches: list[BranchName] = []
        dense_rank: int | None = None
        dense_score: float | None = None
        bm25_rank: int | None = None
        bm25_score: float | None = None

        if dense_entry is not None:
            dense_rank = dense_entry[0]
            dense_score = float(dense_entry[1].score)
            rrf_score += cfg.dense_weight / (cfg.rrf_k + dense_rank)
            branches.append("dense")
        if bm25_entry is not None:
            bm25_rank = bm25_entry[0]
            bm25_score = float(bm25_entry[1].score)
            rrf_score += cfg.bm25_weight / (cfg.rrf_k + bm25_rank)
            branches.append("bm25")

        exact_match = False
        exact_boost = 0.0
        if (
            cfg.preserve_exact_id_priority
            and query_std_ids
            and mode in ("hybrid", "bm25")
        ):
            chunk_std_ids = _terms(chunk.embed_text)[1]
            if query_std_ids & chunk_std_ids:
                exact_match = True
                if mode == "hybrid":
                    exact_boost = (cfg.dense_weight + cfg.bm25_weight) / (cfg.rrf_k + 1)
                else:
                    exact_boost = cfg.bm25_weight / (cfg.rrf_k + 1)
                rrf_score += exact_boost

        trace = FusionTrace(
            mode=mode,
            dense_rank=dense_rank,
            dense_score=dense_score,
            bm25_rank=bm25_rank,
            bm25_score=bm25_score,
            rrf_score=rrf_score,
            exact_identifier_match=exact_match,
            exact_boost=exact_boost,
            matched_branches=tuple(branches),
            rrf_k=cfg.rrf_k,
            dense_weight=cfg.dense_weight,
            bm25_weight=cfg.bm25_weight,
        )
        candidates.append(
            FusedCandidate(
                chunk=chunk,
                score=rrf_score,
                trace=trace,
                overlap=OverlapInfo(strategy=cfg.dedupe_strategy),
            )
        )

    # Deterministic tie-breaking per R1: descending score, then ascending chunk_id.
    candidates.sort(key=lambda item: (-item.score, item.chunk.chunk_id))
    return tuple(candidates)


def deduplicate_overlaps(
    candidates: Sequence[FusedCandidate],
    *,
    strategy: DedupeStrategy = "merge_overlap",
    limit: int | None = None,
) -> tuple[tuple[FusedCandidate, ...], int]:
    """Handle R2 overlap units across adjacent chunks without breaking chunk provenance.

    - ``merge_overlap``: keeps the highest-ranked chunk per overlapping unit_id,
      records merged sibling chunk_ids and shared unit_ids on the primary hit, and
      prevents the same clause from occupying multiple Top-K slots.
    - ``mark_only``: retains all top candidates up to ``limit`` while annotating shared
      unit_ids and sibling chunk_ids on overlapping chunks.
    - ``none``: returns raw chunk-level ranking truncated to ``limit``.
    """
    if strategy not in ("merge_overlap", "mark_only", "none"):
        raise ValueError(f"Unsupported dedupe strategy: {strategy!r}")
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("limit must be a positive integer when provided")

    if strategy == "none":
        sliced = tuple(
            cand.model_copy(update={"overlap": OverlapInfo(strategy="none")})
            for cand in (candidates[:limit] if limit is not None else candidates)
        )
        return sliced, 0

    if strategy == "mark_only":
        window = list(candidates[:limit] if limit is not None else candidates)
        unit_sets = [{u.id for u in c.chunk.units} for c in window]
        annotated: list[FusedCandidate] = []
        for idx, cand in enumerate(window):
            shared_units: list[str] = []
            siblings: list[str] = []
            for other_idx, other in enumerate(window):
                if other_idx == idx:
                    continue
                common = [
                    u.id for u in cand.chunk.units if u.id in unit_sets[other_idx]
                ]
                if common:
                    siblings.append(other.chunk.chunk_id)
                    for uid in common:
                        if uid not in shared_units:
                            shared_units.append(uid)
            annotated.append(
                cand.model_copy(
                    update={
                        "overlap": OverlapInfo(
                            strategy="mark_only",
                            overlap_unit_ids=tuple(shared_units),
                            merged_chunk_ids=(),
                            sibling_chunk_ids=tuple(siblings),
                        )
                    }
                )
            )
        return tuple(annotated), 0

    # merge_overlap
    kept: list[FusedCandidate] = []
    owner_by_unit: dict[str, int] = {}
    overlap_units_by_kept: list[list[str]] = []
    merged_chunks_by_kept: list[list[str]] = []
    deduplicated_count = 0

    for cand in candidates:
        unit_ids = [u.id for u in cand.chunk.units]
        matched_owners = [
            owner_by_unit[uid] for uid in unit_ids if uid in owner_by_unit
        ]
        if matched_owners:
            primary_idx = min(matched_owners)
            primary_units = {u.id for u in kept[primary_idx].chunk.units}
            for uid in unit_ids:
                if (
                    uid in primary_units
                    and uid not in overlap_units_by_kept[primary_idx]
                ):
                    overlap_units_by_kept[primary_idx].append(uid)
            cid = cand.chunk.chunk_id
            if cid not in merged_chunks_by_kept[primary_idx]:
                merged_chunks_by_kept[primary_idx].append(cid)
            deduplicated_count += 1
            continue

        if limit is not None and len(kept) >= limit:
            continue

        primary_idx = len(kept)
        kept.append(cand)
        overlap_units_by_kept.append([])
        merged_chunks_by_kept.append([])
        for uid in unit_ids:
            owner_by_unit[uid] = primary_idx

    result: list[FusedCandidate] = []
    for idx, cand in enumerate(kept):
        merged = tuple(merged_chunks_by_kept[idx])
        result.append(
            cand.model_copy(
                update={
                    "overlap": OverlapInfo(
                        strategy="merge_overlap",
                        overlap_unit_ids=tuple(overlap_units_by_kept[idx]),
                        merged_chunk_ids=merged,
                        sibling_chunk_ids=merged,
                    )
                }
            )
        )
    return tuple(result), deduplicated_count


def recall_and_fuse(
    index: HybridIndex,
    query: RetrievalQuery,
    *,
    vector: Sequence[float] | None,
    filters: RetrievalFilter,
    limit: int = 10,
    mode: SearchMode = "hybrid",
    config: FusionConfig | None = None,
    dedupe_strategy: DedupeStrategy | None = None,
) -> tuple[tuple[FusedCandidate, ...], int, int]:
    """Execute R5.2 end-to-end: branch recall -> RRF fusion -> overlap deduplication."""
    if type(limit) is not int or limit <= 0:
        raise ValueError("limit must be a positive integer")
    cfg = config or FusionConfig()
    strategy = dedupe_strategy or cfg.dedupe_strategy
    effective_prefetch = max(
        cfg.prefetch_k, limit * 2 if strategy == "merge_overlap" else limit
    )

    dense_hits, bm25_hits = recall_branches(
        index,
        query,
        vector=vector,
        filters=filters,
        mode=mode,
        prefetch_k=effective_prefetch,
    )
    fused = fuse_rrf(
        dense_hits,
        bm25_hits,
        mode=mode,
        config=cfg,
        query=query,
    )
    selected, deduplicated_count = deduplicate_overlaps(
        fused,
        strategy=strategy,
        limit=limit,
    )
    return selected, len(fused), deduplicated_count
