<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
import { getDocument, GlobalWorkerOptions } from "pdfjs-dist";
import worker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { root, type PanelProps, type ViewerEvents } from "./contract";
GlobalWorkerOptions.workerSrc = worker;
const props = defineProps<PanelProps>();
const emit = defineEmits<ViewerEvents>();
const canvas = ref<HTMLCanvasElement>();
const task = getDocument(root + "/" + props.doc.id + "/pdf");
const failed = ref(false);
onUnmounted(() => void task.destroy());
onMounted(async () => {
  try {
    const pdf = await task.promise;
    const p = await pdf.getPage(props.page.physical_page);
    const viewport = p.getViewport({ scale: 1.7 });
    const el = canvas.value!;
    el.width = viewport.width;
    el.height = viewport.height;
    await p.render({ canvas: el, viewport }).promise;
  } catch {
    failed.value = true;
  }
});
</script>
<template>
  <section>
    <h3>PDF 原文 · 第 {{ page.physical_page }} 页</h3>
    <el-alert v-if="failed" type="error" title="PDF 加载失败" />
    <div class="sheet">
      <canvas ref="canvas" />
      <template v-for="b in page.blocks" :key="b.id">
        <button
          v-if="b.bbox && (b.source === 'mineru' || b.id === selected)"
          :aria-label="b.id"
          :class="{ chosen: selected === b.id }"
          :style="{
            left: b.bbox[0] * 100 + '%',
            top: b.bbox[1] * 100 + '%',
            width: (b.bbox[2] - b.bbox[0]) * 100 + '%',
            height: (b.bbox[3] - b.bbox[1]) * 100 + '%',
          }"
          @click="emit('select', { page: page.physical_page, blockId: b.id })"
        />
      </template>
    </div>
  </section>
</template>
