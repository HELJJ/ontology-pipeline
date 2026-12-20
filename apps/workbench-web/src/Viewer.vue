<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import type { PDFPageProxy, RenderTask } from "pdfjs-dist";
import { root, type PanelProps, type ViewerEvents } from "./contract";
import { acquire } from "./viewer/document";
import { category, colors, intrinsicTurn, rectangle } from "./viewer/geometry";

const props = defineProps<PanelProps>();
const emit = defineEmits<ViewerEvents>();
const number = computed(() => props.page.physical_page);
const frame = ref<HTMLElement>();
const surface = ref<HTMLElement>();
const width = ref(0);
const pixelRatio = ref(1);
const failed = ref("");
const fallback = shallowRef<HTMLImageElement>();
const warning = ref("");
function detail(error: unknown) {
  return (
    error instanceof Error ? error.name + " · " + error.message : String(error)
  ).slice(0, 280);
}
async function limited<T>(work: Promise<T>): Promise<T> {
  let timer = 0;
  try {
    return await Promise.race([
      work,
      new Promise<never>((_, reject) => {
        timer = window.setTimeout(() => reject(Error("等待超过 20 秒")), 20000);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}
const retry = ref(0);
const ready = ref(false);
const session = shallowRef<ReturnType<typeof acquire>>();
const view = computed(() => session.value!.view);
const pdfPage = shallowRef<PDFPageProxy>();
const intrinsic = computed(() =>
  fallback.value
    ? 0
    : pdfPage.value
      ? intrinsicTurn(props.page, pdfPage.value)
      : null,
);

function measure() {
  width.value = frame.value?.clientWidth ?? 0;
  pixelRatio.value = window.devicePixelRatio;
}
const observer = new ResizeObserver(measure);
onMounted(() => {
  observer.observe(frame.value!);
  window.addEventListener("resize", measure);
  measure();
});
onUnmounted(() => {
  observer.disconnect();
  window.removeEventListener("resize", measure);
});

watch(
  [() => props.doc.id, retry],
  ([id], _, cleanup) => {
    const current = acquire(id, retry.value > 0);
    session.value = current;
    cleanup(current.release);
  },
  { immediate: true },
);

async function useRaster(stage: string, error: unknown, active: () => boolean) {
  warning.value = stage + "失败 · " + detail(error);
  console.error("[原文对照]", stage, error);
  try {
    const url =
      root + "/" + props.doc.id + "/pages/" + number.value + "/raster";
    const response = await limited(fetch(url));
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw Error(
        "HTTP " + response.status + " " + (body.detail || response.statusText),
      );
    }
    const image = new Image();
    const blobUrl = URL.createObjectURL(await limited(response.blob()));
    try {
      image.src = blobUrl;
      await limited(image.decode());
      if (active()) fallback.value = image;
    } finally {
      URL.revokeObjectURL(blobUrl);
    }
  } catch (cause) {
    if (active()) failed.value = "本机原页也未能载入 · " + detail(cause);
  }
}

watch(
  [session, number],
  async ([current, n], _, cleanup) => {
    let active = true;
    cleanup(() => {
      active = false;
    });
    pdfPage.value = undefined;
    fallback.value = undefined;
    ready.value = false;
    failed.value = warning.value = "";
    frame.value?.scrollTo(0, 0);
    let stage = "PDF.js 加载原件";
    try {
      const pdf = await limited(current!.pdf);
      if (!active) return;
      stage = "读取第 " + n + " 页";
      const p = await limited(pdf.getPage(n));
      if (active) pdfPage.value = p;
    } catch (error) {
      if (active) await useRaster(stage, error, () => active);
    }
  },
  { immediate: true },
);

watch(
  [
    pdfPage,
    fallback,
    width,
    pixelRatio,
    () => view.value.rotation,
    () => view.value.zoom,
  ],
  async ([page, image, w, dpr, turn, zoom], _, cleanup) => {
    ready.value = false;
    if ((!page && !image) || w <= 24) return;
    failed.value = "";
    let task: RenderTask | undefined;
    let active = true;
    cleanup(() => {
      active = false;
      task?.cancel();
    });
    try {
      const rotation = ((page?.rotate ?? 0) + turn) % 360;
      const base = image
        ? turn % 180
          ? { width: image.naturalHeight, height: image.naturalWidth }
          : { width: image.naturalWidth, height: image.naturalHeight }
        : page!.getViewport({ scale: 1, rotation });
      const cssWidth = ((w - 24) * zoom) / 100;
      const cssHeight = (cssWidth * base.height) / base.width;
      const ratio = Math.min(
        Math.max(1.5, dpr),
        Math.sqrt(16000000 / (cssWidth * cssHeight)),
        8192 / Math.max(cssWidth, cssHeight),
      );
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(cssWidth * ratio);
      canvas.height = Math.ceil(cssHeight * ratio);
      canvas.style.height = cssHeight + "px";
      canvas.style.width = "100%";
      canvas.style.display = "block";
      if (image) {
        const ctx = canvas.getContext("2d");
        if (!ctx) throw Error("浏览器无法创建画布");
        ctx.translate(canvas.width / 2, canvas.height / 2);
        ctx.rotate((turn * Math.PI) / 180);
        const [x, y] =
          turn % 180
            ? [canvas.height, canvas.width]
            : [canvas.width, canvas.height];
        ctx.drawImage(image, -x / 2, -y / 2, x, y);
      } else {
        const viewport = page!.getViewport({
          scale: (cssWidth * ratio) / base.width,
          rotation,
        });
        task = page!.render({ canvas, viewport });
        await limited(task.promise);
      }
      if (!active) return;
      surface.value!.style.width = cssWidth + "px";
      surface.value!.replaceChildren(canvas);
      ready.value = true;
    } catch (error) {
      if (!active) return;
      if (image) failed.value = "本机原页绘制失败 · " + detail(error);
      else
        await useRaster("绘制第 " + number.value + " 页", error, () => active);
    }
  },
);

const selectedBlock = computed(() =>
  props.page.blocks.find((b) => b.id === props.selected),
);
const regions = computed(() =>
  props.page.blocks.map((block) => {
    const selected = selectedBlock.value;
    const chosen = block.id === props.selected;
    const related =
      block.source === "docling" &&
      selected?.source === "docling" &&
      block.path === selected.path;
    const kind = category(block.type);
    const rect = rectangle(
      block.bbox,
      (intrinsic.value ?? 0) + view.value.rotation,
    );
    return { block, chosen, related, kind, rect };
  }),
);
const visible = computed(() =>
  regions.value.filter(
    (r) =>
      r.rect &&
      (r.chosen ||
        r.related ||
        (view.value.boxes && r.block.source === view.value.source)),
  ),
);
const legend = computed(() => new Set(visible.value.map((r) => r.kind)));
const notice = computed(() => {
  if (intrinsic.value === null) return "解析页尺寸与原件不符，已隐藏定位框";
  if (props.selected !== null && !selectedBlock.value)
    return "本页未找到所选块";
  if (selectedBlock.value && !rectangle(selectedBlock.value.bbox, 0))
    return "所选块无有效坐标";
  const layer = regions.value.filter(
    (r) => r.block.source === view.value.source,
  );
  if (!layer.length) return "本页无该来源的解析块";
  const missing = layer.filter((r) => !r.rect).length;
  return missing ? missing + " 块无有效坐标" : "";
});

watch(
  [ready, () => props.selected, intrinsic],
  () => {
    if (!ready.value) return;
    const el = frame.value!;
    const target = el.querySelector(".chosen") ?? el.querySelector(".related");
    if (!target) return;
    const box = target.getBoundingClientRect(),
      bounds = el.getBoundingClientRect();
    el.scrollBy(
      box.left - bounds.left - Math.max(12, (el.clientWidth - box.width) / 2),
      box.top - bounds.top - Math.max(12, (el.clientHeight - box.height) / 2),
    );
  },
  { flush: "post" },
);

function select(page: number, blockId: string | null = null) {
  emit("select", { page, blockId });
}
</script>

<template>
  <section class="viewer">
    <div class="tools">
      <h3>PDF 原文 · 第 {{ number }} 页</h3>
      <button :disabled="number <= 1" @click="select(number - 1)">
        上一页
      </button>
      <button :disabled="number >= doc.pages" @click="select(number + 1)">
        下一页
      </button>
      <small>共 {{ doc.pages }} 页</small>
    </div>
    <div class="tools">
      <button
        aria-label="缩小"
        :disabled="view.zoom <= 50"
        @click="view.zoom -= 25"
      >
        −
      </button>
      <button title="恢复适宽" @click="view.zoom = 100">
        {{ view.zoom === 100 ? "适宽" : view.zoom + "%" }}
      </button>
      <button
        aria-label="放大"
        :disabled="view.zoom >= 300"
        @click="view.zoom += 25"
      >
        ＋
      </button>
      <button
        title="顺时针旋转 90°"
        @click="view.rotation = (view.rotation + 90) % 360"
      >
        旋转 {{ view.rotation }}°
      </button>
      <select v-model="view.source" aria-label="定位来源">
        <option value="mineru">MinerU</option>
        <option value="docling">Docling</option>
      </select>
      <label><input type="checkbox" v-model="view.boxes" />显示框</label>
    </div>
    <div class="legend" v-if="ready" aria-live="polite">
      <template v-if="intrinsic !== null">
        <span
          v-for="kind in legend"
          :key="kind"
          :style="{ '--ink': colors[kind] }"
          >{{ kind }}</span
        >
        <span v-if="selectedBlock" class="active"
          >{{
            selectedBlock.source === "mineru" ? "MinerU" : "Docling"
          }}
          选中</span
        >
      </template>
      <em v-if="notice">{{ notice }}</em>
    </div>
    <div v-if="warning || failed" class="pdf-error" role="alert">
      {{ warning }} ·
      {{ failed || (fallback ? "已启用本机原页" : "正在加载本机原页…") }}
      <button @click="retry++">重试</button>
    </div>
    <div ref="frame" class="frame" :aria-busy="!ready && !failed">
      <div v-if="!ready && !failed" role="status">正在绘制原件…</div>
      <div class="sheet" v-show="ready" @click.self="select(number)">
        <div ref="surface" @click="select(number)"></div>
        <template v-if="ready && intrinsic !== null">
          <button
            v-for="r in visible"
            :key="r.block.id"
            :aria-label="r.block.id"
            :aria-pressed="r.chosen"
            :title="
              r.block.source +
              ' · ' +
              r.block.type +
              ' ' +
              r.block.content.slice(0, 80)
            "
            :class="{
              chosen: r.chosen,
              related: r.related,
              excluded: r.block.excluded,
              reference: view.boxes && r.block.source !== view.source,
            }"
            :style="{ ...r.rect, '--ink': colors[r.kind] }"
            @click="select(number, r.block.id)"
          />
        </template>
      </div>
    </div>
  </section>
</template>

<style scoped>
.viewer {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-height: 320px;
}
.tools,
.legend {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
}
.tools h3 {
  margin: 0 auto 0 0;
  font-size: 16px;
  border-left: 4px solid #2864ff;
  padding-left: 10px;
}
.tools button,
.tools select,
.frame [role] button {
  font: inherit;
  color: #314663;
  background: white;
  border: 1px solid #d5deec;
  border-radius: 4px;
  padding: 4px 8px;
  cursor: pointer;
}
.tools button:hover:enabled {
  color: #1657db;
  border-color: #2864ff;
}
.tools button:disabled {
  opacity: 0.45;
  cursor: default;
}
.tools label {
  display: flex;
  align-items: center;
  cursor: pointer;
}
.legend {
  gap: 10px;
  color: #51607b;
}
.legend span::before {
  content: "";
  display: inline-block;
  width: 9px;
  height: 9px;
  border: 2px solid var(--ink);
  margin-right: 4px;
  border-radius: 2px;
}
.active {
  --ink: #df243f;
}
.legend em {
  color: #945400;
  font-style: normal;
}
.pdf-error {
  font-size: 12px;
  color: #945400;
  overflow-wrap: anywhere;
}
.pdf-error button {
  cursor: pointer;
}
.frame {
  flex: 1;
  overflow: auto;
  scrollbar-gutter: stable;
  background: #edf1f7;
  padding: 12px;
  overflow-anchor: none;
}
.sheet {
  position: relative;
  width: max-content;
  margin: auto;
  box-shadow: 0 1px 6px #20304b33;
}
.sheet button {
  position: absolute;
  padding: 0;
  cursor: pointer;
  background: transparent;
  border: 1px solid var(--ink);
  border-radius: 1px;
}
.sheet button.reference {
  pointer-events: none;
}
.sheet button.excluded {
  border-style: dashed;
}
.sheet button.related,
.sheet button.chosen {
  border-color: #df243f;
  outline: 1px solid #df243f;
  background: #ff365421;
  z-index: 1;
}
.sheet button.chosen {
  outline: 2px solid #df243f;
  z-index: 2;
}
.sheet button:hover,
.sheet button:focus-visible {
  outline: 2px solid var(--ink);
  background: #2864ff20;
  z-index: 3;
}
</style>
