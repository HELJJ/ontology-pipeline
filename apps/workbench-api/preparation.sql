-- M5–M7 runs separately from remote parsing and human revision jobs.
CREATE TABLE preparations(
 document_id TEXT NOT NULL, result_sha256 TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','ready','failed')),
 artifacts BLOB, checksum TEXT, error TEXT,
 PRIMARY KEY(document_id,result_sha256),
 FOREIGN KEY(document_id,result_sha256) REFERENCES candidates,
 CHECK(status != 'ready' OR (artifacts IS NOT NULL AND checksum IS NOT NULL))
);
INSERT INTO preparations(document_id,result_sha256)
 SELECT document_id,result_sha256 FROM candidates WHERE task_id IS NOT NULL;
PRAGMA user_version=2;
