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
                (35, 13, 1, 1451, 2, 3, 44, 18),
                (114, 49, 0, 1024, 2, 8, 252, 19),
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
        self.assertEqual(len(ids), 67)
        self.assertEqual(len(texts), 67)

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
                        if a.order + 1 != b.order:
                            self.assertIn(
                                (a.order, b.order), {(22, 28), (43, 46), (67, 70)}
                            )
                        if a.section_path != b.section_path:
                            self.assertEqual(
                                a.section_path
                                if a.order == 62
                                else a.section_path[:-1],
                                b.section_path[:-1],
                            )
                            self.assertLess(len(b.text), 150)
                    for u in c.units:
                        if u.role == "normative_reference":
                            self.assertEqual(counts[u.id], 1)

    def test_title_projection_and_hard_budget(self):
        titles = [
            "超长隧洞钻爆法快速开挖施工关键技术研究",
            "矿用炮孔钻机 安全要求",
            "广西崇左盛天舜兴矿业有限公司 “11·14”较大爆破事故案例",
        ]
        for doc, title in zip(self.docs, titles, strict=True):
            for c in SectionChunker().chunk(doc):
                self.assertEqual(c.document_title, title)
                self.assertTrue(c.embed_text.endswith(c.text))
                self.assertEqual(c.embed_text.count(title), 1)
                self.assertEqual(c.export()["embed_text"], c.embed_text)
                for ctx, u in zip(c.contexts, c.units, strict=True):
                    self.assertEqual(len(ctx.section_titles), len(u.section_path))
                    self.assertTrue(all(ctx.section_titles))
        first = self.docs[0][:1]
        packer = SectionChunker(count_tokens=len, max_tokens=len(first[0].text))
        with self.assertRaisesRegex(ValueError, "Whole unit exceeds"):
            packer.chunk(first)
        with self.assertRaisesRegex(ValueError, "Exceeded token"):
            packer.audit(first, first)
        pair = self.docs[1][:2]
        merged = SectionChunker().chunk(pair)[0]
        budget = len(merged.embed_text) - 1
        self.assertGreaterEqual(budget, len(merged.text))
        self.assertEqual(
            SectionChunker(count_tokens=len, max_tokens=budget).chunk(pair), pair
        )

    def test_layout_bridge_requires_positive_evidence(self):
        from src.step1_ingest.path_b_rag.context import contexts

        tunnel = self.docs[0]
        key = tunnel[0].document_sha256
        base = ROOT / "v2"
        artifact = json.loads((base / "m6" / key / "semantic_units.json").read_bytes())
        structured = json.loads((base / "m6" / key / "structured.json").read_bytes())
        gate = json.loads((base / "m7" / key / "quality_report.json").read_bytes())[
            "gate"
        ]
        by_order = {c.units[0].order: c for c in tunnel}

        def bridge():
            return contexts(artifact, structured, gate)[
                by_order[28].units[0].id
            ].layout_after

        self.assertEqual(bridge(), by_order[22].units[0].id)
        for mutation in (
            {"role": "neighbor"},
            {"role": "navigation"},
            {"status": "review"},
            {"text": "下转第84页"},
            {"review_reasons": ["risk"]},
        ):
            original = artifact["units"][25]
            artifact["units"][25] = dict(original, **mutation)
            self.assertIsNone(bridge())
            artifact["units"][25] = original
        gate["groups"].append({"risk": "medium", "anchor": ["/pages/1/blocks/0"]})
        self.assertIsNone(bridge())
        for pair in [(62, 73), (14, 16)]:
            self.assertEqual(
                len(SectionChunker().chunk([by_order[n] for n in pair])), 2
            )

    def test_sibling_mapping_intro_and_lists(self):
        std = self.docs[1]
        by_order = {c.units[0].order: c for c in std}
        chunks = SectionChunker().chunk(std)
        group = next(c for c in chunks if c.units[0].order == 80)
        self.assertEqual(
            [u.number for u in group.units], [f"5.1.{n}" for n in range(1, 9)]
        )
        self.assertEqual(group.embed_text.count("5.1.1"), 1)
        self.assertIn("5.1 一般安全要求", group.embed_text)
        self.assertTrue(by_order[62].low_weight)
        self.assertFalse(by_order[170].low_weight)
        terms = next(c for c in chunks if c.units[0].order == 62)
        self.assertFalse(terms.low_weight)
        self.assertEqual(
            [u.number for u in terms.units[1:]], [f"3.{i}" for i in range(1, 10)]
        )
        self.assertEqual(
            SectionChunker(60, 0).chunk([by_order[62], by_order[63]])[0], by_order[62]
        )
        self.assertIn(by_order[177], chunks)
        self.assertIn(by_order[88], chunks)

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
