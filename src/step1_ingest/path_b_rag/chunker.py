"""Pack verified R1 baseline chunks without splitting evidence-bearing M6 units."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from .contracts import RagChunk, ReleasedUnit, TrialChunk, adjacent


@dataclass(frozen=True)
class ChunkStats:
    input_units: int
    covered_units: int
    chunks: int
    overlap_units: int
    duplicate_texts: int
    over_target: int
    max_chars: int
    tables: int
    multipage_units: int
    sources: int
    with_bbox: int
    formulas: int


def _metadata(chunk: RagChunk) -> dict:
    return chunk.model_dump(exclude={"units", "contexts"})


def _baseline(released: Sequence[RagChunk]) -> list[ReleasedUnit]:
    units = []
    seen = set()
    for item in released:
        if (
            bool(item.contexts) != bool(released[0].contexts)
            or len(item.units) != 1
            or _metadata(item) != _metadata(released[0])
        ):
            raise ValueError(
                "Expected one unit per baseline chunk from a single snapshot"
            )
        unit = item.units[0]
        if unit.id in seen or (units and unit.order <= units[-1].order):
            raise ValueError("Duplicate or unordered baseline")
        seen.add(unit.id)
        units.append(unit)
    return units


@dataclass(frozen=True)
class SectionChunker:
    """Character targets count the joining newlines. Token limits are hard."""

    target_chars: int = 800
    overlap_chars: int = 120
    count_tokens: Callable[[str], int] | None = None
    max_tokens: int | None = None

    def __post_init__(self):
        if not 0 <= self.overlap_chars < self.target_chars:
            raise ValueError("Require 0 <= overlap_chars < target_chars")
        if (self.count_tokens is None) != (self.max_tokens is None):
            raise ValueError("Supply both count_tokens and max_tokens")
        if self.max_tokens is not None and self.max_tokens <= 0:
            raise ValueError("Expected a positive token budget")

    def _within_budget(self, text: str) -> bool:
        if self.count_tokens is None or self.max_tokens is None:
            return True
        count = self.count_tokens(text)
        if type(count) is not int or count <= 0:
            raise ValueError("Invalid tokenizer count")
        return count <= self.max_tokens

    def chunk(self, released: Sequence[RagChunk]) -> tuple[RagChunk, ...]:
        units = _baseline(released)
        if not units:
            return ()
        meta = _metadata(released[0])
        contexts = tuple(ctx for c in released for ctx in c.contexts)

        def pack(start, end):
            factory = TrialChunk if isinstance(released[0], TrialChunk) else RagChunk
            return factory(**meta, units=units[start:end], contexts=contexts[start:end])

        for item in released:
            if not self._within_budget(item.embed_text):
                raise ValueError(f"Whole unit exceeds token budget: {item.units[0].id}")

        chunks = []
        start = fresh = 0
        for i in range(1, len(units)):
            joined = adjacent(units[i - 1], units[i], contexts[i] if contexts else None)
            if joined:
                candidate = pack(start, i + 1)
                if len(candidate.text) <= self.target_chars and self._within_budget(
                    candidate.embed_text
                ):
                    continue

            chunks.append(pack(start, i))
            start = i
            # Only reuse a fresh suffix, and never overlap a normative list.
            if joined and units[i].role != "normative_reference":
                while start > fresh and units[start - 1].role != "normative_reference":
                    candidate = pack(start - 1, i + 1)
                    overlap = len(candidate.text) - len(units[i].text) - 1
                    if (
                        overlap > self.overlap_chars
                        or len(candidate.text) > self.target_chars
                        or not self._within_budget(candidate.embed_text)
                    ):
                        break
                    start -= 1
            fresh = i
        chunks.append(pack(start, len(units)))
        return tuple(chunks)

    def audit(
        self, released: Sequence[RagChunk], chunks: Sequence[RagChunk]
    ) -> ChunkStats:
        """Verify coverage and suffix overlap against the original baseline."""
        units = _baseline(released)
        positions = {u.id: i for i, u in enumerate(units)}
        cursor = previous_cursor = 0
        ids = set()
        for c in chunks:
            start = positions.get(c.units[0].id, -1)
            end = start + len(c.units)
            if not previous_cursor <= start <= cursor < end:
                raise ValueError("Gap, duplicate or invalid overlap")
            if (
                _metadata(c) != _metadata(released[0])
                or list(c.units) != units[start:end]
                or c.contexts
                != tuple(ctx for item in released[start:end] for ctx in item.contexts)
            ):
                raise ValueError("Changed evidence or snapshot")
            if any(
                not adjacent(a, b, c.contexts[i] if c.contexts else None)
                for i, (a, b) in enumerate(zip(c.units, c.units[1:]), 1)
            ):
                raise ValueError("Crossed section or order gap")
            if (
                any(u.role == "normative_reference" for u in units[start:cursor])
                or len("\n".join(u.text for u in units[start:cursor]))
                > self.overlap_chars
            ):
                raise ValueError("Excessive overlap")
            if len(c.text) > self.target_chars and len(c.units) > 1:
                raise ValueError("Oversized merged chunk")
            if not self._within_budget(c.embed_text):
                raise ValueError("Exceeded token budget")
            key = c.chunk_id
            if key in ids:
                raise ValueError("Duplicate chunk ID")
            ids.add(key)
            previous_cursor, cursor = cursor, end
        if cursor != len(units):
            raise ValueError("Incomplete coverage")

        sources = [s for u in units for s in u.sources]
        return ChunkStats(
            input_units=len(units),
            covered_units=cursor,
            chunks=len(chunks),
            overlap_units=sum(len(c.units) for c in chunks) - cursor,
            duplicate_texts=len(chunks) - len({c.text for c in chunks}),
            over_target=sum(len(c.text) > self.target_chars for c in chunks),
            max_chars=max((len(c.text) for c in chunks), default=0),
            tables=sum(u.role == "table" for u in units),
            multipage_units=sum(
                len({s.physical_page for s in u.sources}) > 1 for u in units
            ),
            sources=len(sources),
            with_bbox=sum(s.evidence.bbox is not None for s in sources),
            formulas=sum(len(s.formulas) for s in sources),
        )


def p0_chunks(artifact, report, filename, pages, *, ocr_blocks=None):
    from ..processing.p0_gate import assess

    return _trial_pack(
        artifact,
        report,
        assess(filename, artifact, report, pages, ocr_blocks=ocr_blocks),
    )


def p1_chunks(artifact, report, filename, pages, *, stage="P1-B3", target_chars=800):
    from ..processing.p1_gate import assess_with_groups

    fatal, _, reasons, atomic_groups = assess_with_groups(
        filename, artifact, report, pages, stage=stage
    )
    if fatal:
        raise PermissionError(fatal)
    return _trial_pack_atomic(
        artifact, report, reasons, atomic_groups, target_chars=target_chars
    )


def p2_chunks(
    artifact,
    report,
    filename,
    pages,
    *,
    stage="P2-SCAN",
    target_chars=800,
    ocr_doc=None,
    evidence=None,
):
    from ..processing.p2_gate import assess_with_groups

    fatal, _, reasons, atomic_groups = assess_with_groups(
        filename, artifact, report, pages, stage=stage, ocr_doc=ocr_doc, evidence=evidence
    )
    if fatal:
        raise PermissionError(fatal)
    return _trial_pack_atomic(
        artifact, report, reasons, atomic_groups, target_chars=target_chars
    )


def trial_chunks(artifact, report, filename, pages, holds):
    from ..processing.partial_gate import assess

    return _trial_pack(
        artifact, report, assess(filename, artifact, report, pages, holds)
    )


def _trial_pack_atomic(artifact, report, reasons, atomic_groups, *, target_chars=800):
    from ..processing.quality_gate import fingerprint

    gate = report["gate"]
    rag = gate["purposes"]["rag"]
    if (
        rag["decision"] != "review"
        or set(reasons) != set(rag["scope"])
        or fingerprint(artifact) != gate["semantic_digest"]
        or not report["source_verified"]
    ):
        raise ValueError("Invalid partial handoff")
    meta = {
        "version": "1.0",
        "document_sha256": report["document_sha256"],
        "result_sha256": report["result_sha256"],
        "cleaner_mode": gate["cleaner_mode"],
        "semantic_digest": gate["semantic_digest"],
        "report_digest": fingerprint(report),
        "decision": "trial",
        "incomplete": True,
        "policy_digest": fingerprint(reasons),
    }
    admitted = [
        TrialChunk(**meta, units=[unit])
        for unit in artifact["units"]
        if reasons.get(unit["id"]) == []
    ]
    if not admitted:
        return ()

    # Map each atomic group's member IDs to its contiguous block of admitted units.
    group_map: dict[str, tuple[str, ...]] = {}
    for grp in atomic_groups:
        for uid in grp:
            group_map[uid] = grp

    units = [c.units[0] for c in admitted]
    blocks: list[list[int]] = []
    i = 0
    while i < len(units):
        uid = units[i].id
        if uid in group_map:
            grp = group_map[uid]
            end = i + len(grp)
            if tuple(u.id for u in units[i:end]) != grp:
                raise ValueError("Broken atomic list group alignment")
            blocks.append(list(range(i, end)))
            i = end
        else:
            blocks.append([i])
            i += 1

    chunks: list[TrialChunk] = []
    cur: list[int] = list(blocks[0])
    for blk in blocks[1:]:
        can_join = adjacent(units[cur[-1]], units[blk[0]], None)
        if can_join:
            cand = TrialChunk(**meta, units=[units[j] for j in cur + blk])
            if len(cand.text) <= target_chars:
                cur.extend(blk)
                continue
        chunks.append(TrialChunk(**meta, units=[units[j] for j in cur]))
        cur = list(blk)
    chunks.append(TrialChunk(**meta, units=[units[j] for j in cur]))

    # Strict audit: exact coverage, zero overlap, monotonic order, and intact atomic groups.
    seen_ids = [u.id for c in chunks for u in c.units]
    expected_ids = [k for k, v in reasons.items() if not v]
    if seen_ids != expected_ids:
        raise ValueError("Incomplete or reordered selection")
    chunk_by_uid = {u.id: c.chunk_id for c in chunks for u in c.units}
    for grp in atomic_groups:
        if len({chunk_by_uid[uid] for uid in grp}) != 1:
            raise ValueError("Atomic list group split across chunks")
    return tuple(chunks)


def _trial_pack(artifact, report, result):
    fatal, _, reasons = result
    if fatal:
        raise PermissionError(fatal)
    from ..processing.quality_gate import fingerprint

    gate = report["gate"]
    rag = gate["purposes"]["rag"]
    if (
        rag["decision"] != "review"
        or set(reasons) != set(rag["scope"])
        or fingerprint(artifact) != gate["semantic_digest"]
        or not report["source_verified"]
    ):
        raise ValueError("Invalid partial handoff")
    baseline = []
    meta = {
        "version": "1.0",
        "document_sha256": report["document_sha256"],
        "result_sha256": report["result_sha256"],
        "cleaner_mode": gate["cleaner_mode"],
        "semantic_digest": gate["semantic_digest"],
        "report_digest": fingerprint(report),
        "decision": "trial",
        "incomplete": True,
        "policy_digest": fingerprint(reasons),
    }
    for unit in artifact["units"]:
        if reasons.get(unit["id"]) == []:
            baseline.append(TrialChunk(**meta, units=[unit]))
    chunker = SectionChunker(overlap_chars=0)
    chunks = chunker.chunk(baseline)
    chunker.audit(baseline, chunks)
    if [u.id for c in chunks for u in c.units] != [
        k for k, v in reasons.items() if not v
    ]:
        raise ValueError("Incomplete or reordered selection")
    return chunks
