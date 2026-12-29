"""Opt in with real local evidence and the original registered review directory."""

import os
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path

from src.ontology.o1_lite import PILOT, load, read
from src.ontology.o2 import _compile, diff, freeze, resolve_id, verify
from src.ontology.o2_bridge import validate_config
from src.ontology.o2_seeds import KINDS, PARTS, feedback
from src.ontology.o2_values import normalize
from src.ontology.o3 import guard_batch


@unittest.skipUnless(
    os.getenv("O2_SNAPSHOT") and os.getenv("O2_REVIEW"), "needs real pilot"
)
class Pilot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load(Path(os.environ["O2_SNAPSHOT"]))
        folder = Path(os.environ["O2_REVIEW"])
        cls.original = read(folder / "review.json")
        cls.ids = read(folder / "registry.json")

    def setUp(self):
        self.book = deepcopy(self.original)
        self.registry = self.ids.copy()

    def cut(self, **kwargs):
        return freeze(
            self.data, self.book, self.registry, "2026-12-29T14:22:00Z", **kwargs
        )

    def test_sources(self):
        units = self.data["units"]
        self.assertEqual(
            Counter(x["scope"]["document_sha256"] for x in units.values()),
            {k: n for _, n, k in PILOT.values()},
        )
        self.assertEqual(sum(x["unit"]["role"] == "table" for x in units.values()), 21)
        tables = [
            b for x in units.values() for b in x["blocks"] if b["type"] == "table"
        ]
        self.assertTrue(
            all(
                "footnotes" in b and "captions" in b and "<td" in b["content"]
                for b in tables
            )
        )
        self.assertTrue(
            any(
                "检查方法" in b["content"] and "+10，-5" in b["content"] for b in tables
            )
        )

    def test_repeat(self):
        a, pending = self.cut()
        self.assertEqual(len(pending), sum(len(self.book[k]) for k in PARTS))
        self.assertEqual(set(KINDS), {r["kind"] for r in self.book["terms"]})
        self.book["terms"].reverse()
        b, w = self.cut(previous=a)
        self.assertEqual((a, pending), (b, w))
        self.assertEqual(diff(a, b), [])
        self.assertFalse(a["dictionaries"])
        with self.assertRaises(ValueError):
            validate_config(
                {
                    "o2_candidate": a,
                    "o2_candidate_id": a["candidate_id"],
                    "o1_snapshot_id": a["snapshot_id"],
                }
            )

    def test_tamper(self):
        c, _ = self.cut()
        c["registry"].clear()
        with self.assertRaises(ValueError):
            verify(c)

    def test_duplicate(self):
        self.book["terms"].append(self.book["terms"][0])
        with self.assertRaises(ValueError):
            self.cut()

    def test_parent(self):
        val = next(r for r in self.book["terms"] if r["kind"] == "value")
        val["parent_dimension_id"] = val["elem_id"]
        with self.assertRaises(ValueError):
            self.cut()

    def test_required(self):
        self.book["required"] = [self.book["terms"][0]["elem_id"]]
        with self.assertRaises(ValueError):
            self.cut()

    def test_scope(self):
        self.book["aliases"][0]["scope"] = next(
            r["scope"] for r in self.book["terms"] if r["scope"]["role"] == "case"
        )
        with self.assertRaises(ValueError):
            self.cut()

    def test_guard(self):
        for label in ("盲集", "holdout", "O9"):
            with self.assertRaises(ValueError):
                guard_batch(label)

    def test_no_review(self):
        self.book["terms"][0]["status"] = "approved"
        with self.assertRaises(KeyError):
            self.cut()

    def test_feedback(self):
        c, _ = self.cut()
        uid = next(
            uid
            for uid, r in self.data["units"].items()
            if "二衬台车" in r["unit"]["text"]
        )
        eid = feedback(self.data, self.book, self.registry, uid, "object", "二衬台车")
        self.assertNotIn(eid, c["registry"])
        new, _ = self.cut(previous=c)
        self.assertIn(eid, new["registry"])
        self.assertFalse(new["dictionaries"])
        self.assertEqual(diff(c, new)[0]["status"], "compatible")
        self.assertEqual(diff(new, c)[0]["status"], "breaking")

    def test_duplicate_rule(self):
        ready = {p: [] for p in PARTS}
        ready["unit_rules"] = self.book["unit_rules"][:1] * 2
        with self.assertRaisesRegex(ValueError, "conflicting rule"):
            _compile(ready, self.ids, [])

    def test_alias_conflict(self):
        ready = {p: [] for p in PARTS}
        first, second = self.book["terms"][:2]
        self.assertEqual(first["scope"], second["scope"])
        ready["terms"] = [first, second]
        ready["aliases"] = [
            {
                "elem_id": first["elem_id"],
                "relation": "variant",
                "scope": first["scope"],
                "token": second["label"],
            }
        ]
        with self.assertRaisesRegex(ValueError, "alias conflict"):
            _compile(ready, self.ids, [])

    def test_missing_target(self):
        ready = {p: [] for p in PARTS}
        ids = list(self.ids)
        ready["redirects"] = [
            {"elem_id": ids[0], "action": "merge", "targets": [ids[1]]}
        ]
        with self.assertRaisesRegex(ValueError, "unapproved redirect target"):
            _compile(ready, self.ids, [])

    def test_id_reuse(self):
        self.book["terms"][0]["basis"] = self.book["terms"][1]["basis"]
        with self.assertRaises(ValueError):
            self.cut()

    def test_cycle_and_split_guards(self):
        ids = list(self.ids)
        ready = {p: [] for p in PARTS}
        ready["redirects"] = [
            {"elem_id": ids[0], "action": "merge", "targets": [ids[0]]}
        ]
        with self.assertRaisesRegex(ValueError, "cycle"):
            _compile(ready, self.ids, [])
        ready["redirects"][0].update(action="split", targets=ids[1:3])
        with self.assertRaisesRegex(ValueError, "manual split"):
            resolve_id({"approved": ready}, ids[0])

    def rules(self, op, symbol):
        return next(
            (r, u)
            for r in self.book["value_normalization"]
            for u in self.book["unit_rules"]
            if r["operator"] == op and u["token"] == symbol and u["scope"] == r["scope"]
        )

    def test_asymmetric(self):
        r, u = self.rules("asymmetric", "mm")
        interval = normalize(r, u, "length", r["token"].split("，"))
        self.assertEqual((interval["lower"], interval["upper"]), ("-5", "10"))
        with self.assertRaises(ValueError):
            normalize(r, u, "length", list(reversed(r["token"].split("，"))))

    def test_dimensions(self):
        r, u = self.rules("lt", "℃")
        interval = normalize(r, u, "temperature", [5])
        self.assertFalse(interval["include_upper"])
        with self.assertRaises(ValueError):
            normalize(r, u, "temperature_delta", [5])
        u["dimension"] = "length"
        with self.assertRaises(ValueError):
            self.cut()

    def test_range_requires_review(self):
        r, u = self.rules("range", "℃")
        with self.assertRaises(ValueError):
            normalize(r, u, "temperature", [5, 32])
