"""Read only the approved V2 pass archives. No substitute vectors or services."""

import os
import tempfile
import unittest
import uuid
from pathlib import Path

from src.step1_ingest.path_b_rag.contracts import load_chunks
from src.step1_ingest.path_b_rag.vector_store import HybridIndex, bm25

BASE = Path("E:/trial_ad209/recheck/v2")
TUNNEL = "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14"
QUERY = "GB/T 3766—2001"
STANDARD = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"
REPORT = "7b181bb83664b2ca2617b1965267092e725b087881022718d5fa90f881370ec9"


def released(key):
    return load_chunks(BASE / "m6" / key, BASE / "m7" / key / "quality_report.json")


def packed(key):
    from src.step1_ingest.path_b_rag.chunker import SectionChunker

    packer = SectionChunker()
    baseline = released(key)
    chunks = packer.chunk(baseline)
    return chunks, packer.audit(baseline, chunks)


def trial_sample():
    standards, _ = packed(STANDARD)
    reports, _ = packed(REPORT)
    (target,) = [c for c in standards if QUERY in c.text]
    other = next(c for c in standards if QUERY not in c.text)
    return [target, other], [reports[0]]


@unittest.skipUnless(BASE.exists(), "Requires the approved V2 trial")
class Lexical(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chunks = released(STANDARD)

    def test_identifiers(self):
        for query, literal in [
            ("GB/T 3766-2001", "GB/T 3766—2001"),
            ("GB 3836.1-2000", "GB 3836.1—2000"),
            ("IEC 60079-0:1998", "IEC 60079-0:1998"),
            ("ISO 4413:1998", "ISO 4413:1998"),
        ]:
            with self.subTest(query=query):
                (hit,) = bm25(query, self.chunks, limit=1)
                self.assertIn(literal, hit.chunk.text)
                self.assertIn(hit.chunk, self.chunks)

    def test_chinese(self):
        query = "矿用炮孔钻机"
        self.assertIn(query, self.chunks[0].text)
        hits = bm25(query, self.chunks)
        self.assertIn(query, hits[0].chunk.text)
        self.assertEqual(hits, bm25(query, self.chunks[::-1]))

    def test_limit(self):
        with self.assertRaises(ValueError):
            bm25(self.chunks[0].text, self.chunks, limit=0)

    def test_r2_coverage(self):
        from src.step1_ingest.path_b_rag import chunker

        if not hasattr(chunker, "SectionChunker"):
            self.skipTest("Integrate R2 a3d185e first")
        corpus = []
        for key, units, count, overlap in [
            (TUNNEL, 35, 14, 1),
            (STANDARD, 114, 84, 2),
            (REPORT, 7, 5, 0),
        ]:
            chunks, stats = packed(key)
            self.assertEqual(
                (
                    stats.input_units,
                    stats.covered_units,
                    stats.chunks,
                    stats.overlap_units,
                ),
                (units, units, count, overlap),
            )
            corpus.extend(chunks)
        self.assertEqual(len({c.chunk_id for c in corpus}), 103)
        a, b = trial_sample()
        self.assertEqual(len({c.chunk_id for c in a + b}), 3)
        self.assertEqual(bm25(QUERY, corpus, limit=1)[0].chunk, a[0])


@unittest.skipUnless(
    os.getenv("R4_LIVE") == "1",
    "Requires explicit R4_LIVE=1 after deployment",
)
class Live(unittest.TestCase):
    def test_roundtrip(self):
        from src.step1_ingest.path_b_rag.embedder import TEIEmbedder

        collection = "rag_v2_test_" + uuid.uuid4().hex
        print("R4 collection", collection)
        with tempfile.TemporaryDirectory() as directory:
            key = os.environ.get("TEI_API_KEY")
            if (
                not key
                or not key.isascii()
                or not key.isprintable()
                or key.strip() != key
            ):
                raise ValueError("Missing or invalid TEI_API_KEY")
            embedder = TEIEmbedder(
                "http://10.13.14.230:8090/v1",
                revision=os.environ["EMBEDDING_REVISION"],
                cache_path=Path(directory) / "tei.db",
                api_key=key,
                batch_size=2,
                retries=0,
            )
            self.assertEqual(embedder.dimension, 1024)

            def connect():
                return HybridIndex.on_230(
                    Path(directory) / "trial.db",
                    model=embedder.model,
                    collection=collection,
                )

            index = connect()
            # Small explicit subset of the real release, only in this test collection.
            a, b = trial_sample()
            query = QUERY
            vectors = embedder.embed([c.text for c in a + b] + [query])
            q = vectors[-1]
            with self.assertRaises(ValueError):
                index.upsert(a, vectors[:1])
            with self.assertRaises(ValueError):
                index.upsert(a + b, vectors[:3])
            # Only delete the random collection after our own successful creation.
            self.assertIs(
                index._request(
                    "PUT", body={"vectors": {"size": 1024, "distance": "Cosine"}}
                ),
                True,
            )
            try:
                index.upsert(a, vectors[:2])
                index.upsert(a, vectors[:2])
                index.upsert(b, vectors[2:3])
                index = connect()
                dense, lexical = index.search_branches(
                    query, q, document_sha256=STANDARD
                )
                self.assertEqual(
                    {h.chunk.chunk_id for h in dense}, {c.chunk_id for c in a}
                )
                self.assertEqual(lexical[0].chunk, a[0])
                self.assertEqual(index.search(query, q, limit=1)[0].chunk, a[0])
                self.assertEqual(
                    index.search(
                        query,
                        q,
                        limit=3,
                        document_sha256=STANDARD,
                        report_digest=b[0].report_digest,
                    ),
                    [],
                )
                index.upsert(a[1:], vectors[1:2])
                index.recover(rebuild=True)
                self.assertEqual(
                    {h.chunk.chunk_id for h in index.search(query, q, limit=3)},
                    {a[1].chunk_id, b[0].chunk_id},
                )
                index.delete(STANDARD)
                index.delete(STANDARD)
                self.assertEqual(
                    [h.chunk for h in connect().search(query, q, limit=3)], b
                )
                index.delete(REPORT)
                self.assertEqual(index.search(query, q, limit=1), [])
                self.assertEqual(
                    index._request("POST", "/points/count", {"exact": True})["count"], 0
                )
            finally:
                self.assertIs(index._request("DELETE"), True)
