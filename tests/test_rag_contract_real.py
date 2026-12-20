"""Run against the twelve saved trial archives only."""

import json
import os
import unittest
from pathlib import Path

from src.step1_ingest.path_b_rag.contracts import RagChunk, load_chunks, load_review
from src.step1_ingest.processing.semantic_units import read_units

ROOT = Path(os.environ.get("RAG_TRIAL_ROOT", "data/trial"))
BASE = ROOT / "v2"


@unittest.skipUnless(
    (ROOT / "plan.json").is_file(), "Set RAG_TRIAL_ROOT to trial recheck"
)
class RagContract(unittest.TestCase):
    def test_trial(self):
        keys = json.loads((ROOT / "plan.json").read_bytes())
        self.assertEqual(len(set(keys)), 12)
        self.assertEqual(len(keys), 12)
        stats = []
        for key in keys:
            with self.subTest(key=key):
                directory = BASE / "m6" / key
                report = BASE / "m7" / key / "quality_report.json"
                rag = json.loads(report.read_bytes())["gate"]["purposes"]["rag"]
                units = json.loads((directory / "semantic_units.json").read_bytes())[
                    "units"
                ]
                scope = [u for u in units if u["id"] in rag["scope"]]
                args = directory, report
                if rag["decision"] == "pass":
                    chunks = load_chunks(*args)
                    self.assertEqual(read_units(*args, "rag"), scope)
                    self.assertEqual([c.units[0].id for c in chunks], rag["released"])
                    self.assertEqual(
                        [c.units[0].model_dump(mode="json") for c in chunks], scope
                    )
                    self.assertEqual(len({c.chunk_id for c in chunks}), len(chunks))
                    for c in chunks:
                        self.assertEqual(c.document_sha256, key)
                        self.assertEqual(c.text, c.units[0].text)
                        self.assertEqual(
                            c.chunk_id,
                            RagChunk.model_validate_json(c.model_dump_json()).chunk_id,
                        )
                        self.assertTrue(
                            all(s.evidence.bbox for s in c.units[0].sources)
                        )
                    with self.assertRaises(PermissionError):
                        load_review(*args)
                else:
                    denial = (
                        PermissionError if rag["decision"] == "review" else ValueError
                    )
                    with self.assertRaises(denial):
                        load_chunks(*args)
                    if rag["decision"] == "review":
                        packet = load_review(*args)
                        self.assertEqual(read_units(*args, "rag"), [])
                        self.assertEqual(packet.model_dump(mode="json")["scope"], scope)
                        with self.assertRaises(ValueError):
                            RagChunk.model_validate_json(packet.model_dump_json())
                    else:
                        with self.assertRaises(ValueError):
                            load_review(*args)
                stats.append((rag["decision"], len(scope)))
        self.assertEqual(
            stats,
            [
                ("pass", 35),
                ("block", 59),
                ("pass", 114),
                ("review", 61),
                ("block", 56),
                ("review", 58),
                ("pass", 7),
                ("review", 49),
                ("block", 68),
                ("review", 48),
                ("review", 78),
                ("block", 118),
            ],
        )

    def test_wrong_report(self):
        first, second, *_ = json.loads((ROOT / "plan.json").read_bytes())
        with self.assertRaises(ValueError):
            load_chunks(
                BASE / "m6" / first, BASE / "m7" / second / "quality_report.json"
            )

    def test_trial_summary_is_not_a_gate(self):
        first = json.loads((ROOT / "plan.json").read_bytes())[0]
        for loader in (load_chunks, load_review):
            with self.assertRaises((ValueError, TypeError)):
                loader(BASE / "m6" / first, ROOT / "1-v2.json")
