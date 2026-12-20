"""R3 smoke test. No generated text, substitute vectors or test server."""

import hashlib
import math
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from src.step1_ingest.path_b_rag.contracts import Embedder, load_chunks
from src.step1_ingest.path_b_rag.embedder import TEIEmbedder

ROOT = Path(os.environ.get("RAG_TRIAL_ROOT", "data/trial")) / "v2"
KEY = "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14"


class Configuration(unittest.TestCase):
    def test_reject_public_and_indirect_urls(self):
        for url in (
            "https://example.org/v1",
            "http://8.8.8.8/v1",
            "http://10.0.0.1@127.0.0.1/v1",
            "http://10.0.0.1/v1?redirect",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                TEIEmbedder(url, revision=KEY, cache_path=Path(":memory:"))

    def test_reject_unpinned(self):
        with self.assertRaises(ValueError):
            TEIEmbedder(
                "http://10.0.0.1/v1", revision="main", cache_path=Path(":memory:")
            )


@unittest.skipUnless((ROOT / "m6" / KEY).is_dir(), "Set RAG_TRIAL_ROOT to recheck")
class RealPass(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chunks = load_chunks(
            ROOT / "m6" / KEY, ROOT / "m7" / KEY / "quality_report.json"
        )[:3]
        cls.texts = [chunk.text for chunk in cls.chunks]

    def test_inputs(self):
        self.assertEqual(
            {(c.cleaner_mode, c.decision) for c in self.chunks}, {("v2", "pass")}
        )
        self.assertEqual([len(t) for t in self.texts], [218, 159, 113])
        self.assertEqual(len(set(self.texts)), 3)
        with tempfile.TemporaryDirectory() as tmp:
            client: Embedder = TEIEmbedder(
                "http://10.0.0.1/v1", revision=KEY, cache_path=Path(tmp) / "cache.db"
            )
            self.assertEqual(client.embed([]), [])
            with self.assertRaises(TypeError):
                client.embed(self.texts[0])
            self.assertEqual(client.requests, 0)

    @unittest.skipUnless(os.getenv("R3_LIVE") == "1", "Requires approved internal TEI")
    def test_tei_and_reopened_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.db"

            def open_client(cache_path):
                return TEIEmbedder(
                    os.environ["EMBEDDING_BASE_URL"],
                    revision=os.environ["EMBEDDING_REVISION"],
                    api_key=os.getenv("EMBEDDING_API_KEY", ""),
                    cache_path=cache_path,
                    batch_size=2,
                )

            cold = open_client(path)
            texts = self.texts + self.texts[:1]
            vectors = cold.embed(texts)
            self.assertEqual((cold.cache_hits, cold.cache_misses), (0, 3))
            self.assertGreaterEqual(cold.requests, 3)
            self.assertEqual(len(vectors), 4)
            self.assertEqual(vectors[0], vectors[-1])
            self.assertEqual(len(set(vectors)), 3)
            for vector in vectors:
                self.assertEqual(len(vector), 1024)
                self.assertAlmostEqual(math.hypot(*vector), 1.0)
            with closing(sqlite3.connect(path)) as db:
                rows = db.execute("SELECT model, digest FROM bge_dense_v1").fetchall()
                self.assertEqual(
                    set(rows),
                    {(cold.model, hashlib.sha256(t.encode()).digest()) for t in texts},
                )
            warm = open_client(path)
            self.assertEqual(warm.embed(texts[::-1]), vectors[::-1])
            self.assertEqual(
                (warm.cache_hits, warm.cache_misses, warm.requests), (3, 0, 0)
            )
            single = open_client(Path(tmp) / "single.db")
            query = single.embed(self.texts[:1])[0]
            self.assertGreater(
                math.fsum(a * b for a, b in zip(query, vectors[0])), 0.999
            )
            print(
                f"R3 cold_requests={cold.requests}, hits={warm.cache_hits}, warm_requests={warm.requests}, single_requests={single.requests}"
            )
