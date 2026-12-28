"""Durable, single-consumer preparation of a verified review baseline."""

import json
import logging
import sqlite3
from contextlib import closing
from stream_hash import file_digest
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread

from fastapi import HTTPException

from rebuild import analyze, clean_with_log, fingerprint, normalize, project
from samples import assemble, check
from src.step1_ingest.processing.quality_gate import check_gate
from upload import Preparation

log = logging.getLogger("uvicorn.error.preparation")
WHERE = " WHERE document_id=? AND result_sha256=?"


def build(row):
    root = Path(row["archive_path"])
    original = normalize(root)
    check(original.document_sha256 == row["document_id"])
    check(original.result_sha256 == row["result_sha256"])
    check(original.page_count == row["pages"])
    cleaned, changes = clean_with_log(original, "v2")
    structured, review = analyze(cleaned)
    units = project(structured, review)
    units["cleaner_mode"] = "v2"
    # First publication must replay the unedited archive, including M6 projection.
    report = check_gate(structured, root, units, "v2")
    check(report["source_verified"])
    check(
        not any(
            g["family"] in {"pipeline_mismatch", "semantic_mismatch"}
            for g in report["gate"]["groups"]
        )
    )
    return json.dumps(
        {
            "cleaned": cleaned.model_dump(mode="json"),
            "log": changes,
            "structured": structured.model_dump(mode="json"),
            "review": review,
            "units": units,
            "report": report,
        },
        ensure_ascii=False,
        allow_nan=False,
    ).encode()


def baseline(row, blob):
    data = json.loads(blob)
    report = data["report"]
    gate = report["gate"]
    check(report["result_sha256"] == row["result_sha256"])
    check(report["pages"] == row["pages"])
    check(data["log"]["cleaner_version"] == "v2")
    check(gate["document_digest"] == fingerprint(data["structured"]))
    check(gate["semantic_digest"] == fingerprint(data["units"]))
    pdf = Path(row["pdf_path"])
    with pdf.open("rb") as stream:
        check(file_digest(stream, "sha256").hexdigest() == row["document_id"])
    sample = assemble(
        Path(row["archive_path"]),
        None,
        pdf,
        row["document_id"],
        "v2",
        data["cleaned"],
        data["log"],
        data["structured"],
        data["units"],
        report,
    )
    sample[0].name = row["name"]
    return sample


def load_ready(ledger, row):
    with closing(sqlite3.connect(ledger.path)) as db:
        blob, checksum = db.execute(
            "SELECT artifacts,checksum FROM preparations" + WHERE,
            (row["document_id"], row["result_sha256"]),
        ).fetchone()
    check(sha256(blob).hexdigest() == checksum)
    return baseline(row, blob)


class PreparationQueue:
    def __init__(self, ledger, versions):
        self.ledger = ledger
        self.versions = versions
        self.stop = Event()
        self.wake = Event()
        self.thread = Thread(target=self._work, name="prepare-review", daemon=True)

    def start(self):
        with self.ledger.transaction() as db:
            db.execute("UPDATE preparations SET status='queued' WHERE status='running'")
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join()

    def retry(self, key, digest):
        with self.ledger.transaction() as db:
            updated = db.execute(
                "UPDATE preparations SET status='queued',error=NULL"
                + WHERE
                + " AND status='failed'",
                (key, digest),
            )
            if not updated.rowcount:
                raise HTTPException(409, "仅可重试该版本失败的本地质检")
        self.wake.set()
        return Preparation(status="queued", error=None)

    def _claim(self):
        with self.ledger.transaction() as db:
            db.row_factory = sqlite3.Row
            row = db.execute("""SELECT p.document_id,p.result_sha256,a.pdf_path,a.pages,a.name,c.archive_path
                FROM preparations p JOIN candidates c USING(document_id,result_sha256)
                JOIN assets a USING(document_id) WHERE p.status='queued'
                ORDER BY p.rowid LIMIT 1""").fetchone()
            if row:
                db.execute(
                    "UPDATE preparations SET status='running'" + WHERE,
                    (row["document_id"], row["result_sha256"]),
                )
            return row

    def _work(self):
        while not self.stop.is_set():
            self.wake.clear()
            try:
                row = self._claim()
                if not row:
                    self.wake.wait()
                    continue
                key, digest = row["document_id"], row["result_sha256"]
                try:
                    blob = build(row)
                    sample = baseline(row, blob)
                    self._publish(key, digest, sample, blob)
                    log.info(
                        "review document=%s digest=%s quality=%s",
                        key,
                        digest,
                        sample[0].quality,
                    )
                except Exception as exc:
                    log.warning(
                        "preparation document=%s digest=%s failed=%s",
                        key,
                        digest,
                        type(exc).__name__,
                    )
                    with self.ledger.transaction() as db:
                        db.execute(
                            "UPDATE preparations SET status='failed',error=?"
                            + WHERE
                            + " AND status='running'",
                            (
                                "本地质检失败，请检查原件、归档和磁盘空间后重试",
                                key,
                                digest,
                            ),
                        )
            except sqlite3.Error as exc:
                log.warning("preparation storage unavailable: %s", type(exc).__name__)
                # Only one worker can own a running preparation. A full disk
                # may prevent even the failure update from committing.
                while not self.stop.wait(3):
                    try:
                        with self.ledger.transaction() as db:
                            db.execute(
                                "UPDATE preparations SET status='failed',error='无法写入质检结果，请释放磁盘空间后重试' WHERE status='running'"
                            )
                        break
                    except sqlite3.Error:
                        continue

    def _publish(self, key, digest, sample, blob):
        checksum = sha256(blob).hexdigest()
        with self.versions.lock:
            with self.ledger.transaction() as db:
                if not db.execute(
                    "UPDATE preparations SET status='ready',artifacts=?,checksum=?,error=NULL"
                    + WHERE
                    + " AND status='running'",
                    (blob, checksum, key, digest),
                ).rowcount:
                    return
                # Never replace a human selection or a revision head.
                if db.execute(
                    "INSERT OR IGNORE INTO active_results VALUES(?,?)", (key, digest)
                ).rowcount:
                    db.execute(
                        """INSERT INTO activations(document_id,result_sha256,base_result_sha256,
                               base_version,actor,reason) VALUES(?,?,NULL,0,'system','首次完成本地质检')""",
                        (key, digest),
                    )
                active = self.ledger.active(db, sample)
            if active:
                self.versions.reviews[key] = sample
