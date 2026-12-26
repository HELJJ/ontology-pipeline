<script setup lang="ts">
import { computed, ref, onBeforeUnmount } from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { UploadFilled } from "@element-plus/icons-vue";
import type { API } from "../contract";
import { writable } from "../workbench";
import {
  fingerprint,
  requests,
  sizeLabel,
  type Engine,
  type TaskResults,
} from "./batch";
import { createTask, message, upload } from "./client";

const open = defineModel<boolean>({ required: true });
const emit = defineEmits<{
  complete: [batch: API["Batch"], results: TaskResults];
}>();
type Entry = { file: File; id?: string; error?: string; parse: boolean };
const entries = ref<Entry[]>([]);
const ready = computed(() => entries.value.filter((e) => e.id));
const input = ref<HTMLInputElement>();
const engine = ref<Engine>("auto");
const rerun = ref(false);
const busy = ref(false);
const error = ref("");
const progress = ref(0);
const phase = ref("");
const drag = ref(false);
const count = computed(() => ready.value.filter((e) => e.parse).length);

async function add(files: FileList | null) {
  drag.value = false;
  if (!writable || busy.value || !files?.length) return;
  const incoming = Array.from(files);
  if (input.value) input.value.value = "";
  error.value = "";
  busy.value = true;
  phase.value = "校验文件";
  const seen = new Set(ready.value.map((e) => e.id));
  try {
    for (const file of incoming) {
      try {
        if (file.size > 200 * 1024 ** 2) throw Error("单份超过 200 MiB");
        if (
          ready.value.length >= 50 ||
          ready.value.reduce((n, e) => n + e.file.size, file.size) >
            512 * 1024 ** 2
        )
          throw Error("每批限 50 份、512 MiB");
        const id = await fingerprint(file, seen);
        seen.add(id);
        entries.value.push({ file, id, parse: true });
      } catch (e) {
        entries.value.push({
          file,
          parse: false,
          error:
            e instanceof Error && e.constructor === Error
              ? e.message
              : "文件读取失败",
        });
      }
    }
  } finally {
    busy.value = false;
    phase.value = "";
  }
}
function guard(e: BeforeUnloadEvent) {
  if (busy.value) e.preventDefault();
}
window.addEventListener("beforeunload", guard);
onBeforeUnmount(() => window.removeEventListener("beforeunload", guard));
onBeforeRouteLeave(() => !busy.value);

async function submit() {
  if (!writable || busy.value || !ready.value.length) return;
  busy.value = true;
  error.value = "";
  progress.value = 0;
  phase.value = "上传中";
  try {
    const batch = await upload(
      ready.value.map((e) => e.file),
      (p) => {
        progress.value = p;
        if (p === 100) phase.value = "正在核验入库";
      },
    );
    progress.value = 100;
    const selected = new Set(
      ready.value.flatMap((e) => (e.parse && e.id ? [e.id] : [])),
    );
    const tasks = requests(batch, selected, engine.value, rerun.value);
    const results: TaskResults = {};
    for (const [index, body] of tasks.entries()) {
      phase.value = "创建解析任务 " + (index + 1) + " / " + tasks.length;
      try {
        await createTask(body);
        results[body.document_id] = {};
      } catch (e) {
        results[body.document_id] = { error: message(e) };
      }
    }
    entries.value = [];
    engine.value = "auto";
    rerun.value = false;
    busy.value = false;
    open.value = false;
    emit("complete", batch, results);
  } catch (e) {
    error.value = message(e);
  } finally {
    busy.value = false;
    phase.value = "";
  }
}
function reset() {
  entries.value = [];
  error.value = "";
  engine.value = "auto";
  rerun.value = false;
  drag.value = false;
}
</script>
<template>
  <el-drawer
    v-model="open"
    title="批量上传 PDF"
    size="min(560px, 100vw)"
    :show-close="!busy"
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    @closed="reset"
  >
    <input
      hidden
      type="file"
      ref="input"
      multiple
      accept=".pdf,application/pdf"
      @change="add(input?.files ?? null)"
    />
    <button
      type="button"
      class="drop"
      :class="{ drag }"
      :disabled="busy"
      @click="input?.click()"
      @dragover.prevent="drag = true"
      @dragleave="drag = false"
      @drop.prevent="add($event.dataTransfer?.files ?? null)"
    >
      <el-icon :size="32"><UploadFilled /></el-icon>
      <strong>拖入 PDF 或点击选择文件</strong>
      <span class="hint"
        >每批最多 50 份、512 MiB，单份最多 200 MiB、1000 页。按内容去重。</span
      >
    </button>
    <div class="line">
      <strong
        >待上传 {{ ready.length }} 份 ·
        {{ sizeLabel(ready.reduce((n, e) => n + e.file.size, 0)) }}</strong
      >
      <el-button
        text
        :disabled="busy || !entries.length"
        @click="
          entries = [];
          rerun = false;
          error = '';
        "
        >清空</el-button
      >
    </div>
    <div v-for="(entry, i) in entries" :key="i" class="line">
      <div class="file">
        {{ entry.file.name }}<br /><small
          :class="entry.error ? 'block' : 'hint'"
          >{{ entry.error || sizeLabel(entry.file.size) }}</small
        >
      </div>
      <el-checkbox v-if="entry.id" v-model="entry.parse" :disabled="busy"
        >解析</el-checkbox
      >
      <el-button link :disabled="busy" @click="entries.splice(i, 1)"
        >移除</el-button
      >
    </div>
    <h4>解析策略</h4>
    <el-radio-group v-model="engine" :disabled="busy || !count">
      <el-radio-button value="auto">自动选择</el-radio-button>
      <el-radio-button value="mineru">MinerU</el-radio-button>
    </el-radio-group>
    <p class="hint">
      自动策略当前使用 MinerU 整份解析。取消勾选“解析”可仅入库。
    </p>
    <el-checkbox v-model="rerun" :disabled="busy || !count"
      >对勾选的库内重复文档也重新解析</el-checkbox
    >
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <template #footer>
      <div v-if="busy" role="status">
        {{ phase
        }}<el-progress v-if="phase !== '校验文件'" :percentage="progress" />
      </div>
      <div v-else class="line">
        <span class="hint">已选解析 {{ count }} 份</span>
        <el-button @click="open = false">取消</el-button>
        <el-button
          type="primary"
          :disabled="!ready.length || !writable"
          @click="submit"
          >{{ count ? "上传并创建任务" : "仅上传" }}</el-button
        >
      </div>
    </template>
  </el-drawer>
</template>
<style scoped>
.drop {
  display: grid;
  justify-items: center;
  gap: 9px;
  background: #f6f9ff;
  color: #2864ff;
  border: 1px dashed #91b3ff;
  border-radius: 8px;
  width: 100%;
  padding: 26px 8px;
  cursor: pointer;
}
.drop:hover,
.drag {
  background: #eaf1ff;
  border-color: #2864ff;
}
.drop > * {
  pointer-events: none;
}
.line {
  display: flex;
  gap: 12px;
  align-items: center;
  padding: 10px 0;
  border-bottom: 1px solid #edf0f7;
}
.line > :first-child {
  flex: 1;
  text-align: left;
  overflow-wrap: anywhere;
}
.file {
  line-height: 1.7;
}
</style>
