"""Read only the approved V2 pass archives. No substitute vectors or services."""

import importlib
import os
import tempfile
import unittest
import uuid
from pathlib import Path

from src.step1_ingest.path_b_rag.contracts import load_chunks
from src.step1_ingest.path_b_rag.vector_store import HybridIndex, bm25

BASE = Path("E:/trial_ad209/recheck/v2")
STANDARD = "c4d032c80fa6060e7587fc75ba0e0cc333dc8c6b7d92f7ecd575ce613e49df33"
REPORT = "7b181bb83664b2ca2617b1965267092e725b087881022718d5fa90f881370ec9"


def released(key):
    return load_chunks(BASE / "m6" / key, BASE / "m7" / key / "quality_report.json")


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


@unittest.skipUnless(
    os.getenv("R4_QDRANT_URL") and os.getenv("R4_R3_FACTORY"),
    "Requires approved internal Qdrant and BGE-M3",
)
class Live(unittest.TestCase):
    def test_roundtrip(self):
        module, factory = os.environ["R4_R3_FACTORY"].split(":")
        embedder = getattr(importlib.import_module(module), factory)()
        self.assertEqual(embedder.dimension, 1024)
        collection = "rag_v2_test_" + uuid.uuid4().hex
        print("R4 collection", collection)
        with tempfile.TemporaryDirectory() as directory:

            def connect():
                return HybridIndex(
                    Path(directory) / "trial.db",
                    url=os.environ["R4_QDRANT_URL"],
                    model=embedder.model,
                    collection=collection,
                    api_key=os.getenv("R4_QDRANT_KEY"),
                )

            index = connect()
            # Small explicit subset of the real release, only in this test collection.
            a = [c for c in released(STANDARD) if c.units[0].order in (29, 30)]
            b = released(REPORT)[:1]
            self.assertEqual(len(a), 2)
            query = "GB/T 3766—2001"
            vectors = embedder.embed([c.text for c in a + b] + [query])
            q = vectors[-1]
            with self.assertRaises(ValueError):
                index.upsert(a, vectors[:1])
            with self.assertRaises(ValueError):
                index.upsert(a + b, vectors[:3])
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
            finally:
                index.delete(STANDARD)
                index.delete(REPORT)
            self.assertEqual(index.search(query, q, limit=1), [])
            self.assertEqual(
                index._request("POST", "/points/count", {"exact": True})["count"], 0
            )
            index._request("DELETE")
