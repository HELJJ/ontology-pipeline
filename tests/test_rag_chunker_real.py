"""R2 regression on the three verified V2 pass archives in the trial plan."""

import json
import os
import unittest
from collections import Counter
from pathlib import Path

from src.step1_ingest.path_b_rag.chunker import SectionChunker
from src.step1_ingest.path_b_rag.contracts import RagChunk, load_chunks

ROOT = Path(os.environ.get("RAG_TRIAL_ROOT", "data/trial"))


@unittest.skipUnless((ROOT / "plan.json").is_file(), "Set RAG_TRIAL_ROOT to recheck")
class RealChunker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        keys = json.loads((ROOT / "plan.json").read_bytes())
        base = ROOT / "v2"
        cls.docs = [
            load_chunks(
                base / "m6" / keys[i], base / "m7" / keys[i] / "quality_report.json"
            )
            for i in (0, 2, 6)
        ]

    def test_default_coverage_and_evidence(self):
        packer = SectionChunker()
        ids = set()
        texts = set()
        for doc, expected in zip(
            self.docs,
            [
                (35, 14, 1, 1451, 2, 3, 44, 18),
                (114, 84, 2, 1024, 2, 8, 252, 19),
                (7, 5, 0, 365, 0, 1, 8, 0),
            ],
        ):
            chunks = packer.chunk(doc)
            stats = packer.audit(doc, chunks)
            self.assertEqual(
                (
                    stats.covered_units,
                    stats.chunks,
                    stats.overlap_units,
                    stats.max_chars,
                    stats.tables,
                    stats.multipage_units,
                    stats.with_bbox,
                    stats.formulas,
                ),
                expected,
            )
            self.assertEqual(stats.sources, stats.with_bbox)
            self.assertEqual(stats.duplicate_texts, 0)
            self.assertEqual(stats.over_target, int(stats.tables > 0))
            original = {c.units[0].id: c.units[0] for c in doc}
            observed = {}
            for c in chunks:
                ids.add(c.chunk_id)
                texts.add(c.text)
                restored = RagChunk.model_validate_json(c.model_dump_json())
                self.assertEqual(restored.chunk_id, c.chunk_id)
                if len(c.text) > 800:
                    self.assertEqual(len(c.units), 1)
                    self.assertEqual(c.units[0].role, "table")
                for u in restored.units:
                    self.assertEqual(u, original[u.id])
                    observed[u.id] = u
                    if u.role == "table":
                        self.assertIn("<table", u.text)
                        self.assertIn("</table>", u.text)
            self.assertEqual(list(original), list(observed))
            self.assertEqual(
                [c.chunk_id for c in chunks], [c.chunk_id for c in packer.chunk(doc)]
            )
        self.assertEqual(len(ids), 103)
        self.assertEqual(len(texts), 103)

    def test_overlap_and_boundaries(self):
        for doc in self.docs:
            for overlap in (0, 85, 299):
                packer = SectionChunker(300, overlap)
                chunks = packer.chunk(doc)
                stats = packer.audit(doc, chunks)
                counts = Counter(u.id for c in chunks for u in c.units)
                self.assertLessEqual(max(counts.values()), 2 if overlap else 1)
                self.assertEqual(stats.overlap_units, counts.total() - len(doc))
                for c in chunks:
                    for a, b in zip(c.units, c.units[1:]):
                        self.assertEqual(a.order + 1, b.order)
                        self.assertEqual(a.section_path, b.section_path)
                        self.assertEqual(a.section, b.section)

    def test_reject_bad_input_and_output(self):
        doc, other, _ = self.docs
        packer = SectionChunker()
        chunks = packer.chunk(doc)
        for bad in (doc[::-1], doc + doc[-1:], doc + other, chunks):
            with self.assertRaises(ValueError):
                packer.chunk(bad)
        for bad in (chunks[:-1], chunks[1:], chunks + chunks[-1:], chunks[::-1]):
            with self.assertRaises(ValueError):
                packer.audit(doc, bad)
        with self.assertRaises(ValueError):
            SectionChunker(max_tokens=8192)
        with self.assertRaises(ValueError):
            SectionChunker(120, 120)
