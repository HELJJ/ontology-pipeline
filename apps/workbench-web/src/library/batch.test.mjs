// Node 24: WB_TEST_PDF points at an original business PDF.
// WB_TEST_BATCH optionally points at a saved, unmodified POST /batches receipt.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { basename } from "node:path";
import { readFileSync } from "node:fs";
import { fingerprint, requests, sizeLabel } from "./batch.ts";

const path = process.env.WB_TEST_PDF;
test(
  "local content key agrees with SHA-256 of original PDF",
  { skip: !path },
  async () => {
    const bytes = readFileSync(path);
    const file = new File([bytes], basename(path));
    const digest = createHash("sha256").update(bytes).digest("hex");
    assert.equal(await fingerprint(file), digest);
    await assert.rejects(fingerprint(file, new Set([digest])), /相同内容/);
    assert.ok(
      sizeLabel(file.size).endsWith(
        file.size >= 1048576 ? "MB" : file.size >= 1024 ? "KB" : " B",
      ),
    );
  },
);
const receipt = process.env.WB_TEST_BATCH;
test(
  "only selected successful IDs, duplicate opt-in, one request per ID",
  { skip: !receipt },
  () => {
    const batch = JSON.parse(readFileSync(receipt, "utf8"));
    const selected = new Set(
      batch.items.map((i) => i.document_id).filter(Boolean),
    );
    assert.deepEqual(requests(batch, new Set(), "auto", true), []);
    for (const rerun of [false, true]) {
      const bodies = requests(batch, selected, "auto", rerun);
      const expected = new Set(
        batch.items
          .filter(
            (i) =>
              i.disposition === "created" ||
              (rerun && i.disposition === "duplicate"),
          )
          .map((i) => i.document_id),
      );
      assert.equal(bodies.length, expected.size);
      assert.deepEqual(new Set(bodies.map((b) => b.document_id)), expected);
      assert.ok(
        bodies.every((b) => b.batch_id === batch.id && b.engine === "auto"),
      );
    }
  },
);
