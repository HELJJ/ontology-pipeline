import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  pipeline,
  stages,
  reason,
  blocked,
  joint,
  base,
  hasWaiver,
  effectiveReleased,
} from "./model.ts";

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

test("ontology consent uses server readiness without browser credentials", () => {
  const studio = readFileSync(new URL("./Studio.vue", import.meta.url), "utf8");
  const model = readFileSync(new URL("./model.ts", import.meta.url), "utf8");
  assert.match(studio, /deepseek_ready/);
  assert.match(studio, /同意外发并构建/);
  assert.doesNotMatch(
    studio + model,
    /api[ _-]?key|x-deepseek-key|localStorage|sessionStorage|type=["']password/i,
  );
});

test("single-use authorization only sends build fields and consent", async (t) => {
  const { api } = await import("./model.ts");
  const body = { target: "cq", documents: [] };
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({}));
  await api("/api/v1/ontology/deepseek", body, true);
  const options = fetch.mock.calls[0].arguments[1];
  assert.deepEqual(JSON.parse(options.body), body);
  assert.deepEqual(options.headers, {
    "Content-Type": "application/json",
    "X-Authorize": "deepseek-v4-pro-once",
  });
  assert.equal(options.redirect, "error");
});

test("waiver gates allow approved waived FAILED docs while blocking unwaived or stale ones", () => {
  const sha = "a".repeat(64);
  const baseDoc = {
    id: "b".repeat(64),
    name: "sample.pdf",
    pages: 10,
    version: 3,
    gate_version: 3,
    review: "approved",
    quality: "FAILED",
    issue_count: 2,
    result_sha256: sha,
    gate: {
      terms: { decision: "block", reasons: ["empty_page"], scope: ["t1"], released: [], groups: [0] },
      rag: { decision: "block", reasons: ["empty_page"], scope: ["u1", "u2"], released: [], groups: [0] },
      cq: { decision: "block", reasons: ["empty_page"], scope: ["u1"], released: [], groups: [0] },
    },
    waiver: null,
  };
  assert.equal(hasWaiver(baseDoc), false);
  assert.equal(blocked(baseDoc), "质检失败");
  assert.equal(reason([baseDoc], "export"), "质检失败");

  const waived = {
    ...baseDoc,
    waiver: {
      actor: "审核员",
      reason: "核实扫描空白页无正文",
      at: "2026-12-21T00:00:00Z",
      items: ["empty_page: P2 无块"],
      purposes: ["terms", "rag", "cq"],
      released: { terms: ["t1"], rag: ["u1", "u2"], cq: ["u1"] },
      version: 3,
      gate_version: 3,
      result_sha256: sha,
    },
  };
  assert.equal(hasWaiver(waived), true);
  assert.equal(blocked(waived), "");
  assert.deepEqual(effectiveReleased(waived, "terms"), ["t1"]);
  assert.equal(joint(waived), 1);
  assert.equal(reason([waived], "export"), "");

  // Stale waiver (version mismatch) automatically invalidates
  const stale = { ...waived, version: 4 };
  assert.equal(hasWaiver(stale), false);
  assert.equal(blocked(stale), "请重算质检");
  assert.deepEqual(effectiveReleased(stale, "terms"), []);

  // Different result_sha256 automatically invalidates
  const switched = { ...waived, result_sha256: "c".repeat(64) };
  assert.equal(hasWaiver(switched), false);
  assert.equal(blocked(switched), "质检失败");
});

test("history requires revisions and never falls back to the latest unrelated build", async () => {
  const { matchingBuilds } = await import("./model.ts");
  const a = { document_sha256: "a", result_sha256: "x", version: 2 };
  const b = { ...a, document_sha256: "b" };
  const make = (...documents) => ({ request: { documents } });
  const joint = make(b, a);
  const single = make(a);
  const history = [make(b), joint, single];
  assert.deepEqual(matchingBuilds(history, []), []);
  assert.deepEqual(matchingBuilds(history, [a]), [single, joint]);
  assert.deepEqual(matchingBuilds(history, [a, b]), [joint]);
  for (const change of [{ version: 1 }, { document_sha256: "c" }, { result_sha256: "y" }]) {
    assert.deepEqual(matchingBuilds(history, [{ ...a, ...change }]), []);
  }
});

test("report evidence must resolve in the chosen release and projected views cannot export", async () => {
  const { scopedReport } = await import("./model.ts");
  const rev = { document_sha256: "a", result_sha256: "x", version: 2 };
  const material = { release: rev, unit_id: "u" };
  const report = {
    projected: true,
    materials: [material],
    outputs: [{ stage: "terms", items: [{ evidence: [material] }] }],
  };
  assert.ok(scopedReport(report, [rev], true));
  assert.ok(!scopedReport(report, [rev], false));
  report.outputs[0].stage = "export";
  assert.ok(!scopedReport(report, [rev], true));
  report.outputs[0].stage = "terms";
  report.outputs[0].items[0].evidence = [{ ...material, release: { ...rev, version: 3 } }];
  assert.ok(!scopedReport(report, [rev], true));
});
