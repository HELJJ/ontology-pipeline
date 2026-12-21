import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pipeline, stages, reason, blocked, joint, base } from "./model.ts";

test("stage order and independent targets", () => {
  assert.deepEqual(pipeline("cq"), ["cq"]);
  assert.deepEqual(pipeline("terms"), ["terms"]);
  assert.deepEqual(pipeline("export"), stages);
  assert.deepEqual(pipeline("validation"), stages.slice(0, -1));
  assert.ok(reason([], "cq"));
});
test("workbench API has no browser-provided permission or export path", () => {
  const spec = JSON.parse(
    readFileSync(
      new URL("../../../workbench-api/openapi.json", import.meta.url),
      "utf8",
    ),
  );
  assert.deepEqual(
    Object.keys(spec.components.schemas.BuildInput.properties).sort(),
    ["documents", "target"],
  );
  assert.deepEqual(
    spec.components.schemas.BuildInput.properties.target.enum,
    stages,
  );
  assert.deepEqual(
    spec.paths[base + "/{key}/files/{name}"].get.parameters.map((p) => p.name),
    ["key", "name"],
  );
});
test(
  "real U7 approval and pending gates",
  { skip: !process.env.O8_DOCS },
  () => {
    const docs = JSON.parse(readFileSync(process.env.O8_DOCS, "utf8")).items;
    const approved = docs.find((d) => d.id.startsWith("7b181bb8"));
    const pending = docs.find((d) => d.id.startsWith("c4d032c8"));
    assert.equal(approved.version, 2);
    assert.equal(joint(approved), 7);
    assert.equal(blocked(approved), "");
    assert.equal(reason([approved], "cq"), "");
    assert.ok(reason([approved], "terms"));
    assert.ok(reason([approved], "export"));
    assert.ok(blocked(pending));
    assert.ok(reason([pending, approved], "cq"));
  },
);
