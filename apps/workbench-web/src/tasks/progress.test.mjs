import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { apiRoot } from "../contract.ts";
import {
  actions,
  elapsed,
  request,
  singleScope,
  stages,
  taskQuery,
  terminal,
} from "./progress.ts";

const spec = JSON.parse(
  readFileSync(
    new URL("../../../workbench-api/openapi.json", import.meta.url),
    "utf8",
  ),
);
const schemas = spec.components.schemas;

test("all frozen stages are labelled and actions respect terminal states", () => {
  assert.deepEqual(
    actions("failed", { error: "提交结果未确认", attempts: [] }),
    ["recover"],
  );
  const statuses = schemas.ParseTask.properties.status.enum;
  assert.deepEqual(Object.keys(stages), statuses);
  assert.deepEqual(statuses.filter(terminal), [
    "cancelled",
    "succeeded",
    "failed",
  ]);
  assert.deepEqual(
    statuses.filter((s) => actions(s).includes("retry")),
    ["cancelled", "failed"],
  );
  assert.deepEqual(
    statuses.filter((s) => actions(s).includes("recover")),
    ["failed"],
  );
  assert.deepEqual(
    statuses.filter((s) => actions(s).includes("cancel")),
    ["queued", "submitting", "running", "recovering"],
  );
  assert.deepEqual(
    new Set(statuses.flatMap((s) => actions(s))),
    new Set(schemas.TaskAction.properties.action.enum),
  );
});

test("only one scoped task may auto-open, never a filtered multi-file batch", () => {
  assert.equal(singleScope(undefined, false, 1), false);
  assert.equal(singleScope(undefined, true, 1), true);
  assert.equal(singleScope(2, true, 1), false);
  assert.equal(singleScope(1, false, 1), true);
  assert.equal(singleScope(1, false, 2), false);
  assert.equal(singleScope(1, false, 0), false);
});

test("task queries use contract filter names and omit empty filters", () => {
  const params = spec.paths[apiRoot + "/tasks"].get.parameters.map(
    (p) => p.name,
  );
  const query = new URLSearchParams(
    taskQuery(params[0], params[1], 0, 20).split("?")[1],
  );
  assert.deepEqual([...query.keys()].sort(), [
    "batch_id",
    "document_id",
    "limit",
    "offset",
  ]);
  for (const name of query.keys()) assert.ok(params.includes(name));
  assert.equal(taskQuery("", "", 0, 20), "/tasks?offset=0&limit=20");
});

test("duration handles hour boundaries and inconsistent clocks", () => {
  assert.equal(elapsed(0, 3661000), "1 小时 1 分 1 秒");
  assert.equal(elapsed(1, 0), "—");
});

test(
  "isolated integrated API lists real tasks",
  { skip: process.env.WB_API_PORT !== "8557" },
  async () => {
    const url = "http://127.0.0.1:8557" + apiRoot + taskQuery("", "", 0, 20);
    const result = await request(url, new AbortController().signal);
    assert.ok(
      Array.isArray(result.items) && result.total >= result.items.length,
    );
  },
);
