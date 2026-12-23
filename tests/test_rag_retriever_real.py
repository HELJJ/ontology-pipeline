"""R5 hybrid retrieval & provenance verification on the real V2 trial archives.

All corpus records, units, chunks, bounding boxes, formulas, and gate decisions are
loaded directly from E:/trial_ad209/recheck (3 pass, 5 review, 4 block). No synthetic
business documents are constructed.
"""

import hashlib
import json
import math
import os
import tempfile
import unittest
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

import httpx
from pydantic import ValidationError

from src.step1_ingest.path_b_rag.chunker import SectionChunker
from src.step1_ingest.path_b_rag.contracts import (
    Hit,
    RagChunk,
    Retriever,
    load_chunks,
    load_review,
)
from src.step1_ingest.path_b_rag.retriever import (
    DEFAULT_230_LOCAL_MODEL_ID,
    DEFAULT_230_REVISION,
    FusionConfig,
    HybridRetriever,
    MiddleJsonArchiveCache,
    ReleaseGuard,
    RetrievalHit,
    RetrievalResponse,
    assemble_citation,
    build_filter,
    create_retriever,
    encode_query,
    fuse_rrf,
    preprocess_query,
    verify_release_and_provenance,
)
from src.step1_ingest.path_b_rag.vector_store import _terms, bm25

ROOT = Path(os.environ.get("RAG_TRIAL_ROOT", "E:/trial_ad209/recheck"))
BASE = ROOT / "v2"
M3_ROOT = ROOT / "m3"

TUNNEL = "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14"
STANDARD = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"
REPORT = "7b181bb83664b2ca2617b1965267092e725b087881022718d5fa90f881370ec9"


def _dedupe_chunks_by_id(chunks: Sequence[RagChunk]) -> list[RagChunk]:
    """Deduplicate RagChunks stably by chunk_id without hashing nested Evidence."""
    seen: dict[str, RagChunk] = {}
    for chunk in chunks:
        seen.setdefault(chunk.chunk_id, chunk)
    return list(seen.values())


def _prepare_live_sample(
    base: Path,
) -> tuple[
    RagChunk,
    list[RagChunk],
    tuple[list[RagChunk], list[RagChunk], list[RagChunk]],
    dict[str, str],
]:
    """Prepare the real 3-doc V2 pass sample shared by offline regression and R5_LIVE=1."""
    packer = SectionChunker()
    std_chunks = ReleaseGuard.load_verified_document(
        base / "m6" / STANDARD,
        base / "m7" / STANDARD / "quality_report.json",
        chunker=packer,
    )
    tunnel_chunks = ReleaseGuard.load_verified_document(
        base / "m6" / TUNNEL,
        base / "m7" / TUNNEL / "quality_report.json",
        chunker=packer,
    )
    report_chunks = ReleaseGuard.load_verified_document(
        base / "m6" / REPORT,
        base / "m7" / REPORT / "quality_report.json",
        chunker=packer,
    )

    gb3766 = next(c for c in std_chunks if "GB/T 3766—2001" in c.text)
    overlap_pair = [c for c in tunnel_chunks if "涨壳式锚杆" in c.text]
    selected_std = [gb3766]
    selected_tunnel = _dedupe_chunks_by_id(overlap_pair)
    selected_report = [report_chunks[0]]
    allowed_reports = {
        STANDARD: std_chunks[0].report_digest,
        TUNNEL: tunnel_chunks[0].report_digest,
        REPORT: report_chunks[0].report_digest,
    }
    return (
        gb3766,
        overlap_pair,
        (selected_std, selected_tunnel, selected_report),
        allowed_reports,
    )


class _OfflineFeatureEmbedder:
    """Deterministic 1024-dim unit-norm encoder for offline testing on real V2 chunks.

    Encodes real chunk texts and queries into 1024-dim L2-normalized feature-hashed
    vectors (same contract/dimension/norm invariants as R3 BAAI/bge-m3) without
    contacting external services.
    """

    dimension = 1024
    model = f"BAAI/bge-m3@{DEFAULT_230_REVISION}"

    def __init__(self) -> None:
        self.calls = 0
        self._cache: dict[str, tuple[float, ...]] = {}

    def _encode_one(self, text: str) -> tuple[float, ...]:
        if text in self._cache:
            return self._cache[text]
        terms, exact_ids = _terms(text)
        vec = [0.0] * self.dimension
        for token, count in terms.items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            slot = int.from_bytes(digest[:4], "little") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[slot] += sign * (1.0 + math.log(count))
        for std_id in exact_ids:
            digest = hashlib.blake2b(f"STD:{std_id}".encode(), digest_size=8).digest()
            slot = int.from_bytes(digest[:4], "little") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[slot] += sign * 3.0
        norm = math.hypot(*vec)
        if not norm:
            vec[0] = 1.0
            norm = 1.0
        unit = tuple(v / norm for v in vec)
        self._cache[text] = unit
        return unit

    def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
            raise TypeError("Expected sequence of strings")
        self.calls += 1
        return [self._encode_one(t) for t in texts]


class _OfflineDualBranchIndex:
    """In-memory dual-branch index mirroring R4 HybridIndex filter and scoring semantics.

    Applies the exact same filter predicate to both cosine dense scoring and R4 bm25()
    over verified real V2 pass chunks.
    """

    def __init__(self) -> None:
        self._rows: dict[str, tuple[RagChunk, tuple[float, ...]]] = {}
        self.last_dense_candidate_ids: set[str] = set()
        self.last_bm25_candidate_ids: set[str] = set()

    def upsert(
        self, chunks: Sequence[RagChunk], vectors: Sequence[Sequence[float]]
    ) -> None:
        if not chunks or len(chunks) != len(vectors):
            raise ValueError("Aligned chunks and vectors required")
        for chunk, vector in zip(chunks, vectors, strict=True):
            validated = RagChunk.model_validate_json(chunk.model_dump_json())
            if validated.cleaner_mode != "v2" or validated.decision != "pass":
                raise PermissionError("Only V2 pass chunks allowed")
            self._rows[validated.chunk_id] = (
                validated,
                tuple(float(v) for v in vector),
            )

    def _select(
        self,
        *,
        document_sha256: str | None = None,
        report_digest: str | None = None,
        predicate: Callable[[RagChunk], bool] | None = None,
    ) -> list[tuple[RagChunk, tuple[float, ...]]]:
        selected: list[tuple[RagChunk, tuple[float, ...]]] = []
        for chunk, vec in self._rows.values():
            if document_sha256 is not None and chunk.document_sha256 != document_sha256:
                continue
            if report_digest is not None and chunk.report_digest != report_digest:
                continue
            if predicate is not None and not predicate(chunk):
                continue
            selected.append((chunk, vec))
        return selected

    def search_lexical(
        self,
        query: str,
        *,
        limit: int = 30,
        document_sha256: str | None = None,
        report_digest: str | None = None,
        predicate: Callable[[RagChunk], bool] | None = None,
    ) -> list[Hit]:
        selected = self._select(
            document_sha256=document_sha256,
            report_digest=report_digest,
            predicate=predicate,
        )
        self.last_bm25_candidate_ids = {c.chunk_id for c, _ in selected}
        if not selected:
            return []
        return bm25(query, [c for c, _ in selected], limit=limit)

    def search_branches(
        self,
        query: str,
        vector: Sequence[float],
        *,
        limit: int = 30,
        document_sha256: str | None = None,
        report_digest: str | None = None,
        predicate: Callable[[RagChunk], bool] | None = None,
    ) -> tuple[list[Hit], list[Hit]]:
        selected = self._select(
            document_sha256=document_sha256,
            report_digest=report_digest,
            predicate=predicate,
        )
        candidate_ids = {c.chunk_id for c, _ in selected}
        self.last_dense_candidate_ids = candidate_ids
        self.last_bm25_candidate_ids = candidate_ids
        if not selected:
            return [], []
        dense_hits = [
            Hit(
                chunk=chunk,
                score=math.fsum(a * b for a, b in zip(vec, vector, strict=True)),
            )
            for chunk, vec in selected
        ]
        dense_hits.sort(key=lambda h: (-h.score, h.chunk.chunk_id))
        lexical_hits = bm25(query, [c for c, _ in selected], limit=limit)
        return dense_hits[:limit], lexical_hits

    def search(
        self, query: str, vector: Sequence[float], *, limit: int
    ) -> Sequence[Hit]:
        dense, lexical = self.search_branches(query, vector, limit=max(30, limit))
        fused = fuse_rrf(dense, lexical, mode="hybrid")
        return [Hit(chunk=c.chunk, score=c.score) for c in fused[:limit]]


class ConfigurationAndPreprocessing(unittest.TestCase):
    def test_r51_query_normalization_and_feature_extraction(self):
        # Full-width characters, control chars, Unicode dash
        q_std = preprocess_query("\x00\u200b　ＧＢ／Ｔ　３７６６—２００１\t安全要求\n")
        self.assertEqual(q_std.normalized, "GB/T 3766—2001 安全要求")
        self.assertEqual(q_std.lexical, "GB/T 3766-2001 安全要求")
        self.assertEqual(q_std.features.standard_ids, ("GB/T3766:2001",))
        self.assertEqual(q_std.features.raw_standard_mentions, ("GB/T 3766-2001",))
        self.assertTrue(q_std.features.has_exact_identifier)
        self.assertEqual(q_std.features.clause_numbers, ())

        # Clause number + formula/unit hint (must not confuse standard digits or units)
        q_clause = preprocess_query(
            "第 5.2.4 条 司机室温度 15℃~31℃ 振动加速度 ≤ 1.25 m/s²，5.11.1 照度不应低于 $100 \\, lx$"
        )
        self.assertEqual(q_clause.features.clause_numbers, ("5.2.4", "5.11.1"))
        self.assertTrue(q_clause.features.has_formula_hint)
        self.assertIn("≤", q_clause.features.formula_hints)
        self.assertIn("°C", q_clause.features.formula_hints)
        self.assertIn("m/s2", q_clause.features.formula_hints)

        # Standard with dotted number must NOT leak into clause_numbers
        q_dotted_std = preprocess_query("GB 3836.1-2000 爆炸性气体环境用电气设备")
        self.assertEqual(q_dotted_std.features.standard_ids, ("GB3836.1:2000",))
        self.assertEqual(q_dotted_std.features.clause_numbers, ())

        # Empty / control-only queries rejected
        for bad in ("", "   ", "\x00\t\n\u200b　"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                preprocess_query(bad)
        with self.assertRaises(TypeError):
            preprocess_query(123)  # type: ignore[arg-type]

    def test_r51_filter_validation_and_encode_query_guards(self):
        with self.assertRaises(ValueError):
            build_filter(page_start=5, page_end=3)
        with self.assertRaises(ValueError):
            build_filter(physical_page=2, page_start=1)
        with self.assertRaises(ValueError):
            build_filter(document_sha256=TUNNEL, document_sha256s=[STANDARD])
        with self.assertRaises(ValueError):
            build_filter(roles=[])

        class _BadDimEmbedder:
            dimension = 1024

            def embed(self, texts: Sequence[str]):
                return [[1.0, 0.0]]

        class _BadNormEmbedder:
            dimension = 4

            def embed(self, texts: Sequence[str]):
                return [[2.0, 0.0, 0.0, 0.0]]

        with self.assertRaisesRegex(ValueError, "1024"):
            encode_query("矿用炮孔钻机", _BadDimEmbedder())  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "unit-normalized"):
            encode_query("矿用炮孔钻机", _BadNormEmbedder())  # type: ignore[arg-type]

    def test_r54_on_230_requires_keys_and_valid_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_tei = os.environ.pop("TEI_API_KEY", None)
            old_qdrant = os.environ.pop("QDRANT_API_KEY", None)
            try:
                with self.assertRaisesRegex(ValueError, "TEI_API_KEY"):
                    HybridRetriever.on_230(
                        Path(tmp) / "idx.db",
                        collection="rag_r5_test_config",
                    )
            finally:
                if old_tei is not None:
                    os.environ["TEI_API_KEY"] = old_tei
                if old_qdrant is not None:
                    os.environ["QDRANT_API_KEY"] = old_qdrant


@unittest.skipUnless(
    (ROOT / "plan.json").is_file() and BASE.is_dir() and M3_ROOT.is_dir(),
    "Requires real V2 trial archives under E:/trial_ad209/recheck",
)
class RealRetrieverAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan_keys = json.loads((ROOT / "plan.json").read_bytes())
        cls.packer = SectionChunker()
        cls.pass_keys = [TUNNEL, STANDARD, REPORT]
        cls.chunks_by_doc: dict[str, tuple[RagChunk, ...]] = {}
        cls.baseline_by_doc: dict[str, tuple[RagChunk, ...]] = {}
        cls.allowed_reports: dict[str, str] = {}
        cls.all_chunks: list[RagChunk] = []

        for key in cls.pass_keys:
            m6_dir = BASE / "m6" / key
            m7_report = BASE / "m7" / key / "quality_report.json"
            baseline = load_chunks(m6_dir, m7_report)
            packed = ReleaseGuard.load_verified_document(
                m6_dir, m7_report, chunker=cls.packer
            )
            cls.baseline_by_doc[key] = baseline
            cls.chunks_by_doc[key] = packed
            cls.allowed_reports[key] = packed[0].report_digest
            cls.all_chunks.extend(packed)

        cls.embedder = _OfflineFeatureEmbedder()
        cls.index = _OfflineDualBranchIndex()
        for key in cls.pass_keys:
            doc_chunks = cls.chunks_by_doc[key]
            vectors = cls.embedder.embed([c.embed_text for c in doc_chunks])
            cls.index.upsert(doc_chunks, vectors)

        cls.retriever = create_retriever(
            index=cls.index,
            embedder=cls.embedder,
            m3_root=M3_ROOT,
            allowed_reports=cls.allowed_reports,
        )

    def test_01_corpus_baseline_counts_match_real_v2_archive(self):
        self.assertEqual(len(self.plan_keys), 12)
        self.assertEqual(
            [len(self.baseline_by_doc[k]) for k in self.pass_keys], [35, 114, 7]
        )
        self.assertEqual(
            [len(self.chunks_by_doc[k]) for k in self.pass_keys], [13, 49, 5]
        )
        self.assertEqual(len(self.all_chunks), 67)
        self.assertEqual(len({c.chunk_id for c in self.all_chunks}), 67)

        # Verify distinct unit/source/bbox/formula/overlap counts across the 3 pass docs
        all_units = {u.id: u for c in self.all_chunks for u in c.units}
        self.assertEqual(len(all_units), 156)
        unit_occurrences = Counter(u.id for c in self.all_chunks for u in c.units)
        overlap_ids = [uid for uid, cnt in unit_occurrences.items() if cnt > 1]
        self.assertEqual(len(overlap_ids), 1)
        all_sources = [s for u in all_units.values() for s in u.sources]
        self.assertEqual(len(all_sources), 304)
        self.assertEqual(sum(s.evidence.bbox is not None for s in all_sources), 304)
        self.assertEqual(sum(len(s.formulas) for s in all_sources), 37)

    def test_02_dual_branch_rrf_standard_ids_and_natural_language_queries(self):
        # Conforms to R1 contracts.Retriever protocol
        retriever_proto: Retriever = self.retriever
        proto_hits = retriever_proto.retrieve("GB/T 3766-2001", limit=5)
        self.assertTrue(proto_hits)
        self.assertTrue(
            all(isinstance(h, Hit) and isinstance(h, RetrievalHit) for h in proto_hits)
        )
        self.assertIn("GB/T 3766—2001", proto_hits[0].chunk.text)

        # Immutable Pydantic output models
        with self.assertRaises(ValidationError):
            proto_hits[0].score = 0.0  # type: ignore[misc]

        # Standard identifier queries (including full-width / hyphen variants)
        for query, expected_literal in [
            ("ＧＢ／Ｔ　３７６６—２００１", "GB/T 3766—2001"),
            ("GB 3836.1-2000", "GB 3836.1—2000"),
            ("IEC 60079-0:1998", "IEC 60079-0:1998"),
            ("ISO 4413:1998", "ISO 4413:1998"),
        ]:
            with self.subTest(query=query):
                resp = self.retriever.search(query, limit=5)
                self.assertIsInstance(resp, RetrievalResponse)
                self.assertTrue(resp.verified_release)
                top = resp.hits[0]
                self.assertIn(expected_literal, top.chunk.text)
                self.assertTrue(top.trace.exact_identifier_match)
                self.assertAlmostEqual(top.trace.exact_boost, 2.0 / 61.0)
                self.assertEqual(top.trace.matched_branches, ("dense", "bm25"))
                expected_rrf = (
                    1.0 / (60 + top.trace.dense_rank)
                    + 1.0 / (60 + top.trace.bm25_rank)
                    + top.trace.exact_boost
                )
                self.assertAlmostEqual(top.trace.rrf_score, expected_rrf, places=12)
                self.assertTrue(top.citation.middle_json_verified)

        # Natural-language domain queries spanning all 3 real pass documents
        nl_cases = [
            (
                "N-J工程引水隧洞砂岩涌水洞段采用什么锚杆支护与排水减压？",
                TUNNEL,
                "涨壳式锚杆",
            ),
            ("引水隧洞超长线路独头掘进通风风速与风机配置", TUNNEL, "通风"),
            ("AVH160 风机配置与通风管直径参数表", TUNNEL, "AVH"),
            ("井下或隧道中作业的钻机照明装置照度不应低于多少？", STANDARD, "100"),
            ("司机室空调装置采暖降温温度范围要求", STANDARD, "司机室"),
            (
                "高峰山矿区石灰岩矿爆破事故违规使用手机微信群沟通联络",
                REPORT,
                "舜拓公司",
            ),
        ]
        for query, expected_doc, expected_substr in nl_cases:
            with self.subTest(query=query):
                resp = self.retriever.search(query, limit=5)
                self.assertTrue(resp.hits)
                self.assertEqual(resp.hits[0].chunk.document_sha256, expected_doc)
                self.assertIn(expected_substr, resp.hits[0].chunk.text)
                self.assertTrue(resp.hits[0].citation.middle_json_verified)

    def test_03_diagnostic_modes_and_custom_rrf_weights(self):
        query = "矿用炮孔钻机在井下或隧道中作业的照明照度要求"

        hybrid_resp = self.retriever.search(query, limit=5, mode="hybrid")
        dense_resp = self.retriever.search(query, limit=5, mode="dense")
        bm25_resp = self.retriever.search(query, limit=5, mode="bm25")

        self.assertTrue(hybrid_resp.hits and dense_resp.hits and bm25_resp.hits)
        for hit in dense_resp.hits:
            self.assertEqual(hit.trace.matched_branches, ("dense",))
            self.assertIsNotNone(hit.trace.dense_rank)
            self.assertIsNotNone(hit.trace.dense_score)
            self.assertIsNone(hit.trace.bm25_rank)
            self.assertIsNone(hit.trace.bm25_score)
            self.assertEqual(hit.trace.exact_boost, 0.0)
        for hit in bm25_resp.hits:
            self.assertEqual(hit.trace.matched_branches, ("bm25",))
            self.assertIsNone(hit.trace.dense_rank)
            self.assertIsNone(hit.trace.dense_score)
            self.assertIsNotNone(hit.trace.bm25_rank)
            self.assertIsNotNone(hit.trace.bm25_score)

        # BM25-only mode works even without an embedder
        bm25_only_retriever = HybridRetriever(
            index=self.index, embedder=None, m3_root=M3_ROOT
        )
        bm25_no_emb = bm25_only_retriever.search(query, limit=5, mode="bm25")
        self.assertEqual(
            [h.chunk.chunk_id for h in bm25_no_emb.hits],
            [h.chunk.chunk_id for h in bm25_resp.hits],
        )
        with self.assertRaisesRegex(ValueError, "Embedder is required"):
            bm25_only_retriever.search(query, limit=5, mode="hybrid")

        # Configurable rrf_k and branch weights
        custom_cfg = FusionConfig(
            rrf_k=20, prefetch_k=40, dense_weight=0.7, bm25_weight=1.3
        )
        custom_resp = self.retriever.search(query, limit=5, config=custom_cfg)
        top = custom_resp.hits[0]
        self.assertEqual(top.trace.rrf_k, 20)
        self.assertEqual(top.trace.dense_weight, 0.7)
        self.assertEqual(top.trace.bm25_weight, 1.3)
        expected = 0.0
        if top.trace.dense_rank is not None:
            expected += 0.7 / (20 + top.trace.dense_rank)
        if top.trace.bm25_rank is not None:
            expected += 1.3 / (20 + top.trace.bm25_rank)
        self.assertAlmostEqual(top.trace.rrf_score, expected, places=12)

    def test_04_real_r2_overlap_units_deduplication_and_merging(self):
        # Identify all real overlap units produced by SectionChunker on the 3 pass docs
        unit_to_chunks: dict[str, list[RagChunk]] = {}
        for chunk in self.all_chunks:
            for unit in chunk.units:
                unit_to_chunks.setdefault(unit.id, []).append(chunk)
        real_overlaps = {
            uid: chunks for uid, chunks in unit_to_chunks.items() if len(chunks) > 1
        }
        self.assertEqual(len(real_overlaps), 1)

        # Query directly using the real text of each of the overlap units
        for uid, sibling_chunks in real_overlaps.items():
            self.assertEqual(len(sibling_chunks), 2)
            overlap_unit = next(u for u in sibling_chunks[0].units if u.id == uid)
            sibling_ids = {c.chunk_id for c in sibling_chunks}

            with self.subTest(
                doc=sibling_chunks[0].document_sha256[:8],
                order=overlap_unit.order,
            ):
                # Strategy: none -> both overlapping sibling chunks appear in Top-5
                raw_resp = self.retriever.search(
                    overlap_unit.text, limit=5, dedupe_strategy="none"
                )
                raw_top_ids = {h.chunk.chunk_id for h in raw_resp.hits}
                self.assertTrue(
                    sibling_ids.issubset(raw_top_ids),
                    f"Expected both overlapping siblings in raw Top-5 for order={overlap_unit.order}",
                )
                self.assertEqual(raw_resp.deduplicated_count, 0)

                # Strategy: mark_only -> both remain, annotated with shared unit_id & sibling_chunk_ids
                marked_resp = self.retriever.search(
                    overlap_unit.text, limit=5, dedupe_strategy="mark_only"
                )
                marked_siblings = [
                    h for h in marked_resp.hits if h.chunk.chunk_id in sibling_ids
                ]
                self.assertEqual(len(marked_siblings), 2)
                for h in marked_siblings:
                    self.assertIn(uid, h.overlap.overlap_unit_ids)
                    self.assertEqual(h.overlap.merged_chunk_ids, ())
                    self.assertTrue(
                        any(sid in sibling_ids for sid in h.overlap.sibling_chunk_ids)
                    )

                # Strategy: merge_overlap (default) -> only primary chunk kept, sibling merged, zero duplicate unit_ids
                merged_resp = self.retriever.search(
                    overlap_unit.text, limit=5, dedupe_strategy="merge_overlap"
                )
                kept_siblings = [
                    h for h in merged_resp.hits if h.chunk.chunk_id in sibling_ids
                ]
                self.assertEqual(len(kept_siblings), 1)
                primary = kept_siblings[0]
                suppressed_id = next(iter(sibling_ids - {primary.chunk.chunk_id}))
                self.assertIn(uid, primary.overlap.overlap_unit_ids)
                self.assertIn(suppressed_id, primary.overlap.merged_chunk_ids)
                self.assertGreaterEqual(merged_resp.deduplicated_count, 1)

                returned_unit_ids = [
                    u.id for h in merged_resp.hits for u in h.chunk.units
                ]
                self.assertEqual(
                    len(returned_unit_ids),
                    len(set(returned_unit_ids)),
                    "No unit_id may repeat across merge_overlap Top-K results",
                )

    def test_05_structured_filter_parity_between_dense_and_bm25(self):
        # 1. Single document_sha256 filter
        flt_doc = build_filter(document_sha256=TUNNEL)
        resp_doc = self.retriever.search(
            "引水隧洞支护与通风", limit=10, filters=flt_doc
        )
        self.assertTrue(resp_doc.hits)
        self.assertEqual(
            self.index.last_dense_candidate_ids, self.index.last_bm25_candidate_ids
        )
        self.assertEqual(len(self.index.last_dense_candidate_ids), 13)
        self.assertTrue(all(h.chunk.document_sha256 == TUNNEL for h in resp_doc.hits))

        # 2. Exact section filter & section_path_prefix filter
        prefix = ("/pages/0/blocks/4", "/pages/1/blocks/21")
        flt_prefix = build_filter(document_sha256=TUNNEL, section_path_prefix=prefix)
        resp_prefix = self.retriever.search("锚杆支护", limit=10, filters=flt_prefix)
        self.assertTrue(resp_prefix.hits)
        self.assertEqual(
            self.index.last_dense_candidate_ids, self.index.last_bm25_candidate_ids
        )
        for hit in resp_prefix.hits:
            self.assertTrue(
                all(u.section_path[: len(prefix)] == prefix for u in hit.chunk.units)
            )

        exact_section = "/pages/2/blocks/6"
        flt_sec = build_filter(document_sha256=TUNNEL, section=exact_section)
        resp_sec = self.retriever.search("涨壳式锚杆", limit=10, filters=flt_sec)
        self.assertTrue(resp_sec.hits)
        self.assertTrue(
            all(
                any(u.section == exact_section for u in h.chunk.units)
                for h in resp_sec.hits
            )
        )

        # 3. Role filter (tables across the 3 pass docs: exactly 4 table units -> 4 chunks)
        flt_table = build_filter(role="table")
        resp_table = self.retriever.search(
            "风速 通风管 钻机", limit=10, filters=flt_table
        )
        self.assertEqual(len(self.index.last_dense_candidate_ids), 4)
        self.assertEqual(
            self.index.last_dense_candidate_ids, self.index.last_bm25_candidate_ids
        )
        self.assertEqual(len(resp_table.hits), 4)
        for hit in resp_table.hits:
            self.assertTrue(any(u.role == "table" for u in hit.chunk.units))

        # 4. Physical page range filter (Standard doc physical pages 4..5 includes multipage table!)
        flt_pages = build_filter(document_sha256=STANDARD, page_start=4, page_end=5)
        resp_pages = self.retriever.search(
            "矿用炮孔钻机 术语", limit=20, filters=flt_pages
        )
        self.assertTrue(resp_pages.hits)
        self.assertEqual(
            self.index.last_dense_candidate_ids, self.index.last_bm25_candidate_ids
        )
        for hit in resp_pages.hits:
            self.assertTrue(any(4 <= p <= 5 for p in hit.citation.physical_pages))

        # 5. Combined filter returning empty safely
        flt_empty = build_filter(document_sha256=REPORT, role="table")
        resp_empty = self.retriever.search("爆破事故", limit=5, filters=flt_empty)
        self.assertEqual(resp_empty.hits, ())
        self.assertEqual(self.index.last_dense_candidate_ids, set())
        self.assertEqual(self.index.last_bm25_candidate_ids, set())

        # Verify Qdrant filter descriptor structure
        spec = flt_pages.to_qdrant_filter_spec()
        self.assertEqual(spec["physical_page_range"], [4, 5])
        self.assertIn(
            {"key": "document_sha256", "match": {"value": STANDARD}},
            spec["qdrant_must"],
        )

    def test_06_exhaustive_middle_json_provenance_verification_across_all_67_chunks(
        self,
    ):
        cache = MiddleJsonArchiveCache(M3_ROOT)
        seen_units: set[str] = set()
        seen_source_keys: set[tuple[str, str, str]] = set()
        verified_bbox_count = 0
        verified_formula_count = 0
        verified_image_sources: set[str] = set()

        # Load ground-truth middle_json.json and m6 semantic_units.json directly
        raw_middle = {
            key: json.loads((M3_ROOT / key / "raw" / "middle_json.json").read_bytes())
            for key in self.pass_keys
        }
        raw_m6_units = {
            key: {
                u["id"]: u
                for u in json.loads(
                    (BASE / "m6" / key / "semantic_units.json").read_bytes()
                )["units"]
            }
            for key in self.pass_keys
        }

        for chunk in self.all_chunks:
            citation = assemble_citation(chunk, archive_cache=cache)
            verify_release_and_provenance(
                chunk,
                citation,
                allowed_reports=self.allowed_reports,
                archive_cache=cache,
            )
            self.assertTrue(citation.middle_json_verified)
            self.assertEqual(citation.document_sha256, chunk.document_sha256)
            self.assertEqual(citation.cleaner_mode, "v2")
            self.assertEqual(
                citation.report_digest, self.allowed_reports[chunk.document_sha256]
            )

            pages = raw_middle[chunk.document_sha256]["pages"]
            m6_lookup = raw_m6_units[chunk.document_sha256]

            for u_cit in citation.units:
                raw_u = m6_lookup[u_cit.unit_id]
                self.assertEqual(u_cit.order, raw_u["order"])
                self.assertEqual(u_cit.role, raw_u["role"])
                self.assertEqual(u_cit.section, raw_u["section"])
                self.assertEqual(list(u_cit.section_path), raw_u["section_path"])
                self.assertEqual(u_cit.number, raw_u["number"])
                self.assertEqual(u_cit.text, raw_u["text"])
                self.assertEqual(u_cit.source_text, raw_u["source_text"])

                is_new_unit = u_cit.unit_id not in seen_units
                seen_units.add(u_cit.unit_id)

                for s_cit, raw_s in zip(u_cit.sources, raw_u["sources"], strict=True):
                    self.assertEqual(s_cit.block, raw_s["block"])
                    self.assertEqual(s_cit.physical_page, raw_s["physical_page"])
                    self.assertEqual(s_cit.printed, raw_s["printed"])
                    self.assertEqual(s_cit.image_source, raw_s["image_source"])
                    self.assertEqual(
                        list(s_cit.latex_formulas),
                        [f["content"] for f in raw_s["formulas"]],
                    )
                    # Direct cross-check against middle_json.json block pointer & bbox
                    raw_block = pages[s_cit.page_idx]["blocks"][s_cit.block_idx]
                    for a, b in zip(raw_block["bbox"], s_cit.bbox, strict=True):
                        self.assertAlmostEqual(a, b, places=6)

                    if is_new_unit:
                        seen_source_keys.add(
                            (chunk.document_sha256, u_cit.unit_id, s_cit.block)
                        )
                        verified_bbox_count += 1
                        verified_formula_count += len(s_cit.formulas)
                        if s_cit.image_source:
                            verified_image_sources.add(s_cit.image_source)

        self.assertEqual(len(seen_units), 156)
        self.assertEqual(verified_bbox_count, 304)
        self.assertEqual(verified_formula_count, 37)
        self.assertEqual(len(verified_image_sources), 5)

    def test_07_review_and_block_documents_cannot_enter_retrieval_chain(self):
        decisions = Counter()
        review_packets = []

        for key in self.plan_keys:
            m6_dir = BASE / "m6" / key
            m7_report = BASE / "m7" / key / "quality_report.json"
            decision = json.loads(m7_report.read_bytes())["gate"]["purposes"]["rag"][
                "decision"
            ]
            decisions[decision] += 1

            if decision == "pass":
                loaded = ReleaseGuard.load_verified_document(
                    m6_dir, m7_report, chunker=self.packer
                )
                self.assertTrue(loaded)
            elif decision == "review":
                with self.assertRaises(PermissionError):
                    ReleaseGuard.load_verified_document(
                        m6_dir, m7_report, chunker=self.packer
                    )
                packet = load_review(m6_dir, m7_report)
                review_packets.append(packet)
                # ReviewPacket must never be accepted by provenance assembler or release guard
                with self.assertRaises((PermissionError, TypeError)):
                    assemble_citation(packet)  # type: ignore[arg-type]
                with self.assertRaises(PermissionError):
                    verify_release_and_provenance(packet, None)  # type: ignore[arg-type]
            else:
                self.assertEqual(decision, "block")
                with self.assertRaises(ValueError):
                    ReleaseGuard.load_verified_document(
                        m6_dir, m7_report, chunker=self.packer
                    )

        self.assertEqual(decisions, Counter({"pass": 3, "review": 5, "block": 4}))
        self.assertEqual(len(review_packets), 5)

        # Output guard must reject unauthorized/revoked report_digest
        revoked_retriever = HybridRetriever(
            index=self.index,
            embedder=self.embedder,
            m3_root=M3_ROOT,
            allowed_reports={TUNNEL: self.allowed_reports[TUNNEL]},
        )
        with self.assertRaises(PermissionError):
            revoked_retriever.search("GB/T 3766-2001", limit=3)

        # Output guard must reject a misbehaving index that leaks unfiltered hits
        class _LeakyIndex(_OfflineDualBranchIndex):
            def search_branches(
                self,
                query: str,
                vector: Sequence[float],
                *,
                limit: int = 30,
                document_sha256: str | None = None,
                report_digest: str | None = None,
                predicate: Callable[[RagChunk], bool] | None = None,
            ):
                # Deliberately ignores filter predicate
                return super().search_branches(query, vector, limit=limit)

        leaky = _LeakyIndex()
        for key in self.pass_keys:
            doc_chunks = self.chunks_by_doc[key]
            leaky.upsert(
                doc_chunks, self.embedder.embed([c.embed_text for c in doc_chunks])
            )
        guarded = HybridRetriever(index=leaky, embedder=self.embedder, m3_root=M3_ROOT)
        with self.assertRaisesRegex(ValueError, "RetrievalFilter"):
            guarded.search(
                "GB/T 3766-2001",
                limit=3,
                filters=build_filter(document_sha256=REPORT),
            )

    def test_08_live_sample_preparation_and_assertions_offline(self):
        gb3766, overlap_pair, doc_groups, allowed_reports = _prepare_live_sample(BASE)
        selected_std, selected_tunnel, selected_report = doc_groups

        self.assertEqual(len(overlap_pair), 2)
        self.assertEqual(
            [len(selected_std), len(selected_tunnel), len(selected_report)], [1, 2, 1]
        )
        self.assertEqual(
            [c.chunk_id for c in selected_tunnel],
            [c.chunk_id for c in overlap_pair],
        )
        # Confirm order-preserving dedupe by chunk_id on reversed duplicates
        reversed_deduped = _dedupe_chunks_by_id(
            [overlap_pair[1], overlap_pair[0], overlap_pair[0], overlap_pair[1]]
        )
        self.assertEqual(
            [c.chunk_id for c in reversed_deduped],
            [overlap_pair[1].chunk_id, overlap_pair[0].chunk_id],
        )

        # Replay the exact 4-chunk live sample assertions offline against real V2 archives
        live_embedder = _OfflineFeatureEmbedder()
        live_index = _OfflineDualBranchIndex()
        for doc_chunks in doc_groups:
            live_index.upsert(
                doc_chunks, live_embedder.embed([c.embed_text for c in doc_chunks])
            )
        live_retriever = create_retriever(
            index=live_index,
            embedder=live_embedder,
            m3_root=M3_ROOT,
            allowed_reports=allowed_reports,
        )

        resp_std = live_retriever.search("ＧＢ／Ｔ　３７６６—２００１", limit=3)
        self.assertTrue(resp_std.verified_release)
        self.assertEqual(resp_std.hits[0].chunk.chunk_id, gb3766.chunk_id)
        self.assertTrue(resp_std.hits[0].trace.exact_identifier_match)
        self.assertTrue(resp_std.hits[0].citation.middle_json_verified)

        resp_overlap = live_retriever.search(
            "砂岩涌水洞段 涨壳式锚杆",
            limit=5,
            dedupe_strategy="merge_overlap",
        )
        overlap_ids = {c.chunk_id for c in overlap_pair}
        kept_overlap = [h for h in resp_overlap.hits if h.chunk.chunk_id in overlap_ids]
        self.assertEqual(len(kept_overlap), 1)
        self.assertTrue(kept_overlap[0].overlap.merged_chunk_ids)

        resp_filtered = live_retriever.search(
            "爆破事故",
            limit=3,
            filters=build_filter(document_sha256=REPORT, physical_page=1),
        )
        self.assertEqual(len(resp_filtered.hits), 1)
        self.assertEqual(
            resp_filtered.hits[0].chunk.chunk_id, selected_report[0].chunk_id
        )

        resp_dense = live_retriever.search("矿用炮孔钻机", limit=2, mode="dense")
        resp_bm25 = live_retriever.search("矿用炮孔钻机", limit=2, mode="bm25")
        self.assertEqual(resp_dense.hits[0].trace.matched_branches, ("dense",))
        self.assertEqual(resp_bm25.hits[0].trace.matched_branches, ("bm25",))


@unittest.skipUnless(
    os.getenv("R5_LIVE") == "1"
    and bool(os.getenv("TEI_API_KEY"))
    and bool(os.getenv("QDRANT_API_KEY")),
    "Requires R5_LIVE=1 with TEI_API_KEY and QDRANT_API_KEY injected via environment",
)
class Live230Integration(unittest.TestCase):
    def test_230_end_to_end_hybrid_retrieval_and_provenance(self):
        if not (BASE.is_dir() and M3_ROOT.is_dir()):
            self.skipTest(
                "Requires real V2 trial archives under E:/trial_ad209/recheck"
            )

        gb3766, overlap_pair, doc_groups, allowed_reports = _prepare_live_sample(BASE)
        selected_std, selected_tunnel, selected_report = doc_groups
        self.assertEqual(len(overlap_pair), 2)
        self.assertEqual(
            [len(selected_std), len(selected_tunnel), len(selected_report)], [1, 2, 1]
        )

        collection = f"rag_r5_test_{uuid.uuid4().hex}"

        with tempfile.TemporaryDirectory() as tmp:
            retriever = HybridRetriever.on_230(
                Path(tmp) / "r5_live.db",
                collection=collection,
                cache_path=Path(tmp) / "tei_cache.db",
                batch_size=2,
                m3_root=M3_ROOT,
                allowed_reports=allowed_reports,
                revision=DEFAULT_230_REVISION,
                local_model_id=DEFAULT_230_LOCAL_MODEL_ID,
            )
            index = retriever.index
            embedder = retriever.embedder
            self.assertIsNotNone(embedder)
            self.assertEqual(embedder.model, f"BAAI/bge-m3@{DEFAULT_230_REVISION}")

            print("R5 live temporary collection:", collection, flush=True)
            self.assertIs(
                index._request(
                    "PUT", body={"vectors": {"size": 1024, "distance": "Cosine"}}
                ),
                True,
            )
            try:
                for doc_chunks in (selected_std, selected_tunnel, selected_report):
                    vecs = embedder.embed([c.embed_text for c in doc_chunks])
                    index.upsert(doc_chunks, vecs)

                # 1. Standard ID hybrid search + middle_json.json provenance verification
                resp_std = retriever.search("ＧＢ／Ｔ　３７６６—２００１", limit=3)
                self.assertTrue(resp_std.verified_release)
                self.assertEqual(resp_std.hits[0].chunk.chunk_id, gb3766.chunk_id)
                self.assertTrue(resp_std.hits[0].trace.exact_identifier_match)
                self.assertTrue(resp_std.hits[0].citation.middle_json_verified)

                # 2. Real overlap unit deduplication on 230
                resp_overlap = retriever.search(
                    "砂岩涌水洞段 涨壳式锚杆",
                    limit=5,
                    dedupe_strategy="merge_overlap",
                )
                overlap_ids = {c.chunk_id for c in overlap_pair}
                kept_overlap = [
                    h for h in resp_overlap.hits if h.chunk.chunk_id in overlap_ids
                ]
                self.assertEqual(len(kept_overlap), 1)
                self.assertTrue(kept_overlap[0].overlap.merged_chunk_ids)

                # 3. Filter parity on 230 Qdrant + BM25
                resp_filtered = retriever.search(
                    "爆破事故",
                    limit=3,
                    filters=build_filter(document_sha256=REPORT, physical_page=1),
                )
                self.assertEqual(len(resp_filtered.hits), 1)
                self.assertEqual(
                    resp_filtered.hits[0].chunk.chunk_id, selected_report[0].chunk_id
                )

                # 4. Diagnostic single-branch modes on 230
                resp_dense = retriever.search("矿用炮孔钻机", limit=2, mode="dense")
                resp_bm25 = retriever.search("矿用炮孔钻机", limit=2, mode="bm25")
                self.assertEqual(resp_dense.hits[0].trace.matched_branches, ("dense",))
                self.assertEqual(resp_bm25.hits[0].trace.matched_branches, ("bm25",))
            finally:
                self.assertIs(index._request("DELETE"), True)
                with self.assertRaises(httpx.HTTPStatusError) as caught:
                    index._request("GET")
                self.assertEqual(caught.exception.response.status_code, 404)
                print("R5 live cleanup confirmed 404:", collection, flush=True)
