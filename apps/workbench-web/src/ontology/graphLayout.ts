import { citeKey, type Row, type Cite } from "./model";
export type Kind =
  | "root"
  | "concept"
  | "alias"
  | "question"
  | "type"
  | "entity"
  | "proof"
  | "value"
  | "term";
export type Point = {
  key: string;
  id: string;
  x: number;
  y: number;
  kind: Kind;
  text: string;
  size: number;
  align?: "left" | "right" | "above" | "below";
  row?: Row;
  note?: string;
  refs?: Cite[];
  owner?: string;
  width?: number;
};
export type Link = {
  a: Point;
  b: Point;
  d: string;
  label: string;
  row?: Row;
  reverse?: boolean;
  lx: number;
  ly: number;
};
type Inputs = {
  ids: string[];
  rows: Row[];
  current: string;
  branch: Map<string, string[]>;
  closed: Set<string>;
  facts: (id: string) => Row[];
  name: (id: string) => string;
  pages: (refs: Cite[]) => string;
  mode: "tree" | "tbox" | "abox";
  narrow: boolean;
  local: boolean;
};
export function layout({
  ids,
  rows,
  current,
  branch,
  closed,
  facts,
  name,
  pages,
  mode,
  narrow,
  local,
}: Inputs) {
  const nodes: Point[] = [],
    lines: Link[] = [];
  let width = narrow ? 420 : 1220,
    height = narrow ? 690 : 620;
  const add = (p: Point) => {
    nodes.push(p);
    return p;
  };
  function link(
    a: Point,
    b: Point,
    label: string,
    c1: number[],
    c2: number[],
    row?: Row,
    reverse = false,
  ) {
    const offset = (p: Point, c: number[]) => {
      const angle = Math.atan2(c[1] - p.y, c[0] - p.x);
      return [
        p.x + (p.size / 2 + 4) * Math.cos(angle),
        p.y + (p.size / 2 + 4) * Math.sin(angle),
      ];
    };
    const start = offset(a, c1),
      end = offset(b, c2);
    const t = narrow && b.owner && mode !== "tree" ? 0.69 : 0.5;
    const u = 1 - t;
    const mid = (i: number) =>
      u ** 3 * start[i] +
      3 * u * u * t * c1[i] +
      3 * u * t * t * c2[i] +
      t ** 3 * end[i];
    lines.push({
      a,
      b,
      d: `M${start} C${c1} ${c2} ${end}`,
      label,
      lx: mid(0),
      ly: mid(1),
      row,
      reverse,
    });
  }
  const pos = (i: number, n: number) => (n === 1 ? 0 : (2 * i) / (n - 1) - 1);
  const aliases = (id: string) =>
    facts(id).filter((r) => r.predicate === "skos:altLabel");
  if (mode === "tree") {
    // Allocate contiguous angular intervals to siblings, independently of the
    // current focus. A directory is a navigation aid, never a class assertion.
    const kids = (id: string) => (closed.has(id) ? [] : (branch.get(id) ?? []));
    const weights = new Map<string, number>();
    let levels = 1;
    function measure(id: string, depth: number): number {
      levels = Math.max(levels, depth);
      let sum = kids(id).reduce((v, k) => v + measure(k, depth + 1), 0);
      sum += closed.has(id) ? 0 : aliases(id).length * 0.52;
      const size = Math.max(1, sum);
      weights.set(id, size);
      return size;
    }
    const count = measure("", 0);
    const density = Math.max(1, count / 10, levels * 0.7);
    width *= density;
    height *= density;
    const hub = add({
      key: "directory",
      id: "",
      kind: "root",
      text: "概念目录",
      note: ids.length + " 个概念",
      size: narrow ? 44 : 62,
      x: 0,
      y: 0,
    });
    function grow(a: Point, start: number, end: number, level: number) {
      const children = kids(a.id);
      const extras = closed.has(a.id) ? [] : aliases(a.id);
      const weight =
        children.reduce((v, k) => v + weights.get(k)!, 0) +
        extras.length * 0.52;
      let angle = start;
      for (const id of children) {
        const arc = ((end - start) * weights.get(id)!) / weight;
        const t = angle + arc / 2;
        const rx = ((narrow ? 125 : 270) * density * level) / levels,
          ry = ((narrow ? 232 : 153) * density * level) / levels;
        const b = add({
          key: id,
          id,
          kind: "concept",
          text: name(id),
          size: narrow ? 17 : 24,
          x: rx * Math.cos(t),
          y: ry * Math.sin(t),
          align: Math.sin(t) < -0.25 ? "above" : "below",
          width: narrow ? 130 : 202,
        });
        link(
          a,
          b,
          "",
          [
            a.x * 0.72 + b.x * 0.28 + Math.sin(t) * 32,
            a.y * 0.72 + b.y * 0.28 - Math.cos(t) * 32,
          ],
          [a.x * 0.24 + b.x * 0.76, a.y * 0.24 + b.y * 0.76],
        );
        grow(b, angle, angle + arc, level + 1);
        angle += arc;
      }
      for (const r of extras) {
        const arc = ((end - start) * 0.52) / weight;
        const t = angle + arc / 2;
        if (narrow && !children.length) {
          a.note = [a.note, r.object].filter(Boolean).join(" · ");
        } else {
          const x =
            level > levels
              ? Math.cos(t) * 465 * density
              : a.x + Math.cos(t) * 150;
          const y =
            level > levels
              ? Math.sin(t) * 260 * density
              : a.y + Math.sin(t) * 90;
          const b = add({
            key: r.id,
            id: r.object,
            kind: "alias",
            owner: a.id,
            row: r,
            text: r.object,
            x,
            y,
            size: 12,
            align: Math.sin(t) < 0 ? "above" : "below",
            width: 232,
          });
          link(
            a,
            b,
            "",
            [a.x + (x - a.x) * 0.42 + Math.sin(t) * 34, a.y],
            [a.x + (x - a.x) * 0.68, y],
            r,
          );
        }
        angle += arc;
      }
    }
    grow(
      hub,
      -Math.PI / 2 - Math.PI / count,
      1.5 * Math.PI - Math.PI / count,
      1,
    );
  } else if (mode === "abox" && !local && ids.length <= 7 && ids.length >= 2) {
    // The evidence can be shared, but only where the release AND unit match.
    const types = new Map<string, Point>(),
      proofs = new Map<string, Point>();
    const group = ids.map((id) => {
      const data = facts(id);
      const refs = [
        ...new Map(
          data.flatMap((r) => r.evidence).map((c) => [citeKey(c), c]),
        ).values(),
      ];
      for (const r of data.filter((r) => r.predicate === "rdf:type")) {
        if (!types.has(r.object))
          types.set(
            r.object,
            add({
              key: "type/" + r.object,
              id: r.object,
              text: name(r.object),
              size: 45,
              x: 0,
              y: 0,
              kind: "type",
              note: "实例类型",
            }),
          );
      }
      const key = refs.map(citeKey).sort().join("|");
      if (key && !proofs.has(key))
        proofs.set(
          key,
          add({
            key: "proof/" + key,
            id: key,
            refs,
            kind: "proof",
            size: 34,
            x: 0,
            y: 0,
            text: pages(refs) ? "原文第 " + pages(refs) + " 页" : "证据单元",
            note: refs.length + " 个单元",
          }),
        );
      return { id, data, key };
    });
    const max = Math.max(types.size, proofs.size);
    if (narrow && (max > 1 || ids.length > 5))
      return layout({
        mode,
        ids,
        rows,
        current,
        branch,
        closed,
        facts,
        name,
        pages,
        narrow,
        local: true,
      });
    height = Math.max(height, max * 112);
    const wings = (items: Map<string, Point>, dir: number) =>
      [...items.values()].forEach((p, i) => {
        p.x = narrow ? dir * 106 : dir * 463;
        p.y = narrow ? -245 + 98 * i : pos(i, items.size) * height * 0.4;
        p.align = narrow ? "above" : "below";
        p.width = narrow ? 174 : 245;
      });
    wings(types, -1);
    wings(proofs, 1);
    group.forEach(({ id, data, key }, i) => {
      const u = pos(i, group.length);
      const x = narrow
        ? 0
        : group.length === 5
          ? [-217, 207, 0, -185, 221][i]
          : Math.sin(u * 4) * 165;
      const y = narrow
        ? -147 + i * 101
        : group.length === 5
          ? [-182, -202, 0, 193, 173][i]
          : u * 221;
      const entity = add({
        key: id,
        id,
        x,
        y,
        text: name(id),
        size: narrow ? 20 : 32,
        kind: "entity",
        align: narrow ? "right" : u < 0 ? "above" : "below",
        width: narrow ? 218 : 315,
      });
      if (narrow) entity.x = -75;
      const attach = (to: Point, label: string, row?: Row) => {
        const d = to.x - entity.x;
        link(
          entity,
          to,
          label,
          narrow
            ? [entity.x + (row ? -128 : 263), y]
            : [entity.x + d * 0.4, y + u * 46],
          narrow
            ? [to.x + (row ? -69 : 80), to.y + 90]
            : [to.x - d * 0.23, to.y + u * 188],
          row,
        );
      };
      for (const r of data.filter((r) => r.predicate === "rdf:type"))
        attach(types.get(r.object)!, "类型", r);
      const unit = proofs.get(key);
      if (unit) attach(unit, "原文依据");
    });
  } else if (
    mode === "tbox" &&
    !local &&
    !narrow &&
    rows.some((r) => r.predicate === "o4:coversCQ")
  ) {
    const topics = ids.filter((id) =>
      facts(id).some(
        (r) => r.predicate === "o4:coversCQ" || r.predicate === "rdf:type",
      ),
    );
    const questions = new Map<string, Point>(),
      types = new Map<string, Point>();
    // Keep shared questions next to their first subject, so their routes stay short.
    const ordered = [...topics].sort(
      (a, b) =>
        facts(b).filter((r) => r.predicate === "o4:coversCQ").length -
        facts(a).filter((r) => r.predicate === "o4:coversCQ").length,
    );
    for (const id of ordered)
      for (const r of facts(id)) {
        if (r.predicate === "o4:coversCQ" && !questions.has(r.object))
          questions.set(
            r.object,
            add({
              key: "cq/" + r.object,
              kind: "question",
              id: r.object,
              text: name(r.object),
              x: 0,
              y: 0,
              size: 16,
              align: "right",
              width: 343,
            }),
          );
        if (r.predicate === "rdf:type" && !types.has(r.object))
          types.set(
            r.object,
            add({
              key: "type/" + r.object,
              kind: "type",
              id: r.object,
              text: name(r.object),
              note: r.object,
              x: 0,
              y: 0,
              size: 51,
              align: "below",
            }),
          );
      }
    height = Math.max(
      620,
      questions.size * 61,
      ordered.length * 65,
      types.size * 140,
    );
    [...questions.values()].forEach((p, i) => {
      const u = pos(i, questions.size);
      p.x = 226 - 56 * u * u;
      p.y = u * (height / 2 - 39);
    });
    [...types.values()].forEach((p, i) => {
      p.x = -94;
      p.y = pos(i, types.size) * height * 0.29;
    });
    ordered.forEach((id, i) => {
      const u = pos(i, ordered.length),
        x = -408 + 74 * u * u,
        y = u * (height / 2 - 42);
      const concept = add({
        key: id,
        id,
        x,
        y,
        size: 22,
        kind: "concept",
        text: name(id),
        align: "left",
        width: 184,
      });
      for (const r of facts(id)) {
        if (r.predicate === "rdf:type") {
          const b = types.get(r.object)!;
          const theta = u * 1.36;
          link(
            concept,
            b,
            "类型",
            [x + 97, y],
            [b.x - 105 * Math.cos(theta), b.y + 105 * Math.sin(theta)],
            r,
          );
        }
        if (r.predicate === "o4:coversCQ") {
          const b = questions.get(r.object)!;
          const dir = b.y < 0 ? -1 : 1;
          const spine = dir * (149 + Math.abs(u) * 98);
          link(concept, b, "覆盖问题", [-193, spine], [60, spine], r);
        }
      }
    });
  } else {
    // Per-subject view covers all predicates, including unknown vocabularies.
    const hub = add({
      key: current,
      id: current,
      text: name(current),
      x: narrow ? -115 : 0,
      y: 0,
      size: narrow ? 36 : 56,
      kind: mode === "abox" ? "entity" : "concept",
      width: narrow ? 145 : 230,
    });
    const links = rows.filter(
      (r) => r.subject === current || r.object === current,
    );
    height = Math.max(
      height,
      Math.ceil(links.length / (narrow ? 1 : 2)) * (narrow ? 100 : 134),
    );
    for (const [i, r] of links.entries()) {
      const reverse = r.subject !== current;
      const id = reverse ? r.subject : r.object;
      const dir = narrow || i % 2 ? 1 : -1;
      const n = narrow ? links.length : Math.ceil((links.length - (i % 2)) / 2);
      const u = pos(narrow ? i : Math.floor(i / 2), n);
      const kind: Kind =
        r.predicate === "rdf:type"
          ? "type"
          : r.predicate === "o4:coversCQ"
            ? "question"
            : r.predicate === "o4:sourceTerm"
              ? "term"
              : "value";
      const x = narrow ? 14 : dir * (324 - 54 * u * u),
        y = u * (height / 2 - 58);
      const p = add({
        key: r.id,
        id,
        x,
        y,
        row: r,
        owner: current,
        text: name(id),
        size: 19,
        kind,
        align: dir === 1 ? "right" : "left",
        width: narrow ? 160 : 239,
      });
      link(
        hub,
        p,
        name(r.predicate),
        [hub.x + dir * (narrow ? 60 : 169), u * 54],
        [x - dir * (narrow ? 50 : 124), y],
        r,
        reverse,
      );
    }
  }
  return { nodes, lines, width, height };
}
