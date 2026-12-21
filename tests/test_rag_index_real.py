"""Read only the approved V2 pass archives. No substitute vectors or services."""

import os
import unittest
from pathlib import Path

from src.step1_ingest.path_b_rag.contracts import load_chunks
from src.step1_ingest.path_b_rag.vector_store import bm25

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
    tunnels, _ = packed(TUNNEL)
    return [target, other], [reports[0]], [tunnels[0]]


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
        a, b, c = trial_sample()
        self.assertEqual(len({chunk.chunk_id for chunk in a + b + c}), 4)
        self.assertEqual(bm25(QUERY, corpus, limit=1)[0].chunk, a[0])


@unittest.skipUnless(
    os.getenv("R4_LIVE") == "1",
    "Requires explicit R4_LIVE=1 after deployment",
)
class Live(unittest.TestCase):
    def test_roundtrip(self):
        from tests.r4_live import check_live

        check_live(self, *trial_sample(), QUERY)
