"""Offline deterministic R1->R4 integration regression on real V2 trial archives.

Strictly reads only the 12 real PDF V2 archives under E:/trial_ad209/recheck
(148 pages: 3 pass / 156 units -> 67 chunks, 5 review / 294 units, 4 block / 301 units).
No synthetic business text is constructed and no live 230 credentials are accessed.
"""

import hashlib
import inspect
import json
import math
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx

from src.step1_ingest import path_b_rag
from src.step1_ingest.path_b_rag import (
    BASE_URL,
    MODEL,
    QDRANT_230,
    Chunker,
    ChunkStats,
    Embedder,
    Hit,
    HybridIndex,
    HybridIndexProtocol,
    RagChunk,
    Retriever,
    ReviewPacket,
    SectionChunker,
    TEIEmbedder,
    bm25,
    create_embedder,
    load_chunks,
    load_review,
)
from src.step1_ingest.path_b_rag import chunker as chunker_mod
from src.step1_ingest.path_b_rag import contracts as contracts_mod
from src.step1_ingest.path_b_rag import embedder as embedder_mod
from src.step1_ingest.path_b_rag import vector_store as vector_store_mod
from src.step1_ingest.processing.semantic_units import read_units

ROOT = Path(os.environ.get("RAG_TRIAL_ROOT", "E:/trial_ad209/recheck"))
BASE = ROOT / "v2"
OFFLINE_REVISION = "a46a13810c9d7f876fccd8d7017512ebc265d2c1"
ALT_REVISION = "0123456789abcdef0123456789abcdef01234567"
OFFLINE_BEARER = "offline-deterministic-tei-token"
OFFLINE_QDRANT_KEY = "offline-deterministic-qdrant-key"


def _deterministic_vector(text: str, dim: int = 1024) -> list[float]:
    """Deterministic unit-norm 1024-d feature projection derived solely from real text."""
    vec = [0.0] * dim
    chars = list(text)
    features = chars + [text[i : i + 2] for i in range(len(text) - 1)]
    if not features:
        features = [text]
    for feat in features:
        digest = hashlib.sha256(feat.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if digest[4] & 1 else -1.0
        vec[idx] += sign
    norm = math.hypot(*vec)
    if not norm:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


def _deterministic_tokens(text: str) -> list[dict[str, int]]:
    """Deterministic non-truncating token sequence including special tokens."""
    tokens = [{"id": 0}]
    tokens.extend({"id": (ord(ch) % 250000) + 1} for ch in text)
    tokens.append({"id": 2})
    return tokens


class _OfflineTEIService:
    """In-process TEI /info, /tokenize, /v1/embeddings wire-protocol harness."""

    def __init__(self, *, revision: str, bearer: str, max_input_length: int = 8192):
        self.revision = revision
        self.bearer = bearer
        self.max_input_length = max_input_length
        self.info_calls = 0
        self.tokenize_calls = 0
        self.embed_calls = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != f"Bearer {self.bearer}":
            return httpx.Response(401, json={"error": "unauthorized"})
        path = request.url.path
        if request.method == "GET" and path == "/info":
            self.info_calls += 1
            return httpx.Response(
                200,
                json={
                    "model_id": MODEL,
                    "model_sha": self.revision,
                    "auto_truncate": False,
                    "max_input_length": self.max_input_length,
                    "max_client_batch_size": 16,
                },
            )
        if request.method == "POST" and path == "/tokenize":
            self.tokenize_calls += 1
            body = json.loads(request.content.decode("utf-8"))
            if body.get("add_special_tokens") is not True:
                return httpx.Response(400, json={"error": "special tokens required"})
            inputs = body["inputs"]
            return httpx.Response(200, json=[_deterministic_tokens(t) for t in inputs])
        if request.method == "POST" and path == "/v1/embeddings":
            self.embed_calls += 1
            body = json.loads(request.content.decode("utf-8"))
            if body.get("model") != MODEL or body.get("encoding_format") != "float":
                return httpx.Response(400, json={"error": "bad embedding payload"})
            inputs = body["input"]
            counts = [len(_deterministic_tokens(t)) for t in inputs]
            # Deliberately return rows in reverse index order to verify R3 re-ordering.
            data = [
                {"index": idx, "embedding": _deterministic_vector(text)}
                for idx, text in reversed(list(enumerate(inputs)))
            ]
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "data": data,
                    "usage": {"prompt_tokens": sum(counts)},
                },
            )
        return httpx.Response(404, json={"error": f"unknown route {path}"})


class _OfflineQdrantService:
    """In-process Qdrant v1.13.4 collections & points REST protocol harness."""

    def __init__(self, *, api_key: str):
        self.api_key = api_key
        self.collections: dict[str, dict] = {}

    def drop_collection(self, collection: str) -> None:
        self.collections.pop(collection, None)

    def point_count(self, collection: str) -> int:
        col = self.collections.get(collection)
        return len(col["points"]) if col is not None else 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("api-key") != self.api_key:
            return httpx.Response(403, json={"status": "error"})
        parts = [p for p in request.url.path.split("/") if p]
        if len(parts) < 2 or parts[0] != "collections":
            return httpx.Response(404, json={"status": "error"})
        name = parts[1]
        tail = "/".join(parts[2:])

        if not tail:
            if request.method == "GET":
                col = self.collections.get(name)
                if col is None:
                    return httpx.Response(404, json={"status": "error"})
                return httpx.Response(
                    200,
                    json={
                        "status": "ok",
                        "result": {"config": {"params": {"vectors": col["vectors"]}}},
                    },
                )
            if request.method == "PUT":
                body = json.loads(request.content.decode("utf-8"))
                self.collections[name] = {
                    "vectors": body["vectors"],
                    "points": {},
                }
                return httpx.Response(200, json={"status": "ok", "result": True})
            if request.method == "DELETE":
                self.collections.pop(name, None)
                return httpx.Response(200, json={"status": "ok", "result": True})

        col = self.collections.get(name)
        if col is None:
            return httpx.Response(404, json={"status": "error"})

        if request.method == "POST" and tail == "points/delete":
            body = json.loads(request.content.decode("utf-8"))
            must = body["filter"]["must"]
            to_delete = []
            for pid, pt in col["points"].items():
                if all(
                    pt["payload"].get(c["key"]) == c["match"]["value"] for c in must
                ):
                    to_delete.append(pid)
            for pid in to_delete:
                del col["points"][pid]
            return httpx.Response(
                200, json={"status": "ok", "result": {"status": "completed"}}
            )

        if request.method == "PUT" and tail == "points":
            body = json.loads(request.content.decode("utf-8"))
            for pt in body["points"]:
                col["points"][pt["id"]] = {
                    "id": pt["id"],
                    "payload": dict(pt["payload"]),
                    "vector": list(pt["vector"]),
                }
            return httpx.Response(
                200, json={"status": "ok", "result": {"status": "completed"}}
            )

        if request.method == "POST" and tail == "points/query":
            body = json.loads(request.content.decode("utf-8"))
            query = body["query"]
            allowed = set(body["filter"]["must"][0]["has_id"])
            scored = []
            for pid, pt in col["points"].items():
                if pid not in allowed:
                    continue
                score = math.fsum(a * b for a, b in zip(query, pt["vector"]))
                scored.append(
                    {"id": pid, "score": score, "payload": dict(pt["payload"])}
                )
            scored.sort(key=lambda item: (-item["score"], item["id"]))
            return httpx.Response(
                200,
                json={"status": "ok", "result": {"points": scored[: body["limit"]]}},
            )

        return httpx.Response(404, json={"status": "error"})


@contextmanager
def _patch_offline_services(tei: _OfflineTEIService, qdrant: _OfflineQdrantService):
    real_client = httpx.Client

    def router(request: httpx.Request) -> httpx.Response:
        if request.url.port == 8090:
            return tei.handle(request)
        if request.url.port == 6333:
            return qdrant.handle(request)
        return httpx.Response(404, json={"error": f"unexpected host {request.url}"})

    transport = httpx.MockTransport(router)

    def make_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    with patch.object(httpx, "Client", side_effect=make_client):
        yield


def _collect_evidence_counts(chunks: list[RagChunk]) -> tuple[int, int, int]:
    """Deduplicate by M6 unit ID and return (unique_units, bbox_sources, formulas)."""
    units = {}
    for chunk in chunks:
        for unit in chunk.units:
            existing = units.get(unit.id)
            if existing is not None and existing != unit:
                raise AssertionError(f"Mutated unit evidence for {unit.id}")
            units[unit.id] = unit
    sources = [src for unit in units.values() for src in unit.sources]
    with_bbox = sum(src.evidence.bbox is not None for src in sources)
    formulas = sum(len(src.formulas) for src in sources)
    if with_bbox != len(sources):
        raise AssertionError(f"Missing bbox: {with_bbox}/{len(sources)}")
    return len(units), with_bbox, formulas


@unittest.skipUnless(
    (ROOT / "plan.json").is_file(),
    "Requires real V2 trial archives at RAG_TRIAL_ROOT (default E:/trial_ad209/recheck)",
)
class RagR1ToR4IntegrationReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = json.loads((ROOT / "plan.json").read_bytes())

    def test_package_exports_and_contracts(self):
        self.assertIs(path_b_rag.load_chunks, contracts_mod.load_chunks)
        self.assertIs(path_b_rag.load_review, contracts_mod.load_review)
        self.assertIs(path_b_rag.RagChunk, contracts_mod.RagChunk)
        self.assertIs(path_b_rag.ReviewPacket, contracts_mod.ReviewPacket)
        self.assertIs(path_b_rag.Hit, contracts_mod.Hit)
        self.assertIs(path_b_rag.Chunker, contracts_mod.Chunker)
        self.assertIs(path_b_rag.Embedder, contracts_mod.Embedder)
        self.assertIs(path_b_rag.HybridIndexProtocol, contracts_mod.HybridIndex)
        self.assertIs(path_b_rag.Retriever, contracts_mod.Retriever)
        self.assertIs(path_b_rag.SectionChunker, chunker_mod.SectionChunker)
        self.assertIs(path_b_rag.ChunkStats, chunker_mod.ChunkStats)
        self.assertIs(path_b_rag.TEIEmbedder, embedder_mod.TEIEmbedder)
        self.assertIs(path_b_rag.create_embedder, embedder_mod.create_embedder)
        self.assertIs(path_b_rag.HybridIndex, vector_store_mod.HybridIndex)
        self.assertIs(path_b_rag.bm25, vector_store_mod.bm25)

        # Verify concrete classes satisfy R1 protocols & cross-module signatures.
        chunker: Chunker = SectionChunker()
        self.assertTrue(callable(chunker.chunk))
        self.assertTrue(callable(create_embedder))
        inspect.signature(create_embedder).bind()
        self.assertEqual(TEIEmbedder.dimension, 1024)
        self.assertEqual(MODEL, "BAAI/bge-m3")
        self.assertEqual(BASE_URL, "http://10.13.14.230:8090/v1")
        self.assertEqual(QDRANT_230, "http://10.13.14.230:6333")
        self.assertTrue(hasattr(Retriever, "retrieve"))
        self.assertTrue(hasattr(HybridIndexProtocol, "upsert"))
        self.assertTrue(hasattr(HybridIndexProtocol, "search"))

    def test_r1_gate_replay_blocks_review_and_block_documents(self):
        self.assertEqual(len(self.keys), 12)
        self.assertEqual(len(set(self.keys)), 12)

        total_pages = 0
        pass_docs: dict[str, tuple[RagChunk, ...]] = {}
        review_packets: dict[str, ReviewPacket] = {}
        block_scopes: dict[str, int] = {}

        for key in self.keys:
            m6_dir = BASE / "m6" / key
            report = BASE / "m7" / key / "quality_report.json"
            structured = json.loads((m6_dir / "structured.json").read_bytes())
            total_pages += len(structured["pages"])
            rag = json.loads(report.read_bytes())["gate"]["purposes"]["rag"]
            decision = rag["decision"]

            if decision == "pass":
                released = load_chunks(m6_dir, report)
                self.assertEqual(len(released), len(rag["released"]))
                self.assertEqual(len(read_units(m6_dir, report, "rag")), len(released))
                with self.assertRaises(PermissionError):
                    load_review(m6_dir, report)
                pass_docs[key] = released
            elif decision == "review":
                with self.assertRaises(PermissionError):
                    load_chunks(m6_dir, report)
                packet = load_review(m6_dir, report)
                self.assertEqual(len(packet.scope), len(rag["scope"]))
                self.assertEqual(read_units(m6_dir, report, "rag"), [])
                with self.assertRaises(ValueError):
                    RagChunk.model_validate_json(packet.model_dump_json())
                review_packets[key] = packet
            else:
                self.assertEqual(decision, "block")
                with self.assertRaises(ValueError):
                    load_chunks(m6_dir, report)
                with self.assertRaises(ValueError):
                    load_review(m6_dir, report)
                with self.assertRaises(ValueError):
                    read_units(m6_dir, report, "rag")
                block_scopes[key] = len(rag["scope"])

        self.assertEqual(total_pages, 148)
        self.assertEqual(len(pass_docs), 3)
        self.assertEqual(sum(len(v) for v in pass_docs.values()), 156)
        self.assertEqual(len(review_packets), 5)
        self.assertEqual(sum(len(p.scope) for p in review_packets.values()), 294)
        self.assertEqual(len(block_scopes), 4)
        self.assertEqual(sum(block_scopes.values()), 301)

    def test_r1_to_r4_end_to_end_pipeline(self):
        pass_keys = [self.keys[i] for i in (0, 2, 6)]
        review_keys = [self.keys[i] for i in (3, 5, 7, 9, 10)]
        block_keys = [self.keys[i] for i in (1, 4, 8, 11)]

        # R1: Replay-verified loading of the 3 real V2 pass documents (156 units).
        released_by_doc: dict[str, tuple[RagChunk, ...]] = {}
        for key in pass_keys:
            released_by_doc[key] = load_chunks(
                BASE / "m6" / key, BASE / "m7" / key / "quality_report.json"
            )
        self.assertEqual(
            [len(released_by_doc[k]) for k in pass_keys],
            [35, 114, 7],
        )

        # Load real review packets solely to verify R4 rejects them from entering the index.
        review_packets = [
            load_review(BASE / "m6" / k, BASE / "m7" / k / "quality_report.json")
            for k in review_keys
        ]
        self.assertEqual(sum(len(p.scope) for p in review_packets), 294)

        tei = _OfflineTEIService(revision=OFFLINE_REVISION, bearer=OFFLINE_BEARER)
        qdrant = _OfflineQdrantService(api_key=OFFLINE_QDRANT_KEY)
        collection = "rag_v2_offline_integration"

        with tempfile.TemporaryDirectory() as tmp:
            cache_db = Path(tmp) / "bge_cache.sqlite3"
            index_db = Path(tmp) / "hybrid_index.sqlite3"

            encoder: Embedder = TEIEmbedder(
                BASE_URL,
                revision=OFFLINE_REVISION,
                api_key=OFFLINE_BEARER,
                cache_path=cache_db,
                batch_size=16,
                requests_per_second=1000.0,
            )

            with _patch_offline_services(tei, qdrant):
                # R2 + R3 token-budget contract verification.
                budget = encoder.token_budget()
                self.assertEqual(budget, 8192)
                packer = SectionChunker(
                    count_tokens=encoder.count_tokens,
                    max_tokens=budget,
                )

                chunks_by_doc: dict[str, tuple[RagChunk, ...]] = {}
                stats_by_doc: dict[str, ChunkStats] = {}
                for key in pass_keys:
                    baseline = released_by_doc[key]
                    packed = packer.chunk(baseline)
                    stats = packer.audit(baseline, packed)
                    chunks_by_doc[key] = packed
                    stats_by_doc[key] = stats

                # Exact real-corpus R2 metrics: 156 units -> 67 chunks, 1 overlap, 304 bbox, 37 formulas.
                self.assertEqual(
                    [
                        (
                            stats_by_doc[k].covered_units,
                            stats_by_doc[k].chunks,
                            stats_by_doc[k].overlap_units,
                            stats_by_doc[k].with_bbox,
                            stats_by_doc[k].formulas,
                        )
                        for k in pass_keys
                    ],
                    [
                        (35, 13, 1, 44, 18),
                        (114, 49, 0, 252, 19),
                        (7, 5, 0, 8, 0),
                    ],
                )
                all_chunks = [c for k in pass_keys for c in chunks_by_doc[k]]
                self.assertEqual(len(all_chunks), 67)
                self.assertEqual(len({c.chunk_id for c in all_chunks}), 67)
                self.assertEqual(len({c.text for c in all_chunks}), 67)
                self.assertEqual(sum(s.overlap_units for s in stats_by_doc.values()), 1)
                self.assertEqual(_collect_evidence_counts(all_chunks), (156, 304, 37))

                # Token budget hard stop: a whole real unit exceeding max_tokens must raise.
                first_unit_tokens = encoder.count_tokens(
                    released_by_doc[pass_keys[0]][0].embed_text
                )
                with self.assertRaisesRegex(ValueError, "Whole unit exceeds"):
                    SectionChunker(
                        count_tokens=encoder.count_tokens,
                        max_tokens=first_unit_tokens - 1,
                    ).chunk(released_by_doc[pass_keys[0]][:1])

                # R3 cold embedding of all 67 real chunks + 1 duplicate to verify dedup & ordering.
                all_texts = [c.embed_text for c in all_chunks]
                batch_token_counts = encoder.count_batch(all_texts)
                self.assertEqual(len(batch_token_counts), 67)
                self.assertLessEqual(max(batch_token_counts), budget)
                cold_vectors = encoder.embed(all_texts + [all_texts[0]])
                self.assertEqual(len(cold_vectors), 68)
                self.assertEqual(cold_vectors[0], cold_vectors[-1])
                chunk_vectors = cold_vectors[:67]
                self.assertEqual(len(set(chunk_vectors)), 67)
                self.assertEqual((encoder.cache_hits, encoder.cache_misses), (0, 67))
                self.assertGreater(tei.embed_calls, 0)
                for vec in chunk_vectors:
                    self.assertEqual(len(vec), 1024)
                    self.assertAlmostEqual(math.hypot(*vec), 1.0, places=6)

            # Verify R3 SQLite cache contract completely offline (NO mock transport, NO bearer).
            with closing(sqlite3.connect(cache_db)) as db:
                rows = db.execute(
                    "SELECT model, digest, length(vector) FROM bge_dense_v2"
                ).fetchall()
            self.assertEqual(len(rows), 67)
            self.assertEqual(
                {(m, d) for m, d, _ in rows},
                {
                    (encoder.model, hashlib.sha256(t.encode("utf-8")).digest())
                    for t in all_texts
                },
            )
            self.assertTrue(all(size == 1024 * 8 for _, _, size in rows))

            warm = TEIEmbedder(
                BASE_URL,
                revision=OFFLINE_REVISION,
                cache_path=cache_db,
            )
            self.assertEqual(warm.embed(all_texts[::-1]), chunk_vectors[::-1])
            self.assertEqual(
                (warm.cache_hits, warm.cache_misses, warm.requests), (67, 0, 0)
            )

            # A raw-only query must miss a cache filled with title-prefixed inputs.
            with self.assertRaisesRegex(ValueError, "bearer"):
                warm.embed([all_chunks[0].text])
            self.assertEqual(warm.cache_misses, 1)

            # Different revision on the same SQLite DB must not reuse vectors.
            other_rev = TEIEmbedder(
                BASE_URL,
                revision=ALT_REVISION,
                cache_path=cache_db,
            )
            with self.assertRaisesRegex(ValueError, "bearer"):
                other_rev.embed(all_texts[:1])
            self.assertEqual((other_rev.cache_hits, other_rev.cache_misses), (0, 1))

            # R4 hybrid index: write, filter, incremental update, rebuild, delete, and self-recall.
            vec_by_id = dict(zip((c.chunk_id for c in all_chunks), chunk_vectors))

            with _patch_offline_services(tei, qdrant):

                def open_index() -> HybridIndex:
                    return HybridIndex(
                        index_db,
                        url=QDRANT_230,
                        collection=collection,
                        model=encoder.model,
                        api_key=OFFLINE_QDRANT_KEY,
                    )

                # An old index uses the same model but raw-text vectors. Do not mix journals.
                legacy_db = Path(tmp) / "legacy.db"
                with closing(sqlite3.connect(legacy_db)) as db, db:
                    db.execute(
                        "CREATE TABLE binding (id INTEGER PRIMARY KEY, endpoint, model)"
                    )
                    db.execute(
                        "INSERT INTO binding VALUES (1,?,?)",
                        (QDRANT_230 + "/collections/" + collection, encoder.model),
                    )
                with self.assertRaisesRegex(ValueError, "binding mismatch"):
                    HybridIndex(
                        legacy_db,
                        url=QDRANT_230,
                        collection=collection,
                        model=encoder.model,
                    )
                index: HybridIndexProtocol = open_index()

                # Review packets and raw units must be strictly rejected before persistence.
                with self.assertRaises(TypeError):
                    index.upsert([review_packets[0]], [chunk_vectors[0]])
                with self.assertRaises(TypeError):
                    index.upsert([review_packets[0].scope[0]], [chunk_vectors[0]])
                with self.assertRaises(TypeError):
                    bm25("矿用炮孔钻机", [review_packets[0]])
                # Legacy cleaner_mode chunks must also be rejected even if RagChunk-shaped.
                legacy_chunk = all_chunks[0].model_copy(
                    update={"cleaner_mode": "legacy"}
                )
                with self.assertRaises(PermissionError):
                    index.upsert([legacy_chunk], [chunk_vectors[0]])
                with self.assertRaises(PermissionError):
                    bm25("引水隧洞", [legacy_chunk])

                # Upsert all 3 pass documents + idempotent repeat of first doc.
                for key in pass_keys:
                    doc_chunks = chunks_by_doc[key]
                    doc_vecs = [vec_by_id[c.chunk_id] for c in doc_chunks]
                    index.upsert(doc_chunks, doc_vecs)
                index.upsert(
                    chunks_by_doc[pass_keys[0]],
                    [vec_by_id[c.chunk_id] for c in chunks_by_doc[pass_keys[0]]],
                )
                self.assertEqual(qdrant.point_count(collection), 67)

                # Confirm zero review/block documents exist in SQLite or Qdrant.
                with closing(sqlite3.connect(index_db)) as db:
                    stored_docs = {
                        row[0]
                        for row in db.execute(
                            "SELECT DISTINCT doc FROM chunks"
                        ).fetchall()
                    }
                    stored_chunks = [
                        RagChunk.model_validate_json(row[0])
                        for row in db.execute("SELECT body FROM chunks").fetchall()
                    ]
                self.assertEqual(stored_docs, set(pass_keys))
                self.assertTrue(
                    stored_docs.isdisjoint(set(review_keys) | set(block_keys))
                )
                self.assertEqual(len(stored_chunks), 67)
                # Confirm 156 units, 304 bbox refs, 37 formulas zero-loss after R4 storage.
                self.assertEqual(
                    _collect_evidence_counts(stored_chunks), (156, 304, 37)
                )

                # Reopen index and verify full 67-chunk retrieval, self-recall, and exact IDs.
                reopened = open_index()

                # Pick 1 real chunk from each pass doc (including a formula chunk & standard chunk).
                tunnel_formula_chunk = next(
                    c
                    for c in chunks_by_doc[pass_keys[0]]
                    if any(src.formulas for u in c.units for src in u.sources)
                )
                standard_id_chunk = next(
                    c for c in chunks_by_doc[pass_keys[1]] if "GB/T 3766—2001" in c.text
                )
                report_chunk = chunks_by_doc[pass_keys[2]][0]

                for target in (tunnel_formula_chunk, standard_id_chunk, report_chunk):
                    t_vec = vec_by_id[target.chunk_id]
                    dense, lexical = reopened.search_branches(
                        target.text, t_vec, limit=10
                    )
                    self.assertEqual(dense[0].chunk.chunk_id, target.chunk_id)
                    self.assertGreater(dense[0].score, 0.999)
                    self.assertEqual(lexical[0].chunk.chunk_id, target.chunk_id)
                    fused = reopened.search(target.text, t_vec, limit=5)
                    self.assertEqual(fused[0].chunk.chunk_id, target.chunk_id)
                    self.assertEqual(fused[0].chunk, target)

                # Standard identifiers & Chinese domain queries across all 67 real chunks.
                for query, literal, expected_doc in [
                    ("GB/T 3766-2001", "GB/T 3766—2001", pass_keys[1]),
                    ("GB 3836.1-2000", "GB 3836.1—2000", pass_keys[1]),
                    ("IEC 60079-0:1998", "IEC 60079-0:1998", pass_keys[1]),
                    ("ISO 4413:1998", "ISO 4413:1998", pass_keys[1]),
                    ("矿用炮孔钻机", "矿用炮孔钻机", pass_keys[1]),
                    ("引水隧洞", "引水隧洞", pass_keys[0]),
                    ("高峰山矿区", "高峰山矿区", pass_keys[2]),
                ]:
                    with self.subTest(query=query):
                        q_vec = encoder.embed([query])[0]
                        top_hit = reopened.search(query, q_vec, limit=1)[0]
                        self.assertIsInstance(top_hit, Hit)
                        self.assertEqual(top_hit.chunk.document_sha256, expected_doc)
                        self.assertIn(literal, top_hit.chunk.text)

                # Metadata filters: document_sha256 & report_digest intersection.
                q_std = "GB/T 3766-2001"
                q_std_vec = encoder.embed([q_std])[0]
                dense_f, lexical_f = reopened.search_branches(
                    q_std,
                    q_std_vec,
                    limit=100,
                    document_sha256=pass_keys[1],
                )
                self.assertEqual(
                    {h.chunk.chunk_id for h in dense_f},
                    {c.chunk_id for c in chunks_by_doc[pass_keys[1]]},
                )
                self.assertTrue(
                    all(h.chunk.document_sha256 == pass_keys[1] for h in lexical_f)
                )
                self.assertEqual(
                    lexical_f[0].chunk.chunk_id, standard_id_chunk.chunk_id
                )
                self.assertEqual(
                    reopened.search(
                        q_std,
                        q_std_vec,
                        limit=5,
                        document_sha256=pass_keys[1],
                        report_digest=chunks_by_doc[pass_keys[0]][0].report_digest,
                    ),
                    [],
                )
                for blocked_key in review_keys + block_keys:
                    self.assertEqual(
                        reopened.search(
                            q_std, q_std_vec, limit=5, document_sha256=blocked_key
                        ),
                        [],
                    )

                # Incremental document replacement: doc 0 shrinks 13 -> 5 chunks (total 67 -> 59).
                partial_doc0 = chunks_by_doc[pass_keys[0]][:5]
                reopened.upsert(
                    partial_doc0, [vec_by_id[c.chunk_id] for c in partial_doc0]
                )
                self.assertEqual(qdrant.point_count(collection), 59)
                dense_doc0, _ = reopened.search_branches(
                    "引水隧洞",
                    encoder.embed(["引水隧洞"])[0],
                    limit=30,
                    document_sha256=pass_keys[0],
                )
                self.assertEqual(
                    {h.chunk.chunk_id for h in dense_doc0},
                    {c.chunk_id for c in partial_doc0},
                )

                # Durable rebuild recovery after remote collection loss.
                qdrant.drop_collection(collection)
                self.assertEqual(qdrant.point_count(collection), 0)
                reopened.recover(rebuild=True)
                self.assertEqual(qdrant.point_count(collection), 59)

                # Document withdrawal (idempotent double delete): total 59 -> 54.
                reopened.delete(pass_keys[0])
                reopened.delete(pass_keys[0])
                self.assertEqual(qdrant.point_count(collection), 54)
                self.assertEqual(
                    reopened.search(
                        "引水隧洞",
                        encoder.embed(["引水隧洞"])[0],
                        limit=5,
                        document_sha256=pass_keys[0],
                    ),
                    [],
                )

                # Re-ingest full doc 0 -> restores all 67 chunks and full evidence integrity.
                reopened.upsert(
                    chunks_by_doc[pass_keys[0]],
                    [vec_by_id[c.chunk_id] for c in chunks_by_doc[pass_keys[0]]],
                )
                self.assertEqual(qdrant.point_count(collection), 67)
                final_dense, _ = reopened.search_branches(q_std, q_std_vec, limit=120)
                self.assertEqual(len(final_dense), 67)
                self.assertEqual(
                    _collect_evidence_counts([h.chunk for h in final_dense]),
                    (156, 304, 37),
                )


if __name__ == "__main__":
    unittest.main()
