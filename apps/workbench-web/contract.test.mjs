import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { apiRoot, pdfBatch } from "./src/contract.ts";

const spec = JSON.parse(readFileSync("../workbench-api/openapi.json", "utf8"));
test("batch form uses repeated binary files", () => {
  const body = spec.paths[apiRoot + "/batches"].post.requestBody;
  const ref = body.content["multipart/form-data"].schema.$ref;
  const files = spec.components.schemas[ref.split("/").at(-1)].properties.files;
  assert.equal(files.items.format, "binary");
  assert.deepEqual([...pdfBatch([])], []);
  if (process.env.WB_TEST_PDF) {
    const pdf = new File(
      [readFileSync(process.env.WB_TEST_PDF)],
      "original.pdf",
      { type: "application/pdf" },
    );
    assert.deepEqual(pdfBatch([pdf, pdf]).getAll("files"), [pdf, pdf]);
  }
});
test("only MinerU can be selected", () => {
  assert.deepEqual(
    spec.components.schemas.ParseRequest.properties.engine.enum,
    ["auto", "mineru"],
  );
});
