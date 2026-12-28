<script setup lang="ts">
import {
  computed,
  nextTick,
  ref,
  shallowRef,
  onMounted,
  onBeforeUnmount,
  watch,
} from "vue";
import {
  Search,
  FullScreen,
  VideoPause,
  VideoPlay,
  Aim,
  Connection,
  Collection,
  Box,
  Document,
  ArrowLeft,
  ArrowRight,
  Plus,
  Minus,
} from "@element-plus/icons-vue";
import { concepts, citeKey, type Report, type Row, type Cite } from "./model";
import { layout, type Point, type Link, type Kind } from "./graphLayout";
import { placeLabels } from "./labelPlacement";
import { paintSky } from "./sky";
const props = defineProps<{
  mode: "tree" | "tbox" | "abox";
  report: Report;
  catalog?: boolean;
  label: (id: string) => string;
}>();
const emit = defineEmits<{ trace: [title: string, refs: Cite[]] }>();
const tree = props.mode === "tree",
  instance = props.mode === "abox";
const title = tree ? "概念层级" : instance ? "实例全景" : "关系结构";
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
  pick = shallowRef<Row>(),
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
  hover.value = "";
  current.value = id;
  pick.value = r;
  if (tree) {
    closed.value.delete(root);
    path.value.slice(0, -1).forEach((k) => closed.value.delete(k));
  }
}
function ifMouse(e: PointerEvent, key: string) {
  if (e.pointerType === "mouse" && !pointers.size) hover.value = key;
}
const colors: Record<Kind, string> = {
  root: "#52f4ff",
  concept: tree ? "#53d9ff" : "#ffbd68",
  alias: "#b89aff",
  question: "#60efbe",
  type: "#52ebff",
  entity: "#ffbe64",
  proof: "#a88bff",
  value: "#c5a7ff",
  term: "#ffbe65",
};
const kinds: Record<Kind, string> = {
  root: "目录",
  concept: "概念",
  alias: "别名",
  question: "能力问题",
  type: "类型",
  entity: "实例",
  proof: "原文证据",
  value: "属性值",
  term: "来源术语",
};
const narrow = ref(false),
  local = ref(false),
  quiet = ref(false),
  focused = ref(false),
  inspect = ref(false),
  hover = ref(""),
  chosenKey = ref("");
const reading = computed(() => instance && props.catalog && narrow.value);
const scene = computed(() =>
  layout({
    mode: props.mode,
    ids,
    rows,
    current: current.value,
    branch,
    closed: closed.value,
    facts,
    name,
    pages,
    narrow: narrow.value,
    local: local.value,
  }),
);
const legend = computed(() =>
  Array.from(new Set(scene.value.nodes.map((n) => n.kind))),
);
const sky = ref<HTMLCanvasElement>(),
  canvas = ref<HTMLElement>(),
  scale = ref(1),
  tx = ref(0),
  ty = ref(0);
const baseScale = ref(1);
const selected = computed(() =>
  scene.value.nodes.find((n) => n.key === chosenKey.value),
);
const activeKey = computed(() => {
  if (props.catalog && instance && focused.value) return chosenKey.value;
  if (instance && !focused.value && !inspect.value) return hover.value;
  return hover.value || selected.value?.key || current.value;
});
const near = computed(() => {
  const k = activeKey.value;
  const hot = new Set([k]);
  if (tree) {
    let id = scene.value.nodes.find((n) => n.key === k)?.owner || k;
    while (id) {
      hot.add(id);
      id = parent.get(id) || "";
    }
    hot.add("directory");
  }
  for (const l of scene.value.lines) {
    if (l.a.key === k) hot.add(l.b.key);
    if (l.b.key === k) hot.add(l.a.key);
  }
  return hot;
});
const bright = (l: Link) =>
  (instance && !activeKey.value) ||
  (near.value.has(l.a.key) && near.value.has(l.b.key));
const canSwitch = computed(
  () =>
    !instance &&
    !narrow.value &&
    rows.some((r) => r.predicate === "o4:coversCQ"),
);
const labels = computed(() => {
  const seen = new Set<string>();
  return scene.value.lines.filter((l) => {
    if (!l.label) return false;
    if (local.value || !canSwitch.value) return true;
    if (!bright(l)) return false;
    const k = l.a.key + "/" + l.label;
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
});
const highlighted = computed(() => !!hover.value || focused.value);
const material = computed(() =>
  refs.value.length ? materials.get(citeKey(refs.value[0])) : undefined,
);
const excerpt = computed(() => {
  const text = material.value?.text || "";
  const label = name(current.value);
  const at = label ? text.indexOf(label) : -1;
  return at < 0
    ? { start: text, hit: "", end: "" }
    : {
        start: text.slice(0, at),
        hit: label,
        end: text.slice(at + label.length),
      };
});
const definition = computed(
  () =>
    facts(current.value).find((r) => r.predicate === "skos:definition")?.object,
);
const titleText = computed(() => selected.value?.text || name(detail.value));
function focus(id: string, r?: Row, key = id) {
  select(id, r);
  chosenKey.value = key;
  focused.value = true;
  inspect.value = true;
  if (instance && props.catalog) nextTick(locate);
  if (!tree && !instance && !scene.value.nodes.some((n) => n.id === id))
    local.value = true;
}
function reveal(id: string) {
  focus(id);
  canvas.value?.closest(".graph")?.scrollIntoView({ block: "start" });
}
function reset() {
  focused.value = false;
  inspect.value = false;
  hover.value = "";
  chosenKey.value = "";
  pick.value = undefined;
  fit();
}
function changeView() {
  local.value = !local.value;
  reset();
}
function click(c: Point) {
  if (c.kind === "root") {
    toggle(root);
    return;
  }
  if (c.refs) {
    full.value = false;
    emit("trace", c.text, c.refs);
    return;
  }
  if (ids.includes(c.id) && !c.row) {
    focus(c.id);
    return;
  }
  const links = scene.value.lines.filter((l) => l.b === c);
  const edge = links.find((l) => l.a.id === current.value) || links[0];
  if (c.owner || edge) focus(c.owner || edge!.a.id, c.row || edge?.row, c.key);
}
function clickEdge(l: Link) {
  if (l.b.refs) click(l.b);
  else focus(l.a.id, l.row, l.b.key);
}
function search(delta: number) {
  if (instance && !query.value.trim()) return reset();
  const a = matches.value;
  if (!a.length) {
    reset();
    return;
  }
  if (!query.value.trim() && !delta) {
    reset();
    return;
  }
  const i = a.indexOf(current.value);
  const id = a[i < 0 ? 0 : (i + delta + a.length) % a.length];
  if (instance && props.catalog) return focus(id);
  select(id);
  if (!tree && !instance && !scene.value.nodes.some((n) => n.id === id))
    local.value = true;
  chosenKey.value = id;
  focused.value = true;
  fit();
  if (scale.value < 0.68) locate();
}
function toggle(id: string) {
  if (closed.value.has(id)) closed.value.delete(id);
  else closed.value.add(id);
  reset();
}
function fit() {
  const el = canvas.value;
  if (!el) return;
  // Opening the inspector changes the canvas size, not the graph breakpoint.
  narrow.value = instance && props.catalog
    ? (el.closest(".graph")?.clientWidth ?? el.clientWidth) <= 735
    : el.clientWidth < 735;
  if (reading.value) {
    el.style.setProperty("--half", el.clientHeight / 2 + "px");
    if (!focused.value) el.scrollTop = 0;
    return;
  }
  if (instance && props.catalog) el.scrollTop = 0;
  const s = scene.value;
  baseScale.value = Math.min(
    el.clientWidth / s.width,
    el.clientHeight / s.height,
  );
  scale.value = baseScale.value;
  tx.value = ty.value = 0;
}
function locate() {
  if (reading.value) {
    const el = canvas.value;
    const card = el?.querySelector<HTMLElement>(".entity.chosen");
    if (el && card) {
      const gap = Math.max(0, (el.clientHeight - card.offsetHeight) / 2);
      el.scrollTop = card.offsetTop - gap;
    }
    return;
  }
  const c =
    selected.value || scene.value.nodes.find((n) => n.id === current.value);
  if (!c) return;
  scale.value = instance && props.catalog
    ? Math.min(1.15, (canvas.value!.clientWidth - 24) / (c.width || 438))
    : Math.max(baseScale.value, 1.05);
  tx.value = -c.x * scale.value;
  ty.value = -c.y * scale.value;
}
function zoom(f: number, x = 0, y = 0) {
  const z = Math.max(
    baseScale.value * 0.28,
    Math.min(Math.max(4, baseScale.value * 3), scale.value * f),
  );
  if (!scale.value) return;
  tx.value = x + ((tx.value - x) * z) / scale.value;
  ty.value = y + ((ty.value - y) * z) / scale.value;
  scale.value = z;
}
function wheel(e: WheelEvent) {
  if (reading.value) return;
  e.preventDefault();
  const b = canvas.value!.getBoundingClientRect();
  zoom(
    Math.exp(-Math.max(-150, Math.min(150, e.deltaY)) * 0.0015),
    e.clientX - b.left - b.width / 2,
    e.clientY - b.top - b.height / 2,
  );
}
const pointers = new Map<number, { x: number; y: number }>();
function pan(e: PointerEvent) {
  if (reading.value) return;
  if ((e.target as Element).closest("button") || e.button !== 0) return;
  canvas.value!.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
}
function move(e: PointerEvent) {
  const pt = pointers.get(e.pointerId);
  if (!pt) return;
  if (pointers.size === 1) {
    tx.value += e.clientX - pt.x;
    ty.value += e.clientY - pt.y;
  } else {
    const other = [...pointers.values()].find((p) => p !== pt)!;
    const b = canvas.value!.getBoundingClientRect();
    zoom(
      Math.hypot(e.clientX - other.x, e.clientY - other.y) /
        Math.max(1, Math.hypot(pt.x - other.x, pt.y - other.y)),
      (pt.x + other.x - b.width) / 2 - b.left,
      (pt.y + other.y - b.height) / 2 - b.top,
    );
  }
  pt.x = e.clientX;
  pt.y = e.clientY;
}
function escape(e: KeyboardEvent) {
  if (
    e.key === "Escape" &&
    !document.querySelector(".el-drawer[aria-modal=true]")
  ) {
    if (full.value) full.value = false;
    else reset();
  }
}
function avoidOverlaps() {
  if (instance) return;
  const plane = canvas.value?.querySelector<HTMLElement>(".plane");
  if (plane)
    placeLabels(plane, scale.value, scene.value.width, scene.value.height);
}
watch([labels, scene, baseScale], avoidOverlaps, { flush: "post" });
const observer = new ResizeObserver(() => {
  fit();
  // The first inspector layout must keep the selection centered after resize.
  if (instance && props.catalog && focused.value) nextTick(locate);
});
onMounted(() => {
  if (!canvas.value || !sky.value) return;
  observer.observe(canvas.value);
  paintSky(sky.value);
  fit();
  window.addEventListener("keydown", escape);
  avoidOverlaps();
  const graph = canvas.value.closest(".graph");
  if (graph && graph.getBoundingClientRect().bottom > innerHeight)
    graph.scrollIntoView({ block: "start" });
});
onBeforeUnmount(() => {
  observer.disconnect();
  window.removeEventListener("keydown", escape);
});
watch(
  [current, local],
  () => {
    if (!instance && (local.value || narrow.value)) fit();
  },
  { flush: "post" },
);
</script>
<template>
  <section
    v-if="ids.length"
    class="graph"
    :class="{
      full,
      tree,
      instance,
      quiet,
      compact: instance && narrow,
      dense: 'dense' in scene && scene.dense,
    }"
  >
    <canvas ref="sky" aria-hidden="true" class="sky" />
    <header>
      <div class="title">
        <el-icon
          ><component
            :is="tree ? Collection : instance ? Box : Connection" /></el-icon
        ><strong>{{ title }}</strong
        ><span>{{ ids.length }} {{ instance ? "个实例" : "个概念" }}</span>
      </div>
      <form @submit.prevent="search(1)" class="glass">
        <el-icon><Search /></el-icon
        ><input
          type="search"
          v-model="query"
          @input="search(0)"
          placeholder="搜索定位"
          aria-label="搜索定位"
        />
        <template v-if="!instance || query.trim()">
          <span>{{ matches.indexOf(current) + 1 }} / {{ matches.length }}</span>
          <button type="button" title="上一个" @click="search(-1)">
            <el-icon><ArrowLeft /></el-icon>
          </button>
          <button title="下一个">
            <el-icon><ArrowRight /></el-icon>
          </button>
        </template>
      </form>
      <button
        class="glass view"
        v-if="tree"
        @click="closed.size ? (closed.clear(), reset()) : toggle(root)"
      >
        {{ closed.size ? "全部展开" : "全部折叠" }}
      </button>
      <button class="glass view" v-else-if="canSwitch" @click="changeView">
        {{ local ? "全局视图" : "属性邻域" }}
      </button>
      <button
        class="glass motion"
        :title="quiet ? '开启光流' : '暂停光流'"
        @click="quiet = !quiet"
      >
        <el-icon><component :is="quiet ? VideoPlay : VideoPause" /></el-icon>
      </button>
      <button
        class="glass"
        :title="full ? '退出全屏' : '全屏'"
        @click="full = !full"
      >
        <el-icon><FullScreen /></el-icon>
      </button>
    </header>
    <div class="main">
      <div
        ref="canvas"
        class="canvas"
        :class="{ reading, zoomed: reading && focused }"
        @pointerdown="pan"
        @pointermove="move"
        @lostpointercapture="pointers.delete($event.pointerId)"
        @wheel="wheel"
        @dblclick.self="fit"
      >
        <div
          class="plane"
          :class="{ focused: highlighted }"
          :style="{
            transform:
              'translate3d(' + tx + 'px,' + ty + 'px,0) scale(' + scale + ')',
          }"
        >
          <svg width="1" height="1" aria-hidden="true">
            <defs>
              <marker
                v-for="k in legend"
                :key="k"
                :id="'tip-' + k"
                markerUnits="userSpaceOnUse"
                markerWidth="9"
                markerHeight="9"
                refX="8"
                refY="4.5"
                orient="auto-start-reverse"
              >
                <path d="M0 0L9 4.5L0 9L2 4.5Z" :fill="colors[k]" />
              </marker>
            </defs>
            <g
              v-for="(l, i) in scene.lines"
              :key="i"
              :class="{ hot: bright(l) }"
              :style="{ '--t': colors[l.b.kind] }"
            >
              <path
                :d="l.d"
                class="filament"
                :marker-end="
                  !tree && !l.reverse ? 'url(#tip-' + l.b.kind + ')' : undefined
                "
                :marker-start="
                  l.reverse ? 'url(#tip-' + l.b.kind + ')' : undefined
                "
              />
              <path
                v-if="bright(l)"
                :d="l.d"
                class="flow"
                pathLength="100"
                :class="{ back: l.reverse }"
              />
            </g>
          </svg>
          <template v-for="(l, i) in labels" :key="'r' + i">
            <button
              class="relation"
              :class="{ muted: !bright(l) }"
              :style="{
                left: l.lx + 'px',
                top: l.ly + 'px',
                '--t': colors[l.b.kind],
              }"
              :title="l.label"
              @click="clickEdge(l)"
            >
              {{ l.label }}
            </button>
          </template>
          <button
            v-for="c in scene.nodes"
            :key="c.key"
            class="card"
            :class="[
              c.kind,
              c.align || 'below',
              {
                chosen: reading && focused && c.key === chosenKey,
                lit: near.has(c.key),
                active: c.key === activeKey,
                core: c.size >= 34,
              },
            ]"
            :style="{
              height: c.height ? c.height + 'px' : undefined,
              left: c.x + 'px',
              top: c.y + 'px',
              '--t': colors[c.kind],
              '--d': c.size + 'px',
              '--w': (c.width || 205) + 'px',
            }"
            :title="c.text"
            @pointermove="ifMouse($event, c.key)"
            @pointerleave="hover = ''"
            @click="click(c)"
          >
            <template v-if="c.fields">
              <span class="ordinal">{{ c.note }}</span>
              <span class="record">
                <small v-if="!narrow && !('dense' in scene && scene.dense)"
                  >实例名称</small
                >
                <b
                  ><template
                    v-for="(part, j) in c.text.split(/(\d+(?:\.\d+)?)/)"
                    :key="j"
                    ><em v-if="j % 2">{{ part }}</em
                    ><template v-else>{{ part }}</template></template
                  ></b
                >
                <span
                  v-for="(field, j) in c.fields"
                  :key="j"
                  class="attribute"
                  :class="field.tone"
                >
                  <strong>{{ field.label }}</strong> {{ field.value }}
                </span>
              </span>
            </template>
            <template v-else>
              <i class="orb"></i>
              <span class="caption"
                ><b>{{ c.text }}</b
                ><small v-if="c.note">{{ c.note }}</small></span
              >
            </template>
          </button>
        </div>
      </div>
      <aside v-if="inspect" class="inspector glass">
        <div class="panelhead">
          <span>{{
            pick ? name(pick.predicate) : instance ? "实例详情" : "概念详情"
          }}</span><button title="收起详情" @click="inspect = false">×</button>
        </div>
        <h3>{{ titleText }}</h3>
        <p v-if="pick">
          {{ name(pick.subject) }} → {{ name(pick.predicate) }} →
          {{ name(pick.object) }}
        </p>
        <p v-else-if="definition">{{ definition }}</p>
        <div class="actions">
          <button
            v-if="tree && (branch.has(current) || aliases(current).length)"
            @click="toggle(current)"
          >
            {{ closed.has(current) ? "展开分支" : "折叠分支" }}
          </button>
          <button v-if="!tree && canSwitch" @click="changeView">
            {{ local ? "全局视图" : "查看全部属性" }}
          </button>
          <button @click="reset">退出聚焦</button>
        </div>
        <template v-if="refs.length">
          <div class="sourceTitle">
            原文证据 <span v-if="pages(refs)">第 {{ pages(refs) }} 页</span>
          </div>
          <blockquote>
            {{ excerpt.start }}<mark v-if="excerpt.hit">{{ excerpt.hit }}</mark
            >{{ excerpt.end }}
          </blockquote>
          <button class="trace" @click="trace">
            证据追溯 · {{ refs.length }} 个单元 ↗
          </button>
        </template>
        <div class="sourceTitle">关联断言 · {{ related.length }}</div>
        <button
          v-for="r in related"
          :key="r.id"
          class="fact"
          :class="{ picked: pick === r }"
          @click="focus(current, r, r.id)"
        >
          <span
            >{{ name(r.predicate) }}
            {{ r.subject === current ? "→" : "←" }}</span
          >{{ name(other(r)) }}
        </button>
      </aside>
    </div>
    <footer>
      <div class="legend">
        <span v-for="k in legend" :key="k" :style="{ '--t': colors[k] }"
          ><i />{{ kinds[k] }}</span
        >
      </div>
      <div class="trail">
        <template v-if="tree">
          <button @click="reset">目录</button>
          <button v-for="id in path" :key="id" @click="focus(id)">
            › {{ name(id) }}
          </button>
        </template>
        <select
          v-else-if="!instance"
          aria-label="聚焦邻域"
          :value="current"
          @change="focus(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="id in ids" :key="id" :value="id">
            {{ name(id) }}
          </option>
        </select>
        <button v-if="!inspect" title="查看详情" @click="inspect = true">
          <el-icon><Document /></el-icon>详情
        </button>
        <button
          v-if="!inspect"
          class="trace"
          :disabled="!refs.length"
          title="证据追溯"
          @click="trace"
        >
          溯源 ↗
        </button>
        <button v-if="focused" @click="reset">{{ instance && catalog ? "返回全景" : "退出聚焦" }}</button>
      </div>
      <span v-if="reading">{{ focused ? "已放大" : "上下滚动 · 点按放大" }}</span>
      <div v-else class="controls glass">
        <button title="缩小" @click="zoom(0.8)">
          <el-icon><Minus /></el-icon>
        </button>
        <button title="适应画布" @click="fit">
          {{ Math.round((scale / baseScale) * 100) }}%
        </button>
        <button title="放大" @click="zoom(1.25)">
          <el-icon><Plus /></el-icon>
        </button>
        <button title="定位当前节点" @click="locate">
          <el-icon><Aim /></el-icon>
        </button>
      </div>
    </footer>
  </section>
  <p v-else>暂无可绘制的{{ title }}数据。</p>
  <section v-if="catalog && instance" class="catalog">
    <h3>全部实例与属性 · {{ ids.length }} 个实例</h3>
    <div v-for="id in ids" :key="id">
      <el-button link type="primary" @click="reveal(id)">{{ name(id) }} ↗</el-button>
      <p v-for="r in facts(id)" :key="r.id">
        <button @click="emit('trace', name(id), r.evidence)">
          {{ name(r.predicate) }} · {{ name(r.object) }}
        </button>
      </p>
    </div>
  </section>
</template>
<style scoped>
.catalog {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(310px,100%), 1fr));
  gap: 12px;
}
.catalog .el-button {
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  text-align: left;
  line-height: 1.5;
}
.catalog h3 { grid-column: 1 / -1; }
.catalog > div { background: #f3f8fa; padding: 14px; border-radius: 10px; }
.catalog p { margin: 6px 0; }
.catalog p button { border: 0; background: none; text-align: left; cursor: pointer; color: #264464; overflow-wrap: anywhere; }
.catalog p button:hover { text-decoration: underline; }
.graph {
  --rim: #96bcff30;
  --aqua: #74f2ff;
  position: relative;
  isolation: isolate;
  container-type: inline-size;
  display: flex;
  flex-direction: column;
  background: #030818;
  color: #ecf6ff;
  height: clamp(585px, 81dvh, 1020px);
  border-radius: 18px;
  overflow: hidden;
  scroll-margin-top: 66px;
  box-shadow: 0 12px 34px #041e441e;
  border: 1px solid #142644;
}
.graph.full {
  position: fixed;
  inset: 0;
  z-index: 3000;
  margin: 0;
  height: 100dvh;
  border: 0;
  border-radius: 0;
  overscroll-behavior: contain;
}
:global(body:has(.graph.full)) {
  overflow: hidden;
}
.sky,
.graph::before {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  z-index: -2;
  pointer-events: none;
}
.graph::before {
  content: "";
  z-index: -1;
  background:
    radial-gradient(ellipse at 46% 46%, #0b439044, transparent 58%),
    radial-gradient(ellipse at 79% 66%, #52298924, transparent 53%),
    linear-gradient(#07132588, transparent 23%, transparent 78%, #020716c9);
}
.graph button,
.graph input,
.graph select {
  font: inherit;
  color: inherit;
  border: 0;
  background: none;
  padding: 0;
  cursor: pointer;
}
.graph button:focus-visible,
.graph select:focus-visible {
  outline: 2px solid #70e6ff;
  outline-offset: 4px;
}
.graph .glass {
  background: linear-gradient(125deg, #122842d9, #071326d9);
  border: 1px solid var(--rim);
  box-shadow:
    0 8px 26px #0003,
    inset 0 1px #ffffff08;
  border-radius: 12px;
  backdrop-filter: blur(16px);
}
header,
footer,
.title,
form,
.controls,
.legend,
.legend span,
.trail,
.trail button,
.panelhead,
.sourceTitle,
.actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
header,
footer {
  padding: 20px 24px 0;
  flex-wrap: wrap;
  position: relative;
  z-index: 2;
}
.title {
  margin-right: auto;
  gap: 12px;
}
.title .el-icon {
  color: var(--aqua);
  font-size: 23px;
  filter: drop-shadow(0 0 9px #42e8ff77);
}
.title strong {
  font-size: 20px;
  font-weight: 600;
  letter-spacing: 2px;
}
.title span {
  font-size: 12px;
  color: #b3c8e6;
  border-left: 1px solid #aec9ff46;
  padding-left: 12px;
}
form,
.controls {
  gap: 1px;
  padding: 3px;
}
form {
  padding-left: 13px;
  color: #9db7da;
}
form:focus-within {
  border-color: #61dcee !important;
}
.graph input {
  width: 130px;
  min-width: 0;
  padding: 0 7px;
  cursor: text;
  font-size: 13px;
  color: white;
  outline: none;
}
.graph input::placeholder {
  color: #adc4de;
}
form span,
.controls {
  font:
    12px "Segoe UI",
    sans-serif;
  font-variant-numeric: tabular-nums;
}
form span {
  padding: 0 8px;
}
header button,
.controls button,
.panelhead button {
  display: grid;
  place-items: center;
  min-width: 32px;
  height: 32px;
  border-radius: 8px !important;
}
header > button.glass {
  height: 40px;
  min-width: 40px;
}
header .view.glass {
  padding: 0 16px;
  font-size: 13px;
}
header button:hover,
footer button:hover,
.panelhead button:hover,
.actions button:hover,
.fact:hover {
  color: white;
  background: #63ceff25;
}
.main {
  flex: 1;
  min-height: 0;
  display: flex;
  position: relative;
}
.canvas {
  position: relative;
  flex: 1;
  min-width: 0;
  touch-action: none;
  cursor: grab;
  user-select: none;
  overflow: hidden;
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
  will-change: transform;
}
.plane > svg {
  overflow: visible;
  position: absolute;
  pointer-events: none;
}
.filament,
.flow {
  fill: none;
}
.filament,
.flow {
  stroke: var(--t);
  stroke-width: 1.25;
  stroke-opacity: 0.6;
}
.hot .filament {
  stroke-width: 1.9;
  stroke-opacity: 0.98;
  filter: drop-shadow(0 0 4px var(--t));
}
.flow {
  stroke: #fff;
  stroke-width: 2;
  stroke-opacity: 0.94;
  stroke-linecap: round;
  stroke-dasharray: 4 96;
  animation: drift 4s linear infinite;
  filter: drop-shadow(0 0 3px var(--t));
}
.flow.back {
  animation-direction: reverse;
}
@keyframes drift {
  to {
    stroke-dashoffset: -100;
  }
}
.plane.focused g:not(.hot) {
  opacity: 0.23;
}
.graph .card {
  position: absolute;
  display: grid;
  place-items: center;
  transform: translate(-50%, -50%);
  width: max(34px, var(--d));
  height: max(34px, var(--d));
  border-radius: 100%;
  isolation: isolate;
  z-index: 2;
  outline-offset: 4px;
}
.card.active,
.card:hover {
  z-index: 5;
}
.focused .card:not(.lit) {
  opacity: 0.41;
}
.orb {
  position: absolute;
  width: var(--d);
  height: var(--d);
  border-radius: 50%;
  color: var(--t);
  background: radial-gradient(
    circle at 37% 29%,
    white 0,
    color-mix(in srgb, currentColor 67%, white) 11%,
    currentColor 35%,
    color-mix(in srgb, currentColor 46%, #071c44) 72%,
    currentColor 99%
  );
  box-shadow:
    inset 0 0 0 1px #e5ffff9e,
    inset -1px -1px 4px currentColor,
    0 0 calc(var(--d) * 0.55) color-mix(in srgb, currentColor 55%, transparent),
    0 0 calc(var(--d) * 1.7) color-mix(in srgb, currentColor 38%, transparent);
}
.orb::before,
.orb::after,
.core::before,
.core::after {
  content: "";
  position: absolute;
  inset: -5px;
  border: 1px solid currentColor;
  opacity: 0.34;
  border-radius: 50%;
  pointer-events: none;
}
.orb::after {
  inset: -10px;
  opacity: 0.14;
}
.alias .orb::after,
.question .orb::after {
  display: none;
}
.core .orb,
.active .orb {
  box-shadow:
    inset 0 0 8px #c4ffff,
    0 0 14px currentColor,
    0 0 55px color-mix(in srgb, currentColor 58%, transparent),
    0 0 111px color-mix(in srgb, currentColor 45%, transparent);
}
.core::before,
.core::after {
  inset: -36%;
  color: var(--t);
  border: 1px dashed currentColor;
  opacity: 0.38;
}
.core::after {
  inset: -81% -140%;
  transform: rotate(-27deg) scaleY(0.39);
  opacity: 0.42;
  border-style: solid;
}
.active .orb::before,
.card:hover .orb::before {
  inset: -8px;
  opacity: 1;
  border: 2px solid var(--t);
  box-shadow: 0 0 8px color-mix(in srgb, var(--t) 44%, transparent);
}
.caption {
  position: absolute;
  width: max-content;
  max-width: var(--w);
  line-height: 1.52;
  font-size: 17px;
  color: #f2f8ff;
  text-shadow:
    0 2px 3px #000,
    0 0 7px #020713,
    0 0 11px #020713;
  background: radial-gradient(ellipse, #061122ac, transparent 76%);
  overflow-wrap: anywhere;
}
.caption b {
  font-weight: 600;
  text-wrap: balance;
}
.caption small {
  display: block;
  font-size: 13px;
  color: #b1d8ed;
  font-weight: 400;
  line-height: 1.4;
}
.alias .caption,
.value .caption {
  font-size: 15px;
  color: #decfff;
}
.alias b,
.question b,
.value b {
  font-weight: 400;
}
.question .caption {
  font-size: 14.5px;
  color: #e3fff9;
}
.core .caption {
  font-size: 20px;
  letter-spacing: 1px;
}
.active .caption b,
.card:hover .caption b {
  color: var(--t);
  text-shadow:
    0 0 5px #020714,
    0 0 16px color-mix(in srgb, var(--t) 55%, transparent);
}
.below .caption {
  top: calc(50% + var(--d) / 2 + 13px);
}
.above .caption {
  bottom: calc(50% + var(--d) / 2 + 13px);
}
.left .caption {
  right: calc(50% + var(--d) / 2 + 16px);
  text-align: right;
}
.right .caption {
  left: calc(50% + var(--d) / 2 + 16px);
  text-align: left;
}
.core.below .caption {
  top: calc(100% + 22px);
}
.graph .relation {
  position: absolute;
  z-index: 3;
  transform: translate(-50%, -50%);
  font-size: 13px;
  padding: 3px 9px;
  line-height: 1.45;
  white-space: nowrap;
  color: var(--t);
  border-radius: 18px;
  background: #071429ef;
  border: 1px solid color-mix(in srgb, var(--t) 38%, transparent);
}
.graph .relation:hover {
  border-color: var(--t);
}
.focused .relation.muted {
  opacity: 0.25;
}
footer {
  padding: 0 24px 19px;
  justify-content: space-between;
  color: #bcd1e5;
  font-size: 13px;
}
.legend {
  gap: 16px;
}
.legend span {
  gap: 7px;
}
.legend i {
  width: 7px;
  height: 7px;
  background: var(--t);
  border-radius: 50%;
  box-shadow: 0 0 10px var(--t);
}
.trail {
  min-width: 0;
  gap: 4px;
  flex-wrap: wrap;
}
.trail button,
.trail select,
.actions button {
  border-radius: 7px;
  padding: 6px 8px;
  font-size: 13px;
  gap: 4px;
}
.trail select {
  min-width: 0;
  max-width: 210px;
  background: #0a192e;
  border: 1px solid var(--rim);
}
.trail .trace {
  color: var(--aqua);
}
.controls button {
  min-width: 34px;
  padding: 0 5px;
}
.controls button:nth-child(2) {
  min-width: 50px;
}
.controls .el-icon {
  font-size: 15px;
}
.inspector {
  width: clamp(270px, 24%, 360px);
  margin: 16px 22px 16px 0;
  overflow: auto;
  scrollbar-width: thin;
  scrollbar-color: #46618b transparent;
  padding: 18px 20px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.panelhead,
.sourceTitle {
  justify-content: space-between;
  color: var(--aqua);
  font-size: 13px;
}
.panelhead button {
  font-size: 21px;
  color: #c9e0fa;
}
.inspector h3 {
  margin: 4px 0 11px;
  font-size: 19px;
}
.inspector p,
blockquote {
  margin: 10px 0;
  color: #cedced;
  font-size: 13px;
}
blockquote {
  border-left: 2px solid #5497ce;
  white-space: pre-line;
  padding-left: 12px;
  max-height: 145px;
  overflow: auto;
}
.inspector .trace {
  border: 1px solid #4ae2ff55;
  border-radius: 8px;
  color: #8ef1ff;
  background: #17486877;
  width: 100%;
  padding: 8px;
}
.actions button {
  color: #b5daff;
  border: 1px solid var(--rim);
}
.sourceTitle {
  padding: 14px 0 5px;
  border-top: 1px solid var(--rim);
  margin-top: 18px;
}
.inspector .fact {
  display: block;
  text-align: left;
  font-size: 13px;
  padding: 8px 6px;
  border-radius: 6px;
  width: 100%;
}
.fact span {
  margin-right: 9px;
  color: #99b9df;
}
.inspector .picked {
  background: #51beff22;
}
@media (prefers-reduced-motion: no-preference) {
  .card,
  .plane g {
    transition: opacity 0.18s ease;
  }
}
@media (prefers-reduced-motion: reduce) {
  .flow {
    animation: none;
    display: none;
  }
}
@container (max-width:1020px) {
  header,
  footer {
    padding: 13px 13px 0;
    gap: 8px;
  }
  footer {
    padding: 0 13px 14px;
  }
  .trail {
    order: 3;
    justify-content: center;
    width: 100%;
  }
  .legend {
    gap: 11px;
  }
  .title span {
    display: none;
  }
  .inspector {
    position: absolute;
    z-index: 7;
    top: 0;
    bottom: 0;
    right: 0;
    background: #071327f5 !important;
  }
}
@container (max-width:735px) {
  .title {
    flex: 1;
    min-width: 105px;
    gap: 6px;
  }
  .title strong {
    font-size: 16px;
  }
  form {
    order: 4;
    width: 100%;
  }
  .graph input {
    flex: 1;
    width: 70px;
  }
  .legend {
    font-size: 12px;
    justify-content: center;
  }
  .inspector {
    left: 0;
    right: 0;
    top: auto;
    max-height: 55%;
    width: auto;
    margin: 8px;
    padding: 13px;
  }
  .trail select {
    max-width: 145px;
  }
  footer {
    justify-content: center;
  }
  .caption {
    font-size: 16px;
  }
  .caption small {
    font-size: 13px;
  }
  .core .caption {
    font-size: 17px;
  }
}
.graph .sky {
  object-fit: cover;
}
.graph .caption {
  filter: drop-shadow(0 0 3px #020918);
}
.graph .core .orb {
  background: radial-gradient(
    circle at 36% 26%,
    #fff 1%,
    color-mix(in srgb, currentColor 50%, #fff) 17%,
    currentColor 46%,
    color-mix(in srgb, currentColor 40%, #07194a) 75%,
    currentColor 97%
  );
  box-shadow:
    inset 0 0 8px #ddffff,
    0 0 20px currentColor,
    0 0 68px color-mix(in srgb, currentColor 58%, transparent),
    0 0 130px color-mix(in srgb, currentColor 46%, transparent);
}
.tree .concept .orb::before {
  opacity: 0.52;
}
.graph .relation {
  font-size: 14px;
}
.inspector .fact {
  overflow-wrap: anywhere;
}
@container (max-width:735px) {
  .graph .relation {
    font-size: 14px;
    padding: 3px 5px;
  }
  .graph .title span {
    display: none;
  }
  .graph .question .caption,
  .graph .value .caption {
    font-size: 16px;
  }
  .graph .canvas {
    margin-top: 6px;
  }
}
mark {
  background: #245673;
  color: #d5fbff;
  padding: 1px 2px;
  border-radius: 3px;
}
.quiet .flow {
  display: none;
}
@media (prefers-reduced-motion: reduce) {
  .graph .motion {
    display: none;
  }
}
@container (max-width:735px) {
  .graph .motion {
    display: none;
  }
}
.instance .card {
  width: var(--w);
  box-sizing: border-box;
  border-radius: 18px;
  border: 1px solid color-mix(in srgb, var(--t) 36%, transparent);
  background: linear-gradient(110deg, #132745ed, #0a1832ed);
}
.instance .card.core {
  background: radial-gradient(
    ellipse at 50% 20%,
    color-mix(in srgb, var(--t) 19%, #09152b),
    #08152ce8
  );
}
.instance .core::after,
.instance .core::before {
  display: none;
}
.instance .core .orb {
  top: 20px;
}
.instance .core .caption {
  top: 80px;
  font-size: 18px;
  line-height: 24px;
  max-width: 94%;
}
.instance.dense .core .orb {
  display: none;
}
.instance.dense .core .caption {
  top: auto;
  position: static;
}
.instance .card.entity {
  display: flex;
  align-items: center;
  gap: 17px;
  text-align: left;
  padding: 10px 20px;
  background: linear-gradient(108deg, #28304a 0%, #112442 32%, #0b1b36 100%);
  border-color: #749ac65c;
  box-shadow: 0 7px 18px #0003;
}
.instance .card.active,
.instance .card:focus-visible {
  border-color: var(--t);
  box-shadow: 0 0 22px color-mix(in srgb, var(--t) 19%, transparent);
}
.instance .focused .card:not(.lit) {
  opacity: 0.78;
}
.instance .focused .relation.muted {
  opacity: 0.8;
}
.instance .plane.focused g:not(.hot) {
  opacity: 0.65;
}
.ordinal {
  flex: none;
  font: bold 16px/36px monospace;
  text-align: center;
  width: 36px;
  border-radius: 50%;
  color: #ffce87;
  border: 1px solid #f3b56288;
  background: #ffbd6814;
}
.record {
  min-width: 0;
  overflow-wrap: anywhere;
}
.record small {
  display: block;
  color: #a8bbda;
  font-size: 13px;
  letter-spacing: 1.5px;
  line-height: 21px;
}
.record b {
  display: block;
  color: #f1f7ff;
  font-size: 18px;
  line-height: 26px;
}
.record em {
  color: #ffc471;
  font-style: normal;
  font-variant-numeric: tabular-nums;
}
.attribute {
  display: block;
  font-size: 15px;
  line-height: 22px;
}
.attribute strong {
  color: #a9c6eb;
  font-weight: 500;
}
.attribute.type,
.attribute.proof {
  display: inline-block;
  font-size: 14px;
  margin-right: 9px;
}
.attribute.type strong {
  color: #61eaff;
}
.attribute.proof strong {
  color: #c2a5ff;
}
.compact .card.entity {
  padding: 7px 10px;
  gap: 10px;
}
.compact .ordinal {
  width: 28px;
  font-size: 14px;
  line-height: 28px;
}
.compact .record b {
  font-size: 17px;
}
@container (max-width:1000px) {
  .instance .inspector {
    position: relative;
    inset: auto;
    flex: none;
    width: 260px;
  }
}
@container (max-width:735px) {
  .instance .main {
    flex-direction: column;
  }
  .instance .inspector {
    width: auto;
    max-height: 34%;
    margin: 4px 10px;
  }
  .instance .inspector .actions {
    display: none;
  }
  .instance .inspector h3 {
    margin: 0;
    font-size: 15px;
  }
  .instance .inspector .sourceTitle {
    margin: 4px 0;
  }
  .instance .inspector blockquote {
    margin: 4px 0;
    max-height: 46px;
  }
  .instance .canvas {
    min-height: 0;
  }
}
/* Compact panoramas have no edges. Use normal flow so every property wraps
   at readable size and native scrolling works with touch and keyboard. */
.canvas.reading {
  overflow: auto;
  touch-action: pan-y;
  cursor: auto;
  overflow-anchor: none;
  scrollbar-width: thin;
}
.reading .plane {
  position: relative;
  inset: auto;
  width: auto;
  height: auto;
  display: grid;
  gap: 10px;
  padding: 6px;
  transform: none !important;
}
.reading.zoomed .plane { padding-block: var(--half); }
.reading .card.entity {
  position: static;
  transform: none;
  height: auto !important;
  width: 90%;
  justify-self: center;
  min-width: 0;
  padding: 10px;
  gap: 6px;
}
.reading .card.entity.chosen {
  width: 100%;
  max-height: calc(2 * var(--half) - 8px);
  overflow-y: auto;
  scrollbar-width: thin;
  align-items: flex-start;
  background: #143655;
  border-color: var(--aqua);
}
.reading .chosen .record b { font-size: 20px; }
.reading .chosen .attribute { font-size: 17px; line-height: 1.5; }
.reading .record { flex: 1; }
.reading .ordinal { align-self: flex-start; }
</style>
