<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, watch } from "vue";
import {
  Search,
  FullScreen,
  Aim,
  Connection,
  Collection,
  Box,
  Document,
  Files,
  PriceTag,
  ArrowLeft,
  ArrowRight,
  Plus,
  Minus,
} from "@element-plus/icons-vue";
import { concepts, citeKey, type Report, type Row, type Cite } from "./model";
const props = defineProps<{
  mode: "tree" | "tbox" | "abox";
  report: Report;
  label: (id: string) => string;
}>();
const emit = defineEmits<{ trace: [title: string, refs: Cite[]] }>();
const tree = props.mode === "tree",
  instance = props.mode === "abox";
const title = tree ? "概念层级" : instance ? "实例探索" : "关系结构";
const items = (stage: string) =>
  props.report.outputs.find((o) => o.stage === stage)?.items ?? [];
const rows = items(instance ? "abox" : "tbox");
const named = new Map(
  [...items("terms"), ...items("cq")].map((r) => [r.id, r.question || r.label]),
);
const name = (id: string) => named.get(id) || props.label(id);
const index = new Map<string, Row[]>();
for (const r of rows) {
  for (const id of new Set([r.subject, r.object])) {
    if (!index.has(id)) index.set(id, []);
    index.get(id)!.push(r);
  }
}
const facts = (id: string) =>
  (index.get(id) || []).filter((r) => r.subject === id);
const aliases = (id: string) =>
  facts(id).filter((r) => r.predicate === "skos:altLabel");
const branch = new Map<string, string[]>(),
  parent = new Map<string, string>();
const root = "",
  stack = [root];
if (tree)
  for (const { row, depth } of concepts(rows)) {
    const p = stack[depth],
      id = row.subject;
    stack[depth + 1] = id;
    parent.set(id, p);
    if (!branch.has(p)) branch.set(p, []);
    branch.get(p)!.push(id);
  }
const ids = tree
  ? [...parent.keys()]
  : [...new Set(rows.map((r) => r.subject))];
if (!tree && !instance) ids.sort((a, b) => facts(b).length - facts(a).length);
const current = ref(ids[0] || root),
  pick = ref<Row>(),
  closed = ref(new Set<string>()),
  query = ref(""),
  full = ref(false);
const path = computed(() => {
  const result: string[] = [];
  for (let id = current.value; id; id = parent.get(id) || root)
    result.unshift(id);
  return result;
});
const matches = computed(() =>
  ids.filter((id) =>
    [
      id,
      name(id),
      ...facts(id).flatMap((r) => [name(r.object), name(r.predicate)]),
    ].some((s) => s.toLowerCase().includes(query.value.trim().toLowerCase())),
  ),
);
const related = computed(() => index.get(current.value) || []);
const refs = computed(() => [
  ...new Map(
    (pick.value ? [pick.value] : related.value)
      .flatMap((r) => r.evidence)
      .map((c) => [citeKey(c), c]),
  ).values(),
]);
const materials = new Map(
  props.report.materials.map((m) => [citeKey(m), m.unit]),
);
const pages = (cs: Cite[]) =>
  [
    ...new Set(
      cs.flatMap(
        (c) =>
          materials.get(citeKey(c))?.sources.map((s) => s.physical_page) ?? [],
      ),
    ),
  ].join("、");
const detail = computed(() => (pick.value ? other(pick.value) : current.value));
const other = (r: Row) => (r.subject === current.value ? r.object : r.subject);
function trace() {
  full.value = false;
  emit("trace", name(detail.value), refs.value);
}
function select(id: string, r?: Row) {
  current.value = id;
  pick.value = r;
  if (tree) {
    closed.value.delete(root);
    path.value.slice(0, -1).forEach((k) => closed.value.delete(k));
  }
}
function step(delta: number) {
  const arr = matches.value;
  if (!arr.length) return;
  const i = arr.indexOf(current.value);
  select(arr[i < 0 ? 0 : (i + delta + arr.length) % arr.length]);
  fit(true);
  if (
    tree &&
    canvas.value &&
    scene.value.h * scale.value > canvas.value.clientHeight
  )
    locate();
}
const kinds = {
  concept: ["概念", Box],
  alias: ["别名", PriceTag],
  term: ["术语", Collection],
  question: ["能力问题", Document],
  value: ["属性值", PriceTag],
  entity: ["实例", Box],
  proof: ["证据", Files],
  directory: ["目录", Collection],
} as const;
type Kind = keyof typeof kinds;
const legend: Kind[] = tree
  ? ["directory", "concept", "alias"]
  : instance
    ? ["entity", "concept", "value", "proof"]
    : ["concept", "term", "question", "value"];
type Card = {
  id: string;
  x: number;
  y: number;
  w: number;
  h: number;
  kind: Kind;
  text: string;
  r?: Row;
  sub?: string;
  hub?: boolean;
};
type Edge = {
  d: string;
  x: number;
  y: number;
  label: string;
  card: Card;
  reverse: boolean;
};
function active(c: Card) {
  return c.r ? pick.value === c.r : c.id === current.value;
}
const compact = ref(false);
const scene = computed(() => {
  const nodes: Card[] = [],
    lines: Edge[] = [];
  function add(c: Card) {
    nodes.push(c);
    return c;
  }
  function link(a: Card, b: Card, label = "", reverse = false) {
    const dir = b.x > a.x ? 1 : -1;
    const x1 = a.x + (a.w / 2) * dir,
      x2 = b.x - (b.w / 2) * dir,
      x = (x1 + x2) / 2;
    const y = (a.y + b.y) / 2;
    lines.push({
      d: `M${x1} ${a.y} C${x} ${a.y} ${x} ${b.y} ${x2} ${b.y}`,
      x,
      y,
      label,
      card: b,
      reverse,
    });
  }
  if (tree) {
    let y = 0;
    function visit(id: string, depth: number) {
      const kids = closed.value.has(id) ? [] : branch.get(id) || [];
      const leaves = closed.value.has(id) ? [] : aliases(id);
      const x = depth * (compact.value ? 192 : 282);
      const children = kids.map((k) => visit(k, depth + 1));
      for (const r of leaves)
        children.push(
          add({
            id: r.object,
            r,
            x: x + (compact.value ? 210 : 304),
            y: (y += 41),
            w: compact.value ? 196 : 238,
            h: 34,
            kind: "alias",
            text: r.object,
          }),
        );
      const center = children.length
        ? (children[0].y + children.at(-1)!.y) / 2
        : (y += 58);
      const card = add({
        id,
        x,
        y: center,
        w: compact.value ? 156 : 194,
        h: id ? 46 : 76,
        kind: id ? "concept" : "directory",
        text: id ? name(id) : "概念目录",
        sub: id ? undefined : ids.length + " 个概念",
      });
      for (const child of children) link(card, child);
      y += children.length ? 13 : 6;
      return card;
    }
    visit(root, 0);
  } else {
    const id = current.value;
    const hub = add({
      id,
      x: 0,
      y: 0,
      w: compact.value ? 148 : 206,
      h: instance ? 168 : 118,
      kind: instance ? "entity" : "concept",
      text: name(id),
      hub: true,
      sub: related.value.length + " 条断言",
    });
    const sides: Card[][] = [[], []];
    for (const r of related.value) {
      const key = other(r),
        p = r.predicate;
      const kind: Kind =
        p === "o4:coversCQ"
          ? "question"
          : p === "o4:sourceTerm"
            ? "term"
            : p === "rdf:type" || p === "rdfs:subClassOf" || ids.includes(key)
              ? "concept"
              : "value";
      const side = compact.value
        ? 1
        : instance
          ? kind === "concept"
            ? 0
            : 1
          : sides[0].length <= sides[1].length
            ? 0
            : 1;
      sides[side].push(
        add({
          id: key,
          r,
          x: compact.value ? 300 : side ? 342 : -342,
          y: 0,
          w: 242,
          h: instance ? 108 : compact.value ? 84 : 98,
          kind,
          text: name(key),
        }),
      );
    }
    if (instance) {
      const evidence = [
        ...new Map(
          related.value.flatMap((r) => r.evidence).map((c) => [citeKey(c), c]),
        ).values(),
      ];
      if (evidence.length) {
        const excerpts = evidence.flatMap(
          (c) => materials.get(citeKey(c))?.text.split("\n") || [],
        );
        const quote = excerpts.find((t) => t.includes(name(id)));
        const proof = add({
          id: "",
          kind: "proof",
          x: 0,
          y: 230,
          w: compact.value ? 190 : 374,
          h: 116,
          text: quote || "查看引用原文",
          sub:
            (pages(evidence) ? "第 " + pages(evidence) + " 页 · " : "") +
            evidence.length +
            " 个证据单元 ↗",
        });
        if (compact.value) {
          proof.x = 300;
          proof.w = 242;
          sides[1].push(proof);
        } else
          lines.push({
            d: "M0 84 V172",
            x: 0,
            y: 128,
            label: "原文依据",
            card: proof,
            reverse: false,
          });
      }
    }
    for (const side of sides)
      side.forEach((c, i) => {
        c.y =
          (i - (side.length - 1) / 2) *
          (compact.value ? (instance ? 128 : 96) : instance ? 204 : 132);
        link(
          hub,
          c,
          c.r ? name(c.r.predicate) : "原文依据",
          !!c.r && c.r.subject !== id,
        );
      });
  }
  const left = Math.min(...nodes.map((c) => c.x - c.w / 2)),
    right = Math.max(...nodes.map((c) => c.x + c.w / 2));
  const top = Math.min(...nodes.map((c) => c.y - c.h / 2)),
    bottom = Math.max(...nodes.map((c) => c.y + c.h / 2));
  return {
    nodes,
    lines,
    w: right - left + 60,
    h: bottom - top + 54,
    x: (left + right) / 2,
    y: (top + bottom) / 2,
  };
});
const canvas = ref<HTMLElement>(),
  scale = ref(1),
  tx = ref(0),
  ty = ref(0);
function fit(auto = false) {
  const el = canvas.value;
  if (!el) return;
  compact.value = el.clientWidth < 640;
  const s = scene.value;
  scale.value = Math.max(
    auto ? (compact.value ? (tree || instance ? 0.6 : 0.52) : 0.67) : 0,
    Math.min(
      el.clientWidth / s.w,
      el.clientHeight / s.h,
      instance ? 1.18 : 1.12,
    ),
  );
  tx.value = -s.x * scale.value;
  ty.value = -s.y * scale.value;
  if (auto && el.clientWidth < s.w * scale.value)
    tx.value = tree ? -192 * scale.value : -150 * scale.value;
}
function locate() {
  const c = scene.value.nodes.find((n) => !n.r && n.id === current.value);
  if (c) {
    tx.value = -c.x * scale.value;
    ty.value = -c.y * scale.value;
  }
}
function zoom(f: number, x = 0, y = 0) {
  const z = Math.min(3, Math.max(0.12, scale.value * f));
  tx.value = x + ((tx.value - x) * z) / scale.value;
  ty.value = y + ((ty.value - y) * z) / scale.value;
  scale.value = z;
}
function wheel(e: WheelEvent) {
  const b = canvas.value!.getBoundingClientRect();
  zoom(
    e.deltaY > 0 ? 0.9 : 1.1,
    e.clientX - b.left - b.width / 2,
    e.clientY - b.top - b.height / 2,
  );
}
let drag: number[] | undefined;
function pan(e: PointerEvent) {
  if ((e.target as Element).closest("button")) return;
  canvas.value!.setPointerCapture(e.pointerId);
  drag = [e.clientX - tx.value, e.clientY - ty.value];
}
function move(e: PointerEvent) {
  if (drag) {
    tx.value = e.clientX - drag[0];
    ty.value = e.clientY - drag[1];
  }
}
function toggle(id: string) {
  if (closed.value.has(id)) closed.value.delete(id);
  else closed.value.add(id);
  fit(true);
}
function click(c: Card) {
  if (c.kind === "proof") {
    pick.value = undefined;
    trace();
  } else if (c.kind === "directory") toggle(root);
  else if (tree && c.r) select(c.r.subject, c.r);
  else if (c.r) pick.value = c.r;
  else select(c.id);
}
function escape(e: KeyboardEvent) {
  if (e.key === "Escape") full.value = false;
}
const observer = new ResizeObserver(() => fit(true));
onMounted(() => {
  if (canvas.value) observer.observe(canvas.value);
  window.addEventListener("keydown", escape);
});
onBeforeUnmount(() => {
  observer.disconnect();
  window.removeEventListener("keydown", escape);
});
watch(
  current,
  () => {
    if (!tree) fit(true);
  },
  { flush: "sync" },
);
</script>
<template>
  <section v-if="ids.length" class="graph" :class="{ full, tree, instance }">
    <div class="toolbar">
      <strong
        ><el-icon
          ><component
            :is="tree ? Collection : instance ? Box : Connection" /></el-icon
        >{{ title }}</strong
      >
      <form @submit.prevent="step(1)">
        <el-icon><Search /></el-icon
        ><input
          type="search"
          v-model="query"
          @input="step(0)"
          placeholder="搜索定位"
          aria-label="搜索定位"
        />
        <small>{{ matches.indexOf(current) + 1 }} / {{ matches.length }}</small>
        <button type="button" title="上一个" @click="step(-1)">
          <el-icon><ArrowLeft /></el-icon>
        </button>
        <button title="下一个">
          <el-icon><ArrowRight /></el-icon>
        </button>
      </form>
      <div class="controls">
        <button title="缩小" @click="zoom(0.8)">
          <el-icon><Minus /></el-icon>
        </button>
        <button title="适应画布" @click="fit()">
          {{ Math.round(scale * 100) }}%
        </button>
        <button title="放大" @click="zoom(1.25)">
          <el-icon><Plus /></el-icon>
        </button>
        <button title="定位当前节点" @click="locate">
          <el-icon><Aim /></el-icon>
        </button>
        <button :title="full ? '退出全屏' : '全屏'" @click="full = !full">
          <el-icon><FullScreen /></el-icon>
        </button>
      </div>
    </div>
    <div class="workspace">
      <div class="map">
        <div class="legend">
          <span v-for="k in legend" :key="k" :class="k"
            ><i />{{ kinds[k][0] }}</span
          >
          <button
            v-if="tree"
            @click="closed.size ? (closed.clear(), fit(true)) : toggle(root)"
          >
            {{ closed.size ? "全部展开" : "全部折叠" }}
          </button>
          <select
            v-else
            :aria-label="instance ? '切换实例' : '聚焦邻域'"
            :value="current"
            @change="
              select(($event.target as HTMLSelectElement).value);
              fit(true);
            "
          >
            <option v-for="id in ids" :value="id" :key="id">
              {{ name(id) }}
            </option>
          </select>
        </div>
        <div
          ref="canvas"
          class="canvas"
          @pointerdown="pan"
          @pointermove="move"
          @lostpointercapture="drag = undefined"
          @wheel.prevent="wheel"
        >
          <div
            class="plane"
            :style="{
              transform:
                'translate(' + tx + 'px,' + ty + 'px) scale(' + scale + ')',
            }"
          >
            <svg width="1" height="1">
              <defs>
                <marker
                  id="tip"
                  markerWidth="7"
                  markerHeight="7"
                  refX="6"
                  refY="3.5"
                  orient="auto-start-reverse"
                >
                  <path d="M0 0L7 3.5L0 7" fill="#8fcfee" />
                </marker>
              </defs>
              <path
                v-for="(l, i) in scene.lines"
                :key="i"
                :d="l.d"
                fill="none"
                :stroke="active(l.card) ? '#67efff' : '#537aa4'"
                :stroke-width="active(l.card) ? 2.6 : 1.55"
                :marker-end="!tree && !l.reverse ? 'url(#tip)' : undefined"
                :marker-start="l.reverse ? 'url(#tip)' : undefined"
              />
            </svg>
            <template v-for="(l, i) in scene.lines" :key="i">
              <button
                v-if="l.label"
                class="relation"
                :title="l.label"
                :style="{ left: l.x + 'px', top: l.y + 'px' }"
                @click="click(l.card)"
              >
                {{ l.label }}
              </button>
            </template>
            <div
              v-for="(c, i) in scene.nodes"
              :key="i"
              class="card"
              :class="[c.kind, { active: active(c), hub: c.hub }]"
              :style="{
                left: c.x + 'px',
                top: c.y + 'px',
                width: c.w + 'px',
                height: c.h + 'px',
              }"
            >
              <button class="body" :title="c.text" @click="click(c)">
                <small
                  ><el-icon><component :is="kinds[c.kind][1]" /></el-icon
                  >{{ tree ? "" : kinds[c.kind][0] }}</small
                >
                <b>{{ c.text }}</b>
                <small v-if="c.sub">{{ c.sub }}</small>
              </button>
              <button
                v-if="
                  tree && !c.r && (branch.has(c.id) || aliases(c.id).length)
                "
                class="fold"
                :title="closed.has(c.id) ? '展开' : '折叠'"
                @click="toggle(c.id)"
              >
                {{ closed.has(c.id) ? "+" : "−" }}
              </button>
            </div>
          </div>
        </div>
        <div class="foot">
          <template v-if="tree"
            ><button @click="fit()">概念目录</button
            ><button
              v-for="id in path"
              :key="id"
              @click="
                select(id);
                locate();
              "
            >
              ›　{{ name(id) }}
            </button></template
          >
          <span v-else
            >{{ instance ? "实例" : "邻域" }}　{{ ids.indexOf(current) + 1 }} /
            {{ ids.length }}</span
          >
          <span>拖动平移 · 滚轮缩放</span>
        </div>
      </div>
      <div class="inspector">
        <small>{{
          pick ? name(pick.predicate) : instance ? "实例详情" : "节点详情"
        }}</small>
        <h3>{{ name(detail) }}</h3>
        <p v-if="pick">
          {{ name(pick.subject) }} → {{ name(pick.predicate) }} →
          {{ name(pick.object) }}
        </p>
        <p v-else-if="tree">
          {{
            facts(current).find((r) => r.predicate === "skos:definition")
              ?.object
          }}
        </p>
        <p class="excerpt" v-else-if="instance && refs.length">
          {{ materials.get(citeKey(refs[0]))?.text }}
        </p>
        <p v-else>当前邻域 · {{ related.length }} 条断言</p>
        <button v-if="pick" @click="pick = undefined">
          ‹ 返回{{ name(current) }}
        </button>
        <button
          v-if="pick && ids.includes(detail)"
          @click="
            select(detail);
            fit(true);
          "
        >
          聚焦此节点
        </button>
        <button class="trace" :disabled="!refs.length" @click="trace">
          证据追溯 · {{ refs.length }} 个单元 ↗
        </button>
        <small
          >{{ tree ? "目录导航" : instance ? "切换实例" : "聚焦邻域" }} ·
          {{ ids.length }}</small
        >
        <button
          class="item"
          v-for="(id, i) in ids"
          :key="id"
          :class="{ chosen: id === current }"
          @click="
            select(id);
            tree ? locate() : fit(true);
          "
        >
          <span>{{ String(i + 1).padStart(2, "0") }}</span>{{ name(id) }}
        </button>
      </div>
    </div>
  </section>
  <p v-else>暂无可绘制的{{ title }}数据。</p>
</template>
<style scoped>
.graph {
  margin: 16px 0;
  color: #eaf4ff;
  background: #0c1d35;
  overflow: hidden;
  border-radius: 14px;
  container-type: inline-size;
  --line: #263e5b;
  --cyan: #64e5fa;
  --height: clamp(630px, 70vh, 820px);
}
.full {
  position: fixed;
  inset: 0;
  z-index: 3000;
  margin: 0;
  border-radius: 0;
  display: flex;
  flex-direction: column;
  --height: auto;
}
.graph button,
.graph input,
.graph select {
  font: inherit;
  color: inherit;
  cursor: pointer;
  border: none;
  background: none;
  padding: 0;
}
.graph button:hover,
.graph select:hover {
  color: white;
  background: #234267;
}
.graph button:focus-visible,
.graph select:focus-visible {
  outline: 2px solid var(--cyan);
}
.toolbar,
.toolbar strong,
form,
.controls,
.legend,
.legend span,
.foot,
.body small,
.item {
  display: flex;
  align-items: center;
  gap: 8px;
}
.toolbar {
  padding: 14px 19px;
  gap: 16px;
  border-bottom: 1px solid var(--line);
  flex-wrap: wrap;
}
.toolbar strong {
  font-size: 17px;
  letter-spacing: 1px;
  margin-right: auto;
}
.toolbar strong .el-icon {
  color: var(--cyan);
  font-size: 22px;
}
form,
.controls {
  border: 1px solid #36506f;
  border-radius: 8px;
  padding: 2px;
  background: #09182e;
  gap: 1px;
  color: #d4e5fc;
}
form {
  padding-left: 10px;
}
.graph input {
  width: 112px;
  cursor: text;
  padding-left: 6px;
  outline: none;
}
form:focus-within {
  border-color: var(--cyan);
}
.graph input::placeholder,
small,
.foot,
.inspector p {
  color: #abbfd9;
}
.toolbar button {
  height: 30px;
  min-width: 31px;
  padding: 0 6px;
  display: grid;
  place-items: center;
  border-radius: 5px;
}
.workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 244px;
  height: var(--height);
  flex: 1;
  min-height: 0;
}
.map {
  min-width: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background:
    radial-gradient(ellipse at 48% 45%, #16467866, transparent 72%),
    linear-gradient(#619edf0b 1px, transparent 1px) center/26px 26px,
    linear-gradient(90deg, #619edf0b 1px, transparent 1px) center/26px 26px,
    linear-gradient(145deg, #10294a, #07152b 74%);
}
.legend,
.foot {
  font-size: 12px;
  gap: 17px;
  padding: 12px 18px;
  color: #c0d4ed;
  flex-wrap: wrap;
}
.legend i {
  background: var(--tone);
  width: 8px;
  height: 8px;
  border-radius: 50%;
  box-shadow: 0 0 9px color-mix(in srgb, var(--tone) 45%, transparent);
}
.legend select,
.legend button {
  margin-left: auto;
  background: #142c49;
  border: 1px solid #335071;
  border-radius: 6px;
  padding: 5px 9px;
  max-width: 254px;
}
.foot span:last-child {
  margin-left: auto;
}
.canvas {
  position: relative;
  overflow: hidden;
  flex: 1;
  touch-action: none;
  user-select: none;
  cursor: grab;
}
.canvas:active {
  cursor: grabbing;
}
.plane {
  position: absolute;
  left: 50%;
  top: 50%;
  width: 0;
  height: 0;
}
.plane > svg {
  position: absolute;
  overflow: visible;
  pointer-events: none;
}
.directory {
  --tone: #ffc16a;
}
.concept {
  --tone: #61ddff;
}
.alias,
.value {
  --tone: #bea2ff;
}
.term,
.entity {
  --tone: #ffc16a;
}
.question,
.proof {
  --tone: #58e4c1;
}
.card,
.graph .relation {
  position: absolute;
  transform: translate(-50%, -50%);
}
.card {
  border-radius: 13px;
  background: linear-gradient(
    125deg,
    color-mix(in srgb, var(--tone) 14%, #102440),
    #10213e
  );
  border: 1px solid color-mix(in srgb, var(--tone) 55%, #102442);
  box-shadow: 0 6px 14px #0002;
}
.card.active,
.card:hover {
  border-color: var(--tone);
  box-shadow:
    0 0 0 4px color-mix(in srgb, var(--tone) 14%, transparent),
    0 0 28px color-mix(in srgb, var(--tone) 22%, transparent);
  background: linear-gradient(
    125deg,
    color-mix(in srgb, var(--tone) 26%, #102440),
    #132849
  );
}
.graph .body {
  width: 100%;
  height: 100%;
  padding: 8px 14px;
  text-align: left;
  border-radius: inherit;
  background: transparent;
}
.body small {
  color: var(--tone);
  font-size: 12px;
  gap: 6px;
}
.body .el-icon {
  font-size: 16px;
}
.body b,
.relation {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
  overflow-wrap: anywhere;
  line-height: 1.42;
}
.body b {
  margin-top: 4px;
  font-weight: 500;
}
.hub {
  border-radius: 22px;
}
.hub .body {
  text-align: center;
}
.hub small {
  justify-content: center;
}
.hub b {
  font-size: 18px;
  font-weight: bold;
  margin: 6px 0;
}
.tree .body {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 0 12px;
}
.tree .body b {
  margin: 0;
  -webkit-line-clamp: 2;
  font-size: 16px;
}
.tree .alias b {
  font: 15px "Segoe UI";
  -webkit-line-clamp: 1;
  color: #dfd6ff;
}
.tree .directory .body {
  flex-wrap: wrap;
  justify-content: center;
  align-content: center;
}
.directory small:last-child {
  width: 100%;
  justify-content: center;
}
.graph .fold {
  position: absolute;
  right: -11px;
  top: 50%;
  transform: translateY(-50%);
  background: #143455;
  color: #99ecff;
  border: 1px solid #5086ae;
  width: 22px;
  height: 22px;
  border-radius: 50%;
}
.graph .relation {
  border-radius: 6px;
  padding: 3px 6px;
  font-size: 12px;
  white-space: nowrap;
  max-width: 104px;
  overflow: hidden;
  text-overflow: ellipsis;
  background: #0b1d35;
  color: #cbe6ff;
  border: 1px solid #345375;
}
.inspector {
  overflow: auto;
  border-left: 1px solid var(--line);
  padding: 20px 16px;
  scrollbar-width: thin;
  scrollbar-color: #385777 transparent;
  overflow-wrap: anywhere;
}
.inspector small {
  display: block;
  letter-spacing: 1px;
  margin-bottom: 9px;
}
.inspector h3 {
  font-size: 18px;
  margin: 0;
  line-height: 1.5;
}
.inspector p {
  font-size: 13px;
  line-height: 1.75;
  white-space: pre-line;
  max-height: 154px;
  overflow: auto;
}
.inspector button {
  font-size: 13px;
  text-align: left;
  padding: 8px;
  width: 100%;
  border-radius: 6px;
  line-height: 1.55;
  color: #c5d6eb;
}
.inspector .trace {
  background: #154265;
  color: #98edff;
  margin: 8px 0 22px;
  text-align: center;
}
.item span {
  flex: none;
  font: 12px monospace;
  color: #8ba8c7;
}
.inspector .chosen {
  color: var(--cyan);
  background: #153352;
}
@container (max-width:1020px) {
  .workspace {
    grid-template-columns: 1fr;
    grid-template-rows: minmax(0, 1fr) auto;
  }
  .inspector {
    border-top: 1px solid var(--line);
    padding: 10px 16px;
    max-height: 120px;
  }
  .inspector .item,
  .inspector small {
    display: none;
  }
  .inspector h3,
  .inspector p {
    display: inline;
    margin-right: 12px;
    font-size: 14px;
  }
  .inspector button {
    width: auto;
    margin: 0 4px;
  }
}
@container (max-width:680px) {
  .toolbar,
  .legend,
  .foot {
    padding: 9px;
    gap: 6px;
  }
  .toolbar strong {
    width: 100%;
  }
  form {
    flex: 1;
  }
  .graph input {
    width: 85px;
    flex: 1;
  }
  .legend select {
    max-width: 125px;
  }
  .foot span:last-child {
    display: none;
  }
}
.instance .hub b {
  text-wrap: balance;
  font-size: 17px;
}
.instance .hub {
  border-radius: 42px;
  outline: 1px solid #ffc16a55;
  outline-offset: 9px;
}
.proof b {
  margin-bottom: 6px;
}
@container (max-width:680px) {
  .instance .hub b {
    font-size: 15px;
  }
  .tree .body b {
    font-size: 14px;
  }
  .graph .relation {
    font-size: 11px;
    padding: 3px;
  }
}
@container (max-width:1020px) {
  .inspector .excerpt {
    display: none;
  }
  .inspector .trace {
    margin: 4px;
  }
}
@container (max-width:640px) {
  .graph .body {
    padding: 4px 8px;
  }
  .body b {
    font-size: 15px;
    line-height: 1.22;
  }
  .tree .body b {
    font-size: 16px;
  }
  .body small {
    font-size: 14px;
  }
  .graph .relation {
    font-size: 14px;
  }
  .tree .alias b {
    font-size: 13px;
  }
}
.graph.full {
  overscroll-behavior: contain;
  overflow: auto;
}
</style>
