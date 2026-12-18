"""Offline integration checks. No fabricated files or remote requests."""

import unittest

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
        for (_, key, _, pages), expected in zip(SAMPLES, (23, 12)):
            path = OUT / "m7" / key / "quality_report.json"
            if not path.is_file():
                self.skipTest("Real M7 output required")
            doc = Document.model_validate_json(
                (OUT / "m6" / key / "structured.json").read_bytes()
            )
            result = load(path)
            self.assertEqual(result, check_quality(doc, OUT / "m3" / key))
            self.assertTrue(result["source_verified"])
            self.assertEqual(result["pages"], pages)
            self.assertEqual(result["counts"], {"WARNING": expected})
