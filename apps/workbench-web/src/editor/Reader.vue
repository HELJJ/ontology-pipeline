<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  ref,
  shallowRef,
  watch,
} from "vue";
import { read, root, type API, type Focus } from "../contract";
import type { Block, Draft } from "./draft";
import TablePreview from "./TablePreview.vue";
import RichText from "./RichText.vue";

const props = defineProps<{
  doc: API["Summary"];
  page: number;
  selected: string | null;
  drafts: Map<string, Draft>;
  active: boolean;
  busy: boolean;
}>();
const emit = defineEmits<{ select: [focus: Focus] }>();
const pane = ref<HTMLElement>();
const data = shallowRef<API["Reading"]>();
const error = ref("");
const reload = ref(0);
const original = ref(false);
const margins = ref(false);
const missing = ref(new Set<string>());
watch(
  [() => props.doc.id, () => props.doc.version, reload],
  async ([id, version], _, cleanup) => {
    let active = true;
    cleanup(() => {
      active = false;
    });
    error.value = "";
    data.value = undefined;
    try {
      const result = await read<API["Reading"]>("/" + id + "/preview");
      if (!active) return;
      if (result.version !== version) throw Error("版本已更新，请重新读取文档");
      data.value = result;
    } catch (e) {
      if (active) {
        data.value = undefined;
        error.value = "解析预览加载失败 · " + String(e);
      }
    }
  },
  { immediate: true },
);
function heading(b: Block) {
  const level = b.level ?? (b.type === "doc_title" ? 1 : 2);
  return "h" + Math.min(6, Math.max(1, level));
}
function list(text: string) {
  const lines = text.trim().split(/\r?\n/);
  return lines.length && lines.every((t) => /^\s*[-*•]\s+/.test(t))
    ? lines.map((t) => t.replace(/^\s*[-*•]\s+/, ""))
    : null;
}
const pages = computed(
  () =>
    data.value?.pages.map((blocks, i) => {
      const items = blocks.map((entry, index) => {
        const draft = props.drafts.get(entry.original.id);
        const b = original.value
          ? entry.original
          : (draft?.value ?? entry.revised ?? entry.original);
        const margin = ["header", "footer", "page_number"].includes(b.type);
        return {
          entry,
          b,
          margin,
          index,
          lines: list(b.content),
          badge: original.value
            ? ""
            : draft
              ? "草稿"
              : entry.revised
                ? "已修订"
                : "",
        };
      });
      return {
        n: i + 1,
        empty: !items.length,
        excluded: items.filter((item) => item.b.excluded).length,
        items: items.filter(
          ({ margin, b }) =>
            !b.excluded &&
            (!margin || margins.value || b.id === props.selected),
        ),
      };
    }) ?? [],
);
let timer = 0;
let scrollingTo = 0;
function syncPage() {
  clearTimeout(timer);
  if (!props.active || props.drafts.size || props.busy) return;
  timer = window.setTimeout(() => {
    const el = pane.value;
    if (!el || !props.active || props.busy || props.drafts.size) return;
    const line =
      el.getBoundingClientRect().top + Math.min(100, el.clientHeight / 3);
    const section = Array.from(
      el.querySelectorAll<HTMLElement>("[data-page]"),
    ).find((s) => s.getBoundingClientRect().bottom > line);
    const target = Number(section?.dataset.page);
    if (target && target !== props.page) {
      scrollingTo = target;
      emit("select", { page: target, blockId: null });
    }
  }, 180);
}
onBeforeUnmount(() => clearTimeout(timer));
watch(
  [() => props.page, () => props.selected, () => props.active, data, original],
  async () => {
    clearTimeout(timer);
    if (!props.active || !data.value) return;
    await nextTick();
    const el = pane.value;
    if (!el) return;
    const target = el.querySelector<HTMLElement>(".focused");
    const keep = scrollingTo === props.page && !props.selected;
    scrollingTo = 0;
    if (keep) return;
    const anchor =
      target ??
      el.querySelector<HTMLElement>('[data-page="' + props.page + '"]');
    if (!anchor) return;
    const rect = anchor.getBoundingClientRect(),
      area = el.getBoundingClientRect();
    if (target && rect.top >= area.top && rect.bottom <= area.bottom) return;
    el.scrollTop += rect.top - area.top - 12;
  },
  { flush: "post" },
);
function locate(n: number, b: Block) {
  scrollingTo = 0;
  emit("select", { page: n, blockId: b.id });
}
</script>

<template>
  <div class="reader">
    <div class="read-bar">
      <b>MinerU</b>
      <div class="modes">
        <button :aria-pressed="!original" @click="original = false">
          修订稿
        </button>
        <button :aria-pressed="original" @click="original = true">
          原解析
        </button>
      </div>
      <label><input v-model="margins" type="checkbox" />页眉页脚</label>
      <span>第 {{ page }} / {{ doc.pages }} 页</span>
    </div>
    <div v-if="error" role="alert">
      {{ error }} <button @click="reload++">重试预览</button>
    </div>
    <div v-else-if="!data" role="status">正在排版解析结果…</div>
    <div v-else ref="pane" class="paper" @scroll="syncPage">
      <section v-for="p in pages" :key="p.n" :data-page="p.n">
        <div class="folio">
          <button @click="emit('select', { page: p.n, blockId: null })">
            第 {{ p.n }} 页
          </button>
          <small v-if="p.excluded"
            >已剔除 {{ p.excluded }} 块 · 原解析可查</small
          >
        </div>
        <p v-if="p.empty" class="empty">
          本页没有 MinerU 解析内容，可在解析块中核对 Docling。
        </p>
        <p v-else-if="!p.items.length" class="empty">本页没有可显示的正文</p>
        <div
          v-for="{ entry, b, index, badge, lines, margin } in p.items"
          :key="b.id"
          :data-block="b.id"
          :class="[
            'passage',
            { focused: b.id === selected, margin, changed: badge },
          ]"
          tabindex="0"
          title="定位到 PDF 原文"
          @click="locate(p.n, b)"
          @keydown.enter.prevent="locate(p.n, b)"
          @keydown.space.prevent="locate(p.n, b)"
        >
          <small v-if="badge" class="badge">{{ badge }}</small>
          <component
            v-if="b.type === 'doc_title' || b.type === 'paragraph_title'"
            :is="heading(b)"
            ><RichText :text="b.content"
          /></component>
          <figure v-else-if="['image', 'chart', 'table'].includes(b.type)">
            <figcaption v-if="b.type === 'table'">
              {{ entry.captions.join(" ") }}
            </figcaption>
            <TablePreview
              v-if="b.type === 'table' && b.content"
              :content="b.content"
            />
            <template v-else>
              <img
                v-if="entry.image && !missing.has(b.id)"
                loading="lazy"
                :alt="entry.captions.join(' ') || 'MinerU 解析插图'"
                :src="
                  root + '/' + doc.id + '/pages/' + p.n + '/images/' + index
                "
                @error="missing.add(b.id)"
              />
              <small v-else>未获取到解析图像</small>
              <RichText v-if="b.content" :text="b.content" />
              <figcaption v-if="b.type !== 'table'">
                {{ entry.captions.join(" ") }}
              </figcaption>
            </template>
            <small v-for="note in entry.footnotes" :key="note">{{
              note
            }}</small>
          </figure>
          <RichText
            v-else-if="b.type === 'equation'"
            :text="b.content"
            display
          />
          <ul v-else-if="lines">
            <li v-for="(line, i) in lines" :key="i">
              <RichText :text="line" />
            </li>
          </ul>
          <p
            v-else
            :class="{
              minor: ['page_footnote', 'ref_text', 'aside_text'].includes(
                b.type,
              ),
              numbered: /^\s*[（(]\s*\d+\s*[)）]/.test(b.content),
            }"
          >
            <RichText :text="b.content || '（无解析文本）'" />
          </p>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.reader {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  gap: 8px;
}
.read-bar,
.modes,
.folio {
  display: flex;
  align-items: center;
}
.read-bar {
  flex-wrap: wrap;
  gap: 10px;
  font-size: 12px;
  color: #516585;
}
.read-bar b {
  color: #20304b;
}
.read-bar span {
  margin-left: auto;
}
.read-bar input {
  vertical-align: middle;
}
.modes {
  background: #eef3fa;
  border-radius: 5px;
  padding: 2px;
}
button {
  cursor: pointer;
  font: inherit;
  border: none;
  background: none;
  color: inherit;
  padding: 4px 8px;
}
button[aria-pressed="true"] {
  background: white;
  color: #185be0;
  box-shadow: 0 1px 3px #1232;
  border-radius: 4px;
}
.paper {
  flex: 1;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
  color: #1e304b;
  font-size: 15px;
  line-height: 1.95;
  padding: 0 12px;
  overflow-wrap: anywhere;
}
.paper section {
  padding-bottom: 24px;
}
.folio {
  gap: 10px;
  color: #667a99;
  font-size: 12px;
  margin: 5px 0 12px;
}
.folio:after {
  content: "";
  height: 1px;
  background: #dbe5f3;
  flex: 1;
}
.folio button {
  padding: 2px 6px;
  background: #eff4fc;
  border-radius: 3px;
}
.passage {
  padding: 3px 7px;
  margin: 2px 0;
  cursor: pointer;
  border-radius: 3px;
  white-space: pre-line;
}
.passage:hover,
.passage:focus-visible {
  background: #f2f7ff;
}
.focused,
.focused:hover {
  background: #eaf2ff;
  box-shadow: inset 3px 0 #2864ff;
}
.changed {
  border-left: 2px solid #16836c;
}
.badge {
  float: right;
  font-size: 11px;
  color: #007658;
  padding: 0 5px;
  background: #e0f6ee;
  border-radius: 3px;
  margin-left: 5px;
}
p,
ul,
figure {
  margin: 0;
}
p {
  text-align: justify;
}
.numbered {
  padding-left: 1.8em;
  text-indent: -1.8em;
}
h1,
h2,
h3,
h4,
h5,
h6 {
  line-height: 1.5;
  margin: 10px 0 4px;
  color: #102342;
  font-weight: 650;
}
h1 {
  font-size: 22px;
  text-align: center;
  margin: 14px 0;
}
h2 {
  font-size: 18px;
}
h3,
h4,
h5,
h6 {
  font-size: 16px;
}
.minor,
.margin,
.empty,
figcaption,
figure small {
  font-size: 13px;
  color: #60718a;
}
figure {
  text-align: center;
  white-space: normal;
}
img {
  display: block;
  max-width: 100%;
  max-height: 480px;
  margin: 10px auto;
}
</style>
