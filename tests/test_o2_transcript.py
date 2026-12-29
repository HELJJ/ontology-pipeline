"""Test only the retained, real, explicitly delegated decision on the isolated host."""

import os
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path

from src.ontology.o1_lite import read
from src.ontology.o2 import reviewed, time
from src.ontology.o2_bridge import validate_config
from src.ontology.o2_transcript import mapping, transcribe, validate
from src.ontology.o3 import digest
from src.ontology.o3_lite import evidence, lock, replay, start


@unittest.skipUnless(os.getenv("O2_TRANSCRIPT"), "needs real delegated decision")
class Conversation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["O2_TRANSCRIPT"])
        cls.out = cls.root / "recorded"
        cls.event = read(cls.out / "event.json")
        cls.plans = read(cls.root / "batch/plans.json")
        cls.minimum = read(cls.root / "batch/minimum.json")
        cls.receipt = read(cls.out / "receipt.json")
        pins = cls.event["source"]["inputs"]
        cls.data, cls.units = evidence(cls.root / "evidence", pins["snapshot_id"])
        cls.candidate = replay(
            cls.data, cls.out, cls.out / "candidate.json", pins["registry_digest"]
        )
        cls.draft = read(cls.root / "draft.json")

    def test_repeat(self):
        original = {p: p.stat().st_mtime_ns for p in self.out.iterdir()}
        self.assertEqual(
            transcribe(
                self.root / "decision-source.json",
                self.root / "evidence",
                self.root / "batch",
                self.root / "cut2/candidate.json",
                self.out,
            ),
            self.receipt,
        )
        self.assertEqual(
            original, {p: p.stat().st_mtime_ns for p in self.out.iterdir()}
        )
        self.assertEqual(self.receipt["event_digest"], digest(self.event))
        self.assertEqual(self.receipt["candidate_id"], self.candidate["candidate_id"])
        self.assertEqual(self.receipt["pending"], 600)

    def test_review_scope(self):
        self.assertEqual(self.minimum.keys(), self.event["items"].keys())
        self.assertEqual(
            Counter(x["part"] for x in self.event["items"].values()),
            {"terms": 6, "unit_rules": 1, "value_normalization": 2},
        )
        self.assertFalse(self.event["independently_signed"])
        self.assertNotEqual(
            self.event["source"]["reviewer"], self.event["source"]["recorder"]
        )
        self.assertFalse(self.candidate["approved"]["aliases"])

    def test_evidence_and_conditions(self):
        draft = start(
            self.data,
            self.units,
            self.candidate,
            self.plans,
            None,
            None,
            transcript=self.event,
        )
        self.assertEqual(digest(self.draft), digest(draft))
        self.assertFalse(draft["discovery"])
        self.assertFalse(draft["missing"])
        self.assertEqual(len(draft["proposals"]), 2)
        for q in draft["proposals"]:
            p = q["binding"]
            self.assertEqual(q["status"], "pending")
            self.assertEqual(p["exception_state"], "unknown")
            self.assertEqual(p["condition_state"], "unknown")
            self.assertIsNone(q["condition_key"][3])
            self.assertEqual(len(q["condition_key"][4]), 2)
            self.assertEqual(q["anchors"][0]["block"], "/pages/7/blocks/3")
            self.assertEqual(
                q["expected_answer"]["verbatim"],
                self.units[p["unit_id"]]["source_text"][slice(*p["span"])],
            )
            interval = q["expected_answer"]["deviation_mm"]
            self.assertTrue(interval["include_upper"] and interval["include_lower"])
            self.assertEqual(
                [interval["lower"], interval["upper"]],
                self.event["source"]["intervals"][p["parameter_or_action"]],
            )
            self.assertIn(self.event["source"]["timing"], q["question"])
            self.assertIn(self.event["source"]["scope"], p["qualifiers"])

    def test_changed_recorder(self):
        row = deepcopy(self.candidate["approved"]["terms"][0])
        row["review"]["transcription"]["recorder"] = row["review"]["reviewer"]
        with self.assertRaisesRegex(ValueError, "review mismatch"):
            reviewed(self.data["snapshot_id"], row, time(self.candidate["cutoff"]))

    def test_event_tamper(self):
        event = deepcopy(self.event)
        event["source"]["decision"] = ""
        with self.assertRaisesRegex(ValueError, "drift"):
            validate(event, self.candidate, self.plans)

    def test_unconfirmed_exception(self):
        plans = deepcopy(self.plans)
        plans[0]["exception"] = plans[0]["qualifiers"][:1]
        with self.assertRaisesRegex(ValueError, "unconfirmed interpretation"):
            mapping(self.event["source"], plans, self.minimum)

    def test_extra_row(self):
        with self.assertRaisesRegex(ValueError, "unexpected review extent"):
            mapping(self.event["source"], self.plans + self.plans[:1], self.minimum)

    def test_without_event(self):
        with self.assertRaisesRegex(ValueError, "transcription evidence"):
            start(self.data, self.units, self.candidate, self.plans, None, None)

    def test_no_group_authority(self):
        with self.assertRaisesRegex(ValueError, "cannot authorize"):
            lock(self.draft, self.units, self.candidate, None, None, None)
        with self.assertRaisesRegex(ValueError, "no formal group approval"):
            validate_config({"o2_candidate": self.candidate})
