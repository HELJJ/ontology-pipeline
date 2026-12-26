"""R3 smoke test. No generated text, substitute vectors or test server."""

import hashlib
import inspect
import json
import math
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from src.step1_ingest.path_b_rag.contracts import Embedder, load_chunks
from src.step1_ingest.path_b_rag.embedder import BASE_URL, TEIEmbedder, create_embedder

ROOT = Path(os.environ.get("RAG_TRIAL_ROOT", "data/trial")) / "v2"
KEY = "4b9558d83f77f8cb07351168a081674e4e21513080d003be8e160fc69ef98a14"


class Configuration(unittest.TestCase):
    def test_factory_and_paths(self):
        inspect.signature(create_embedder).bind()
        encoder = TEIEmbedder(BASE_URL, revision=KEY, cache_path=Path(":memory:"))
        self.assertEqual(encoder._origin, "http://10.13.14.230:8090")
        with self.assertRaisesRegex(ValueError, "bearer"):
            encoder.token_budget()
        self.assertEqual(encoder.requests, 0)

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
        cls.texts = [chunk.embed_text for chunk in cls.chunks]

    def test_inputs(self):
        self.assertEqual(
            {(c.cleaner_mode, c.decision) for c in self.chunks}, {("v2", "pass")}
        )
        self.assertEqual([len(t) for t in self.texts], [238, 186, 140])
        self.assertEqual(len(set(self.texts)), 3)
        with tempfile.TemporaryDirectory() as tmp:
            client: Embedder = TEIEmbedder(
                BASE_URL, revision=KEY, cache_path=Path(tmp) / "cache.db"
            )
            self.assertEqual(client.embed([]), [])
            with self.assertRaises(TypeError):
                client.embed(self.texts[0])
            with self.assertRaisesRegex(ValueError, "bearer"):
                client.embed(self.texts)
            self.assertEqual(client.requests, 0)

    @unittest.skipUnless(
        os.getenv("R2_TOKEN_LIVE") == "1", "Requires R2 and approved TEI"
    )
    def test_section_budget(self):
        from src.step1_ingest.path_b_rag.chunker import SectionChunker

        encoder = create_embedder()
        budget = encoder.token_budget()
        packed = SectionChunker(
            count_tokens=encoder.count_tokens, max_tokens=budget
        ).chunk(self.chunks)
        counts = [encoder.count_tokens(c.embed_text) for c in packed]
        self.assertTrue(counts and all(0 < n <= budget for n in counts))
        first = encoder.count_tokens(self.texts[0])
        self.assertGreater(first, 1)
        with self.assertRaisesRegex(ValueError, "Whole unit exceeds token budget"):
            SectionChunker(
                count_tokens=encoder.count_tokens, max_tokens=first - 1
            ).chunk(self.chunks[:1])
        print(f"R2 token_budget={budget}, packed_counts={counts}")

    @unittest.skipUnless(
        os.getenv("R2_TOKEN_LIVE") == "1", "Requires R2 and approved TEI"
    )
    def test_pass_chunk_tokens(self):
        from src.step1_ingest.path_b_rag.chunker import SectionChunker

        keys = json.loads((ROOT.parent / "plan.json").read_bytes())
        if len(keys) == 12:
            keys = [keys[i] for i in (0, 2, 6)]
        self.assertEqual(len(keys), 3)
        encoder = create_embedder(batch_size=16)
        limit = encoder.token_budget()
        self.assertEqual(limit, 8192)
        long_tables = []
        for key, expected in zip(
            keys, [(35, 13, 44, 18), (114, 49, 252, 19), (7, 5, 8, 0)]
        ):
            doc = load_chunks(
                ROOT / "m6" / key, ROOT / "m7" / key / "quality_report.json"
            )
            self.assertTrue(
                all(c.cleaner_mode == "v2" and c.decision == "pass" for c in doc)
            )
            chunks = SectionChunker().chunk(doc)
            counts = encoder.count_batch([c.embed_text for c in chunks])
            self.assertEqual(len(counts), len(chunks))
            self.assertLessEqual(max(counts), limit)
            by_text = dict(zip((c.embed_text for c in chunks), counts))
            stats = SectionChunker(
                count_tokens=by_text.__getitem__, max_tokens=limit
            ).audit(doc, chunks)
            self.assertEqual(
                (stats.covered_units, stats.chunks, stats.with_bbox, stats.formulas),
                expected,
            )
            self.assertEqual(stats.sources, stats.with_bbox)
            for c, n in zip(chunks, counts):
                if len(c.text) > 800:
                    self.assertEqual([u.role for u in c.units], ["table"])
                    long_tables.append(
                        (len(c.text), n, [s.physical_page for s in c.units[0].sources])
                    )
            print(
                f"R2 units={len(doc)} chunks={len(chunks)} tokens={min(counts)}..{max(counts)} bbox={stats.with_bbox} formulas={stats.formulas}"
            )
        self.assertEqual([t[0] for t in long_tables], [1451, 1024])
        print(f"R2 long_tables(chars,tokens,pages)={long_tables}")

    @unittest.skipUnless(os.getenv("R3_LIVE") == "1", "Requires approved internal TEI")
    def test_tei_and_reopened_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cache.db"

            def open_client(cache_path):
                return create_embedder(cache_path=cache_path, batch_size=2)

            cold = open_client(path)
            texts = self.texts + self.texts[:1]
            vectors = cold.embed(texts)
            self.assertEqual((cold.cache_hits, cold.cache_misses), (0, 3))
            self.assertGreaterEqual(cold.requests, 5)
            self.assertEqual(len(vectors), 4)
            self.assertEqual(vectors[0], vectors[-1])
            self.assertEqual(len(set(vectors)), 3)
            for vector in vectors:
                self.assertEqual(len(vector), 1024)
                self.assertAlmostEqual(math.hypot(*vector), 1.0)
            with closing(sqlite3.connect(path)) as db:
                rows = db.execute("SELECT model, digest FROM bge_dense_v2").fetchall()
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
            cosines = []
            for text, vector in zip(self.texts, vectors):
                query = single.embed([text])[0]
                cosines.append(math.fsum(a * b for a, b in zip(query, vector)))
            self.assertGreater(min(cosines), 0.999)
            print(f"R3 dimension={len(vectors[0])} single_vs_batch={cosines}")
            print(
                f"R3 cold_requests={cold.requests}, hits={warm.cache_hits}, warm_requests={warm.requests}, single_requests={single.requests}"
            )
