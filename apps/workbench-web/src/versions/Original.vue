<script setup lang="ts">
import { onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import type { PDFDocumentLoadingTask, PDFDocumentProxy } from "pdfjs-dist";
import worker from "pdfjs-dist/legacy/build/pdf.worker.min.mjs?url";
import { rectangle } from "../viewer/geometry";
import type { API } from "../contract";

const props = defineProps<{
  url: string;
  page: number;
  blocks: API["ReadingBlock"][];
  selected: number | null;
}>();
defineEmits<{ select: [index: number] }>();
const frame = ref<HTMLElement>();
const canvas = ref<HTMLCanvasElement>();
const pdf = shallowRef<PDFDocumentProxy>();
const width = ref(0);
const zoom = ref(100);
const ready = ref(false);
const error = ref("");
let task: PDFDocumentLoadingTask | undefined;
let closed = false;
const observer = new ResizeObserver(
  ([entry]) => (width.value = entry.contentRect.width),
);
onMounted(async () => {
  observer.observe(frame.value!);
  try {
    const { getDocument, GlobalWorkerOptions } =
      await import("pdfjs-dist/legacy/build/pdf.mjs");
    if (closed) return;
    GlobalWorkerOptions.workerSrc = worker;
    const base = new URL(import.meta.env.BASE_URL, location.href);
    task = getDocument({
      url: props.url,
      cMapUrl: new URL("cmaps/", base).href,
      cMapPacked: true,
      standardFontDataUrl: new URL("standard_fonts/", base).href,
      wasmUrl: new URL("wasm/", base).href,
      iccUrl: new URL("iccs/", base).href,
    });
    pdf.value = await task.promise;
  } catch {
    error.value = "原件加载失败，请检查原件接口或打开 PDF。";
  }
});
onUnmounted(() => {
  closed = true;
  observer.disconnect();
  void task?.destroy().catch(() => {});
});

function locate() {
  const box = frame.value?.querySelector(".selected");
  box?.scrollIntoView({ block: "nearest", inline: "nearest" });
}
watch(() => props.selected, locate, { flush: "post" });
watch(
  [pdf, width, zoom, () => props.page],
  async ([doc, w, z, n], _, cleanup) => {
    ready.value = false;
    if (!doc || !w) return;
    error.value = "";
    let live = true;
    cleanup(() => {
      live = false;
    });
    try {
      const page = await doc.getPage(n);
      if (!live) return;
      const scale = (w * z) / 100 / page.getViewport({ scale: 1 }).width;
      const viewport = page.getViewport({ scale });
      const ratio = Math.min(
        window.devicePixelRatio,
        4096 / Math.max(viewport.width, viewport.height),
      );
      const surface = canvas.value!;
      surface.width = Math.ceil(viewport.width * ratio);
      surface.height = Math.ceil(viewport.height * ratio);
      const render = page.render({
        canvas: surface,
        viewport,
        transform: [ratio, 0, 0, ratio, 0, 0],
      });
      cleanup(() => render.cancel());
      await render.promise;
      if (live) {
        ready.value = true;
        frame.value?.scrollTo(0, 0);
        requestAnimationFrame(locate);
      }
    } catch {
      if (live) error.value = "原页绘制失败，请打开 PDF 核对。";
    }
  },
);
</script>
<template>
  <section>
    <div class="bar">
      <b>PDF 原件</b>
      <el-button size="small" :disabled="zoom <= 75" @click="zoom -= 25"
        >缩小</el-button
      >
      {{ zoom }}%
      <el-button size="small" :disabled="zoom >= 250" @click="zoom += 25"
        >放大</el-button
      >
      <a :href="url + '#page=' + page" target="_blank" rel="noopener"
        >打开第 {{ page }} 页 ↗</a
      >
    </div>
    <div ref="frame" class="paper">
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="!ready">正在绘制原页…</p>
      <div
        :style="{ width: zoom + '%', visibility: ready ? 'visible' : 'hidden' }"
      >
        <canvas ref="canvas" />
        <template v-for="({ original }, index) in blocks" :key="original.id">
          <button
            v-if="ready && original.bbox"
            :style="rectangle(original.bbox, 0) ?? {}"
            :title="original.path"
            :aria-label="'定位解析块 ' + (index + 1)"
            :class="{ selected: selected === index }"
            @click="$emit('select', index)"
          />
        </template>
      </div>
    </div>
  </section>
</template>
<style scoped>
.paper {
  overflow: auto;
  background: #eef2f7;
  flex: 1;
  scrollbar-gutter: stable;
}
.paper div {
  position: relative;
}
canvas {
  width: 100%;
  display: block;
}
button[title] {
  position: absolute;
  cursor: pointer;
  padding: 0;
  background: transparent;
  border: 1px solid #2864ff38;
}
button[title]:hover,
button.selected {
  background: #2864ff20;
  outline: 2px solid #2864ff;
  z-index: 1;
}
</style>
