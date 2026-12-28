import test from "node:test";
import assert from "node:assert/strict";
import { panorama } from "./instancePanorama.ts";

function view(count, narrow = false) {
  const ids = Array.from({ length: count }, (_, i) => "s" + i);
  return panorama({
    ids,
    narrow,
    name: (id) => id,
    pages: () => "10",
    citeKey: (c) => c.release + "/" + c.unit,
    facts: (id) =>
      ["rdf:type", "rdfs:label", "长度", "关联"].map((predicate, i) => ({
        subject: id,
        predicate,
        object: ["共享类型", id, "0 mm", "s0"][i],
        evidence: [{ release: id === "s8" ? 2 : 1, unit: "x" }],
      })),
  });
}
for (const n of [1, 5, 9])
  for (const narrow of [false, true]) {
    test(
      "panorama preserves " +
        n +
        " subjects, literals and links, narrow=" +
        narrow,
      () => {
        const { nodes, lines, height } = view(n, narrow);
        const cards = nodes.filter((c) => c.kind === "entity");
        assert.equal(cards.length, n);
        for (const [i, c] of cards.entries()) {
          assert.ok(
            c.fields.some((f) => f.label === "长度" && f.value === "0 mm"),
          );
          assert.ok(
            c.fields.some((f) => f.label === "关联" && f.value === "s0"),
          );
          assert.ok(Math.abs(c.y) + c.height / 2 <= height / 2);
          if (i)
            assert.ok(
              c.y - c.height / 2 > cards[i - 1].y + cards[i - 1].height / 2,
            );
          if (narrow) {
            assert.ok(
              c.fields.some((f) => f.tone === "type" && f.value === "共享类型"),
            );
            assert.ok(
              c.fields.some(
                (f) => f.tone === "proof" && f.value === "第 10 页",
              ),
            );
          } else {
            assert.deepEqual(
              lines.filter((l) => l.a === c).map((l) => l.label),
              ["所属类型", "原文依据"],
            );
          }
        }
        if (!narrow) {
          assert.equal(nodes.filter((c) => c.kind === "type").length, 1);
          assert.equal(
            nodes.filter((c) => c.kind === "proof").length,
            n > 8 ? 2 : 1,
          );
        }
      },
    );
  }
test("missing type or evidence never creates a speculative link", () => {
  const scene = panorama({
    ids: ["one"],
    narrow: false,
    name: (id) => id,
    pages: () => "",
    citeKey: () => "",
    facts: () => [{ predicate: "rdfs:label", object: "one", evidence: [] }],
  });
  assert.equal(scene.nodes.length, 1);
  assert.equal(scene.lines.length, 0);
  assert.deepEqual(scene.nodes[0].fields, []);
});

test("multiple types keep distinct ports and a number in a title stays a label", () => {
  const title = "示例 2.0";
  const scene = panorama({
    ids: ["a"],
    narrow: false,
    name: (id) => (id === "a" ? title : id),
    pages: () => "",
    citeKey: () => "",
    facts: () => [
      { predicate: "rdfs:label", object: title, evidence: [] },
      { predicate: "rdf:type", object: "甲", evidence: [] },
      { predicate: "rdf:type", object: "乙", evidence: [] },
      { predicate: "备注", object: "保留零值 0", evidence: [] },
    ],
  });
  assert.equal(scene.nodes[0].text, title);
  assert.deepEqual(scene.nodes[0].fields, [
    { label: "备注", value: "保留零值 0" },
  ]);
  assert.deepEqual(
    scene.lines.map((edge) => edge.b.text),
    ["甲", "乙"],
  );
  assert.ok(scene.lines[1].ly - scene.lines[0].ly >= 30);
});
