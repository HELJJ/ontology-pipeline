"""Opt-in tests. No fixture generation, prompts, model calls or review writes."""

import json
import os
import unittest
from collections import Counter
from pathlib import Path

from scripts.o3_audit import diagnostic, lines, package, read
from src.ontology.o3 import (
    block_at,
    build,
    checked_anchors,
    digest,
    generic,
    guard_batch,
    search,
    span_check,
)


@unittest.skipUnless(
    os.getenv("O3_ARCHIVE") and os.getenv("O3_DATA"), "needs real snapshot"
)
class RealAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["O3_DATA"])
        cls.archive = Path(os.environ["O3_ARCHIVE"])
        cls.docs, cls.bindings, cls.evidence = package(cls.archive)
        cls.result = diagnostic(cls.root, cls.archive)

    def test_strict_denial(self):
        self.assertEqual(self.result["modeling_cqs"], [])
        self.assertIsNone(self.result["config_set_version"])
        for state in self.result["sources"]:
            self.assertEqual(state["manifest_units"], 0)
            self.assertEqual(state["cq_gate"], "review")
            self.assertFalse(state["version_match"])
        self.assertEqual(sum(s["m6_units"] for s in self.result["sources"]), 543)

    def test_no_implicit_config(self):
        with self.assertRaisesRegex(ValueError, "unapproved O2"):
            build(
                self.root / "ledger.json",
                self.docs[0],
                approved_digest=digest(self.docs[0]),
            )

    def test_binding_coordinates(self):
        self.assertEqual(len(self.result["drafts"]), 100)
        self.assertEqual(len(self.result["evidence"]), 737)
        self.assertEqual(self.result["located_blocks"], 572)
        for q in self.result["drafts"]:
            self.assertEqual(q["status"], "diagnostic_only")
            key = q["evidence_ids"][0]
            e = self.result["evidence"][key]
            self.assertEqual(
                e["source_text"][slice(*q["span"])], q["expected_answer"]["verbatim"]
            )
            self.assertEqual(q["expected_answer"]["currency"], "unknown")
            self.assertIsNone(q["dependencies"]["value_role"])
        a, b = self.bindings[:2]
        with self.assertRaises(ValueError):
            span_check(
                self.result["evidence"][a["evidence_ids"][0]]["source_text"],
                b["span"],
                b["raw"],
            )

    def test_tables_and_uncovered(self):
        tables = self.result["table_audit"]
        self.assertEqual(len(tables), 29)
        cells = [c for t in tables.values() for c in t["cells"]]
        self.assertTrue(any(c["cited"] for c in cells))
        self.assertTrue(any(not c["cited"] for c in cells))
        for key in tables:
            self.assertIn("notes", self.result["evidence"][key]["table_context"])
            self.assertIn("footnotes", self.result["physical_blocks"][key])
        self.assertTrue(
            any(self.result["physical_blocks"][k]["footnotes"] for k in tables)
        )
        self.assertEqual(len(self.result["audit_uncovered"]), 699)

    def test_aggregate_label_and_granularity_guard(self):
        for label in ("O9", "O９", "business_blind", "holdout", "盲测"):
            with self.assertRaises(ValueError):
                guard_batch([self.bindings, {label: self.docs}])
        with self.assertRaises(ValueError):
            generic("厂商型号实例")

    def test_reference_search(self):
        self.assertTrue(self.result["references"])
        for hit in self.result["references"]:
            self.assertEqual(hit["hop"], 2)
            self.assertEqual(hit["expanded_titles"], 127)
            self.assertFalse(hit["complete"])
            self.assertNotEqual(hit["status"], "not_found_in_corpus")
        # Exhaustiveness here is relative to the actual package, never the 230 corpus.
        pool = self.result["evidence"]
        seeds = {
            k: v
            for k, v in pool.items()
            if v["document_sha256"] == self.docs[0]["document_sha256"]
        }
        rest = {k: v for k, v in pool.items() if k not in seeds}
        term = self.bindings[-1]["raw"]
        self.assertEqual(search([term], seeds, rest, pool)["status"], "candidate")
        terms = [self.bindings[0]["raw"], term]
        self.assertEqual(
            search(terms, seeds, rest, pool)["status"], "not_found_in_corpus"
        )
        self.assertEqual(search(terms, seeds, {}, pool)["status"], "search_incomplete")

    def test_real_manifest_locations(self):
        # Offline coordinate audit only. Never treats index membership as approval.
        from src.ontology.contracts import Unit

        ix = self.root / "indexes"
        manifest = lines(ix / "ontology_manifest.jsonl")
        chunks = {
            x["chunk_id"]: x
            for x in lines(ix / "chunk_manifest.jsonl")
            if x["tier"] == "strict_pass"
        }
        pages = {}
        counts = Counter()
        for entry in manifest:
            chunk = chunks[entry["chunk_id"]]
            (unit,) = [u for u in chunk["units"] if u["id"] == entry["unit_id"]]
            self.assertEqual(unit["sources"], entry["sources"])
            parsed = Unit.model_validate_json(json.dumps(unit))
            key = entry["doc_id"]
            if key not in pages:
                path = self.root / "docs" / key / "runs" / entry["run_id"]
                pages[key] = read(path / "parsed/structured_content.json")["pages"]
            for src in parsed.sources:
                ev = src.evidence
                quote = unit["source_text"][slice(*src.span)]
                if quote.strip():
                    self.assertTrue(
                        checked_anchors(
                            dict(unit=unit, source_text=unit["source_text"]),
                            src.span,
                            quote,
                        )
                    )
                block_at(
                    pages[key],
                    dict(
                        page_idx=ev.page_idx,
                        block_idx=ev.block_idx,
                        physical_page=src.physical_page,
                        block_path=src.block,
                        bbox=list(ev.bbox),
                    ),
                )
            counts[key] += 1
        self.assertEqual((len(counts), counts.total()), (7, 313))
