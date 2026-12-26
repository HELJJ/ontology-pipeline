-- Run under BEGIN IMMEDIATE, including the original unversioned ledger.
CREATE TABLE IF NOT EXISTS heads(batch TEXT PRIMARY KEY, state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, batch TEXT NOT NULL, event TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS history ON events(batch,seq);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, batch TEXT NOT NULL, job TEXT NOT NULL, artifacts BLOB);
UPDATE events SET event=json_set(event,'$.command.result_sha256',substr(batch,66))
 WHERE json_type(event,'$.command.result_sha256') IS NULL;

CREATE TABLE assets(
 document_id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, pdf_path TEXT NOT NULL,
 byte_size INTEGER NOT NULL, pages INTEGER NOT NULL, origin TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE batches(id TEXT PRIMARY KEY, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE batch_items(
 batch_id TEXT NOT NULL REFERENCES batches, position INTEGER NOT NULL,
 name TEXT NOT NULL, document_id TEXT REFERENCES assets, disposition TEXT NOT NULL,
 error TEXT, PRIMARY KEY(batch_id, position)
);
CREATE TABLE parse_tasks(
 id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES assets, batch_id TEXT REFERENCES batches,
 status TEXT NOT NULL, route TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 0, error TEXT, result_sha256 TEXT
);
CREATE UNIQUE INDEX one_active_parse ON parse_tasks(document_id)
 WHERE status NOT IN ('failed','cancelled','succeeded');
CREATE TABLE attempts(
 task_id TEXT NOT NULL REFERENCES parse_tasks, number INTEGER NOT NULL,
 status TEXT NOT NULL, remote_id TEXT, request_key TEXT UNIQUE NOT NULL,
 started_at TEXT NOT NULL, finished_at TEXT, error TEXT, progress INTEGER,
 PRIMARY KEY(task_id,number)
);
CREATE TABLE candidates(
 document_id TEXT NOT NULL REFERENCES assets, result_sha256 TEXT NOT NULL,
 task_id TEXT REFERENCES parse_tasks, archive_path TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(document_id,result_sha256)
);
CREATE TRIGGER immutable_candidate BEFORE UPDATE ON candidates
 BEGIN SELECT RAISE(ABORT,'immutable candidate'); END;
CREATE TRIGGER retain_candidate BEFORE DELETE ON candidates
 BEGIN SELECT RAISE(ABORT,'immutable candidate'); END;
CREATE TRIGGER no_candidate_replace BEFORE INSERT ON candidates
 WHEN EXISTS(SELECT 1 FROM candidates WHERE document_id=NEW.document_id AND result_sha256=NEW.result_sha256)
 BEGIN SELECT RAISE(ABORT,'duplicate candidate'); END;
CREATE TABLE active_results(
 document_id TEXT PRIMARY KEY NOT NULL, result_sha256 TEXT NOT NULL,
 FOREIGN KEY(document_id,result_sha256) REFERENCES candidates
);
CREATE TABLE activations(
 seq INTEGER PRIMARY KEY, document_id TEXT NOT NULL, result_sha256 TEXT NOT NULL,
 base_result_sha256 TEXT, base_version INTEGER NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(document_id,result_sha256) REFERENCES candidates
);
PRAGMA user_version=1;
