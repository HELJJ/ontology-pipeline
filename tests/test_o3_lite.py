"""Real pilot only. Exercise evidence and refusal paths, never invent approval."""

import json
import os
import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.o2_decisions import record
from src.ontology.o1_lite import read
from src.ontology.o3 import digest
from src.ontology.o3_lite import (
    approval,
    check_plan,
    evidence,
    identity,
    immutable,
    preflight,
    replay,
    start,
    time,
)


@unittest.skipUnless(
    os.getenv("O3_LITE"), "requires retained 230 pilot and pending review"
)
class Lite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["O3_LITE"])
        cls.folder = cls.root / "batch"
        cls.sheet = read(cls.folder / "decisions.json")
        cls.data, cls.units = evidence(cls.root / "evidence", cls.sheet["snapshot_id"])
        cls.candidate = replay(
            cls.data,
            cls.folder,
            cls.root / "cut2/candidate.json",
            cls.sheet["registry_digest"],
        )
        cls.plans = read(cls.folder / "plans.json")

    def test_gate(self):
        report = preflight(self.data, self.units, self.candidate, self.plans)
        self.assertEqual(
            report["issues"], ["no_approved_o2_terms", "no_supported_scope"]
        )
        self.assertEqual(len(self.units), 270)
        self.assertNotIn("config_set_version", report["target"])
        self.assertEqual(sorted(map(len, report["missing"].values())), [7, 7])
        self.assertEqual(
            set().union(*report["missing"].values()), self.sheet["items"].keys()
        )

    def test_batch(self):
        items = read(self.folder / "minimum.json")
        self.assertEqual(digest(items), self.sheet["minimum_digest"])
        self.assertEqual(len(items), 9)
        for key, row in items.items():
            self.assertEqual(identity(row["item"]), key)
            ev = row["evidence"]
            self.assertEqual(
                self.units[ev["unit_id"]]["source_text"][slice(*ev["span"])],
                ev["quote"],
            )
            self.assertTrue(ev["anchors"])
            self.assertEqual(row["item"]["status"], "pending")

    def test_cannot_start_empty(self):
        with self.assertRaisesRegex(ValueError, "no_approved_o2_terms"):
            start(self.data, self.units, self.candidate, self.plans, None, None)

    def test_no_decisions(self):
        sheet = self.folder / "decisions.json"
        with TemporaryDirectory() as td:
            out = Path(td) / "reviewed"
            with self.assertRaisesRegex(ValueError, "no human decisions"):
                record(self.folder, sheet, sha256(sheet.read_bytes()).hexdigest(), out)
            self.assertFalse(out.exists())

    def test_no_unpinned_approval(self):
        with self.assertRaisesRegex(ValueError, "approval digest mismatch"):
            approval(
                self.folder / "decisions.json",
                self.sheet["minimum_digest"],
                {},
                time(self.candidate["cutoff"]),
            )

    def test_source_pin(self):
        with self.assertRaisesRegex(ValueError, "unpinned"):
            evidence(self.root / "evidence", self.sheet["registry_digest"])

    def test_mixed_candidate(self):
        with self.assertRaisesRegex(ValueError, "replay mismatch"):
            replay(
                self.data,
                self.folder,
                self.root / "cut1/candidate.json",
                self.sheet["registry_digest"],
            )

    def test_parent_notes(self):
        parents = list(
            map(json.loads, (self.folder / "parents.jsonl").read_bytes().splitlines())
        )
        self.assertEqual(len({x["elem_id"] for x in parents}), 16)
        self.assertEqual(len({x["evidence"]["unit_id"] for x in parents}), 8)
        for row in parents:
            self.assertIsNone(row["parent_dimension_id"])
            self.assertIn(row["value"], row["evidence"]["quote"])
        notes = list(
            map(json.loads, (self.folder / "tables.jsonl").read_bytes().splitlines())
        )
        self.assertEqual(sum(x["required"] for x in notes), 1)
        self.assertTrue(all("footnotes" in x for x in notes))

    def test_mutable_input(self):
        with TemporaryDirectory() as td:
            copy = Path(td) / "plans.json"
            copy.write_bytes((self.folder / "plans.json").read_bytes())
            with self.assertRaisesRegex(ValueError, "mutable input"):
                immutable(copy)

    def test_wrong_span(self):
        p = deepcopy(self.plans[0])
        p["span"][0] += 1
        with self.assertRaisesRegex(ValueError, "span"):
            check_plan(p, self.units)

    def test_cell_drift(self):
        p = deepcopy(self.plans[0])
        p["quantity"]["values"] = self.plans[1]["quantity"]["values"]
        with self.assertRaisesRegex(ValueError, "inspection cell drift"):
            check_plan(p, self.units)

    def test_excluded_notes(self):
        notes = list(
            map(
                json.loads,
                (self.folder / "excluded-notes.jsonl").read_bytes().splitlines(),
            )
        )
        self.assertEqual(len(notes), 2)
        for n in notes:
            self.assertTrue(n["excluded"])
            self.assertNotIn(n["unit_id"], self.units)
            self.assertIn("三车道", n["note"]["content"])

    def test_missing_timing(self):
        p = deepcopy(self.plans[0])
        p["dependencies"] = [d for d in p["dependencies"] if d["kind"] != "qualifier"]
        with self.assertRaisesRegex(ValueError, "missing qualifier"):
            check_plan(p, self.units)

    def test_scope_origin(self):
        p = deepcopy(self.plans[0])
        p["scope_from"] = p["unit_id"]
        with self.assertRaisesRegex(ValueError, "document applicability"):
            check_plan(p, self.units)

    def test_blind(self):
        p = deepcopy(self.plans[0])
        p["dataset"] = "盲集"
        with self.assertRaisesRegex(ValueError, "forbidden"):
            check_plan(p, self.units)
