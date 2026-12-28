"""Exercise real copies only, on 230. Never edit the migrated store."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from filelock import FileLock, Timeout

from src.storage.fs_utils import DATA, LOCK, ROOT, atomic, encode, inventory, read
from src.storage.indexer import indexes, rebuild
from src.storage.jsonl_backend import publish_run
from src.storage.review_projector import append_history
from src.storage.store import JsonlBackend


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=DATA, prefix=".phase01-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "trial"
        self.backend = JsonlBackend(self.root, Path(self.tmp.name) / "backup")

    def copy(self, n):
        key = JsonlBackend().resolve_doc_id(legacy_index=n)
        dest = self.root / "docs" / key
        shutil.copytree(ROOT / "docs" / key, dest)
        return dest

    def test_conflict_and_atomicity(self):
        p = self.copy(14) / "current.json"
        before = p.read_bytes()
        with LOCK, self.assertRaises(Timeout):
            FileLock(LOCK.lock_file, timeout=0).acquire()
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            atomic(p, before)
        self.assertEqual(before, p.read_bytes())
        with self.assertRaises(ValueError):
            self.backend.set_current(p.parent.name, read(p), expected_prev_run_id=None)

    def test_real_review_and_switch(self):
        doc = self.copy(41)
        key = doc.name
        old = self.backend.get_current(key)["run_id"]
        baseline = next(
            x for x in self.backend.list_runs(key) if x["kind"] == "baseline"
        )["run_id"]
        self.assertTrue(self.backend.project_review(key)["needs_recheck"])
        self.backend.set_current(key, dict(run_id=baseline), expected_prev_run_id=old)
        self.assertFalse(self.backend.project_review(key)["needs_recheck"])
        self.backend.set_current(key, dict(run_id=old), expected_prev_run_id=baseline)
        self.assertTrue(self.backend.project_review(key)["needs_recheck"])
        self.assertFalse(indexes(self.root)["ontology_manifest.jsonl"])
        log = doc / "reviews.jsonl"
        with self.assertRaises(ValueError):
            append_history(log, [])
        strict = self.copy(14)
        rid = self.backend.get_current(strict.name)["run_id"]
        run = strict / "runs" / rid
        p = run / "parsed/structured_content.json"
        data = read(p)
        data["pages"][0]["blocks"][0]["content"] = ""
        atomic(p, encode(data))
        self.assertTrue(self.backend.project_review(strict.name)["needs_recheck"])
        with self.assertRaises(ValueError):
            indexes(self.root)

    def test_failed_run(self):
        doc = self.copy(14)
        before = read(doc / "current.json")
        run = doc / "runs" / before["run_id"]
        dest = self.root / "interrupted"
        with (
            patch("src.storage.jsonl_backend.put", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            publish_run(
                dest,
                read(run / "run.json"),
                {"units.jsonl": (run / "units.jsonl").read_bytes()},
            )
        self.assertEqual(
            read(dest / "runs" / run.name / "run.json")["status"], "failed"
        )
        self.assertFalse((dest / "current.json").exists())

    def test_clean_rebuild(self):
        shutil.copytree(ROOT / "docs", self.root / "docs")
        rebuild(self.root)
        self.assertEqual(inventory(self.root / "indexes"), inventory(ROOT / "indexes"))


if __name__ == "__main__":
    unittest.main()
