import type { Point, Link } from "./graphLayout";
import type { Row, Cite } from "./model";

export type Field = { label: string; value: string; tone?: "type" | "proof" };
type Options = {
  ids: string[];
  facts: (id: string) => Row[];
  name: (id: string) => string;
  pages: (refs: Cite[]) => string;
  citeKey: (ref: Cite) => string;
  narrow: boolean;
};

// Reserve line space before fitting the scene, including wrapped CJK labels.
function lines(text: string, columns: number) {
  return text.split("\n").reduce((sum, part) => {
    let used = 0;
    for (const char of part) used += /[\x00-\x7F]/.test(char) ? 0.65 : 1;
    return sum + Math.max(1, Math.ceil(used / columns));
  }, 0);
}

export function panorama({
  ids,
  facts,
  name,
  pages,
  citeKey,
  narrow,
}: Options) {
  const nodes: Point[] = [],
    edges: Link[] = [];
  const types = new Map<string, Point>(),
    proofs = new Map<string, Point>();
  const cardWidth = narrow ? 358 : 438;
  const dense = !narrow && ids.length > 6;
  const gap = narrow || dense ? 12 : 27;
  let top = 0;
  for (const [i, id] of ids.entries()) {
    const data = facts(id);
    const refs = [
      ...new Map(
        data.flatMap((r) => r.evidence).map((c) => [citeKey(c), c]),
      ).values(),
    ];
    const fields: Field[] = [];
    const title = name(id);
    const card: Point = {
      key: id,
      id,
      text: title,
      kind: "entity",
      size: 14,
      x: 0,
      y: 0,
      width: cardWidth,
      fields,
      note: String(i + 1).padStart(2, "0"),
    };
    nodes.push(card);
    function attach(
      pool: Map<string, Point>,
      hub: Point,
      label: string,
      row?: Row,
    ) {
      if (narrow) {
        fields.push({
          label,
          value: hub.text,
          tone: hub.kind === "type" ? "type" : "proof",
        });
        return;
      }
      if (!pool.has(hub.key)) pool.set(hub.key, hub);
      edges.push({
        a: card,
        b: pool.get(hub.key)!,
        label,
        row,
        d: "",
        lx: 0,
        ly: 0,
      });
    }
    const titleRow = data.find(
      (r) => r.predicate === "rdfs:label" && r.object === title,
    );
    for (const r of data) {
      if (r === titleRow) continue;
      if (r.predicate === "rdf:type") {
        attach(
          types,
          {
            key: "type/" + r.object,
            id: r.object,
            text: name(r.object),
            kind: "type",
            size: 46,
            x: -494,
            y: 0,
            width: 207,
          },
          "所属类型",
          r,
        );
      } else {
        // Preserve literals verbatim. Resolve linked resources through the report.
        fields.push({
          label: name(r.predicate),
          value: r.predicate === "rdfs:label" ? r.object : name(r.object),
        });
      }
    }
    if (refs.length) {
      const key = JSON.stringify(refs.map(citeKey).sort());
      const page = pages(refs);
      attach(
        proofs,
        {
          key: "proof/" + key,
          id: key,
          refs,
          text: page ? "第 " + page + " 页" : refs.length + " 个证据单元",
          kind: "proof",
          size: 39,
          x: 494,
          y: 0,
          width: 207,
        },
        "原文依据",
      );
    }
    const textHeight = lines(title, narrow ? 15 : 17) * 26;
    const extras = fields
      .filter((f) => !f.tone)
      .reduce(
        (n, f) => n + lines(f.label + " → " + f.value, narrow ? 16 : 20) * 23,
        0,
      );
    const meta = fields
      .filter((f) => f.tone)
      .map((f) => f.label + " " + f.value)
      .join("   ");
    card.height = Math.max(
      narrow ? 88 : dense ? 58 : 84,
      narrow ? 0 : data.filter((r) => r.predicate === "rdf:type").length * 32,
      (narrow ? 29 : dense ? 24 : 48) +
        textHeight +
        extras +
        (meta ? lines(meta, 19) * 22 : 0),
    );
    card.y = top + card.height / 2;
    top += card.height + gap;
  }
  const content = top - gap;
  for (const card of nodes) card.y -= content / 2;
  let height = content + 36;
  for (const pool of [types, proofs]) {
    const hubs = [...pool.values()];
    const sizes = hubs.map((h) =>
      dense ? 44 + lines(h.text, 8) * 24 : 106 + lines(h.text, 9) * 24,
    );
    const total = sizes.reduce((a, b) => a + b, 0);
    height = Math.max(height, total + 20);
    let y = -total / 2;
    hubs.forEach((h, i) => {
      h.y = y + sizes[i] / 2;
      h.height = sizes[i] - 12;
      y += sizes[i];
      nodes.push(h);
    });
  }
  // Separate ports keep the badges on straight segments even for shared hubs.
  const ports = new Map<string, Link[]>();
  for (const e of edges) {
    const k = e.a.key + "/" + e.b.kind;
    const group = ports.get(k) ?? [];
    group.push(e);
    ports.set(k, group);
  }
  const counts = new Map<Point, number>();
  for (const e of edges) counts.set(e.b, (counts.get(e.b) ?? 0) + 1);
  const slots = new Map<Point, number>();
  for (const group of ports.values())
    group.forEach((e, i) => {
      const dir = Math.sign(e.b.x);
      const y = e.a.y + (i - (group.length - 1) / 2) * 32;
      const end = dir * (Math.abs(e.b.x) - 105);
      e.lx = dir * 281;
      e.ly = y;
      const slot = slots.get(e.b) ?? 0;
      slots.set(e.b, slot + 1);
      const count = counts.get(e.b)!;
      const sink = e.b.y + ((slot + 0.5) / count - 0.5) * (dense ? 44 : 90);
      e.d = `M${(dir * cardWidth) / 2} ${y} H${dir * 324} C${dir * 357} ${y} ${dir * 356} ${sink} ${end} ${sink}`;
    });
  return { dense, nodes, lines: edges, width: narrow ? 374 : 1230, height };
}
