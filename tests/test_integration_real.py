"""Offline integration checks. No fabricated files or remote requests."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_step1_parse
from scripts.run_step1_parse import (
    CORPUS,
    M2,
    ORIGIN,
    OUT,
    SAMPLES,
    MinerUClient,
    ParseError,
    load,
    publish,
    verified_digest,
)
from src.common.schemas import Document
from src.step1_ingest.processing.quality_checker import check_quality
from src.step1_ingest.processing.semantic_units import read_units
from tests.cleaner_artifacts import saved_mode, saved_roots


@unittest.skipUnless(
    all(
        (CORPUS / name).is_file()
        and (OUT / f"{key}.receipt.json").is_file()
        and (M2 / key / "record.json").is_file()
        for name, key, _, _ in SAMPLES
    ),
    "Real M2 outputs and independent MinerU receipts required",
)
class IntegrationChecks(unittest.TestCase):
    def test_cleaner_outputs_do_not_overwrite_each_other(self):
        for (name, key, _, _), order, warnings in zip(
            SAMPLES,
            [("legacy", "v2"), ("v2", "legacy")],
            [{"legacy": 23, "v2": 14}, {"legacy": 12, "v2": 12}],
            strict=True,
        ):
            digest = verified_digest(CORPUS / name, M2 / key, False)
            with (
                tempfile.TemporaryDirectory(dir=OUT) as tmp,
                patch.object(run_step1_parse, "OUT", Path(tmp)),
            ):
                first = {}
                for mode in order:
                    result = run_step1_parse.downstream(M2 / key, digest, {}, mode)
                    self.assertEqual(result["counts"], {"WARNING": warnings[mode]})
                    target = Path(tmp) if mode == "legacy" else Path(tmp) / "v2"
                    self.assertEqual(saved_mode(target / "m5", [key]), mode)
                    for path, original in first.items():
                        self.assertEqual(path.read_bytes(), original, path)
                    for stage in ("m5", "m6", "m7"):
                        files = list((target / stage / key).glob("*.json"))
                        self.assertTrue(files, stage)
                        first.update({p: p.read_bytes() for p in files})

    def test_digest_gate(self):
        client = MinerUClient()
        for name, key, _, _ in SAMPLES:
            # A mismatch must stop before even checking the server configuration.
            other = next(k for _, k, _, _ in SAMPLES if k != key)
            with self.assertRaisesRegex(ParseError, "outside approved"):
                client.parse(CORPUS / name, expected_sha256=other, resume_only=True)

    def test_existing_m2_is_protected(self):
        client = MinerUClient()
        client.url = ORIGIN
        for name, key, _, _ in SAMPLES:
            record = M2 / key / "record.json"
            before = record.read_bytes()
            with self.assertRaisesRegex(ParseError, "Result already exists"):
                client.parse(CORPUS / name, expected_sha256=key, resume_only=True)
            self.assertEqual(record.read_bytes(), before)

    def test_archive(self):
        dest = OUT / "m3"
        digests = {
            key: verified_digest(CORPUS / name, M2 / key, False)
            for name, key, _, _ in SAMPLES
        }
        for key, digest in digests.items():
            doc = dest / key / "normalized/document.json"
            if not doc.is_file():
                self.skipTest("Real M4 output required")
            before = doc.read_bytes()
            other = next(d for k, d in digests.items() if k != key)
            with self.assertRaisesRegex(ValueError, "ZIP SHA256 mismatch"):
                publish(M2 / key, dest, other)
            self.assertEqual(publish(M2 / key, dest, digest)["status"], "unchanged")
            self.assertEqual(doc.read_bytes(), before)

    def test_saved_quality(self):
        for output in saved_roots(OUT):
            mode = saved_mode(output / "m5", [sample[1] for sample in SAMPLES])
            expected = {"legacy": (23, 12), "v2": (14, 12)}[mode]
            for (_, key, _, pages), warnings, counts in zip(
                SAMPLES, expected, [(0, 35, 35), (9, 114, 82)], strict=True
            ):
                with self.subTest(output=output, mode=mode, key=key):
                    path = output / "m7" / key / "quality_report.json"
                    m6 = output / "m6" / key
                    doc = Document.model_validate_json(
                        (m6 / "structured.json").read_bytes()
                    )
                    result = load(path)
                    self.assertEqual(
                        {k: v for k, v in result.items() if k != "gate"},
                        check_quality(doc, OUT / "m3" / key),
                    )
                    self.assertTrue(result["source_verified"])
                    self.assertEqual(result["pages"], pages)
                    self.assertEqual(result["counts"], {"WARNING": warnings})
                    self.assertEqual(
                        tuple(
                            len(read_units(m6, path, p)) for p in ("terms", "rag", "cq")
                        ),
                        counts,
                    )
