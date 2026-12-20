"""M7 gate regression against real archived PDFs and physical MinerU outputs."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.review_semantic_samples import physical_samples
from scripts.run_step1_parse import OUT, SAMPLES, load
from src.common.schemas import Document
from src.step1_ingest.processing.quality_checker import check_quality
from src.step1_ingest.processing.quality_gate import LEVEL, check_gate, inspect_units
from src.step1_ingest.processing.semantic_units import project, read_units
from src.step1_ingest.processing.structure_builder import analyze
from src.step1_ingest.processing.text_cleaner import clean_with_log

BENCHMARK = Path(os.environ.get("M5_BENCHMARK", "data/benchmark"))
PAPER, STANDARD = [s[1] for s in SAMPLES]


class QualityGate(unittest.TestCase):
    def audit(self, gate, counts):
        raw, groups = gate["raw"], gate["groups"]
        self.assertEqual((len(raw), len(groups)), counts)
        self.assertEqual((gate["raw_count"], gate["group_count"]), counts)
        self.assertCountEqual(
            [i for g in groups for i in g["members"]], range(len(raw))
        )
        for g in groups:
            items = [raw[i] for i in g["members"]]
            self.assertEqual(g["risk"], max((i["risk"] for i in items), key=LEVEL.get))
            for item in items:
                self.assertEqual(g["anchor"], item["anchor"])
                for k in ("locations", "unit_ids", "purposes"):
                    for value in item[k]:
                        self.assertIn(value, g[k])

    @unittest.skipUnless(
        all(
            (out / "m6" / key / "semantic_units.json").exists()
            for out in (OUT, OUT / "v2")
            for key in (PAPER, STANDARD)
        ),
        "Both real offline runs required",
    )
    def test_modes_and_boundaries(self):
        for out, other, mode in ((OUT, OUT / "v2", "legacy"), (OUT / "v2", OUT, "v2")):
            for key in (PAPER, STANDARD):
                folder = out / "m6" / key
                data = load(folder / "semantic_units.json")
                if "cleaner_mode" not in data:
                    self.skipTest("Regenerate M6 with mode marker")
                path = out / "m7" / key / "quality_report.json"
                report = load(path)
                g = report["gate"]
                self.assertEqual(g["cleaner_mode"], mode)
                self.assertEqual(
                    [i["detail"] for i in g["raw"] if i["module"] == "M7"],
                    report["issues"],
                )
                self.audit(
                    g,
                    ((42 if mode == "legacy" else 43), 25)
                    if key == PAPER
                    else (19, 12),
                )
                self.assertEqual(g["risk_counts"], {"low": g["group_count"]})
                self.assertEqual(
                    g["checked_units"]["condition_negation"], 20 if key == PAPER else 79
                )
                self.assertEqual(
                    g["checked_units"]["quantity_unit"], 33 if key == PAPER else 108
                )
                boundaries = {
                    tuple(i["anchor"]): i
                    for i in g["groups"]
                    if i["family"] == "boundary"
                }
                if key == PAPER:
                    self.assertEqual(
                        g["purposes"]["terms"]["reasons"], ["no_ready_units"]
                    )
                    # Same previous block, two distinct targets and outcomes.
                    for target in (3, 9):
                        self.assertIn(
                            ("/pages/2/blocks/18", f"/pages/3/blocks/{target}"),
                            boundaries,
                        )
                    self.assertEqual(
                        sum(i["family"] == "printed_jump" for i in g["groups"]), 2
                    )
                else:
                    table = boundaries["/pages/4/blocks/17", "/pages/5/blocks/1"]
                    self.assertEqual(
                        {g["raw"][i]["code"] for i in table["members"]},
                        {"continued_table", "continuation_unverified", "table"},
                    )
                for name, n in zip(
                    ("terms", "rag", "cq"),
                    (0, 35, 35) if key == PAPER else (9, 114, 82),
                    strict=True,
                ):
                    decision = g["purposes"][name]
                    self.assertEqual(decision["decision"], "pass" if n else "block")
                    self.assertEqual(len(decision["released"]), n)
                    self.assertEqual(
                        decision["released"],
                        [u["id"] for u in read_units(folder, path, name)],
                    )
                with self.assertRaises(ValueError):
                    read_units(folder, other / "m7" / key / path.name, "rag")
                doc = Document.model_validate_json(
                    (folder / "structured.json").read_bytes()
                )
                for root, artifact in (
                    (None, data),
                    (OUT / "m3" / key, None),
                    (
                        OUT / "m3" / key,
                        load(other / "m6" / key / "semantic_units.json"),
                    ),
                ):
                    denied = check_gate(doc, root, artifact, mode)["gate"]
                    self.assertTrue(
                        all(
                            v["decision"] == "block" and not v["released"]
                            for v in denied["purposes"].values()
                        )
                    )

    @unittest.skipUnless(
        (OUT / "m6" / PAPER / "structured.json").exists(), "Real M6 required"
    )
    def test_cli_terms(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.step1_ingest.processing.quality_checker",
                    OUT / "m6" / PAPER / "structured.json",
                    "--doc-dir",
                    OUT / "m3" / PAPER,
                    "--purpose",
                    "terms",
                    "--output-dir",
                    tmp,
                ],
                check=False,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            gate = load(Path(tmp) / "quality_report.json")["gate"]
            self.assertEqual(gate["purposes"]["terms"]["decision"], "block")
            self.assertEqual(gate["purposes"]["rag"]["decision"], "pass")

    @unittest.skipUnless(
        (BENCHMARK / "inventory.json").exists() and (OUT / "m1.json").exists(),
        "Real benchmark required",
    )
    def test_physical_packages(self):
        counts = []
        for name, original in physical_samples(BENCHMARK, OUT):
            for mode in ("legacy", "v2"):
                clean, log = clean_with_log(original, mode)
                doc, review = analyze(clean)
                data = project(doc, review)
                gate = inspect_units(
                    doc, data, check_quality(doc), original, log, review=review
                )
                expected = {
                    "S02": (75 if mode == "legacy" else 76, 34),
                    "S04": (17, 8),
                    "S05": (20, 10),
                    "S06": (13, 5),
                }[name[:3]]
                self.audit(gate, expected)
                self.assertTrue(
                    all(
                        v["decision"] == "block" and "source_unchecked" in v["reasons"]
                        for v in gate["purposes"].values()
                    )
                )
                self.assertGreater(gate["risk_counts"]["medium"], 0)
                if name.startswith("S02"):
                    self.assertEqual(
                        sum(
                            g["family"] == "missing_section_parent"
                            for g in gate["groups"]
                        ),
                        4,
                    )
                    self.assertIn("unpaired_resume", gate["purposes"]["rag"]["reasons"])
                counts.append(gate["group_count"])
        self.assertEqual(counts, [34, 34, 8, 8, 10, 10, 5, 5])
