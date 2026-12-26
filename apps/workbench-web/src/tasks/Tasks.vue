<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import {
  onBeforeRouteLeave,
  onBeforeRouteUpdate,
  useRoute,
  useRouter,
} from "vue-router";
import { apiRoot, type API } from "../contract";
import { writable } from "../workbench";
import {
  actions,
  elapsed,
  HttpError,
  request,
  singleScope,
  stages,
  taskQuery,
  terminal,
  type Action,
  type Task,
} from "./progress";
import TaskLog from "./TaskLog.vue";

const route = useRoute(),
  router = useRouter();
const filter = (v: unknown) => (typeof v === "string" ? v : "");
const batchId = computed(() => filter(route.query.batch_id));
const doc = computed(() => filter(route.query.document_id));
const page = ref(1),
  size = 20;
const tasks = ref<Task[]>([]),
  total = ref(0);
const batch = ref<API["Batch"]>();
const selected = ref("");
const current = computed(() =>
  tasks.value.find((t) => t.id === selected.value),
);
const visible = computed(() =>
  batchId.value
    ? tasks.value.slice((page.value - 1) * size, page.value * size)
    : tasks.value,
);
const counts = computed(() => [
  ["进行中", tasks.value.filter((t) => !terminal(t.status)).length],
  ["已完成", tasks.value.filter((t) => t.status === "succeeded").length],
  ["失败", tasks.value.filter((t) => t.status === "failed").length],
  ["已取消", tasks.value.filter((t) => t.status === "cancelled").length],
]);
const names = computed(
  () => new Map(batch.value?.items.map((i) => [i.document_id, i.name])),
);
const error = ref(""),
  notice = ref(""),
  busy = ref(false),
  loading = ref(false);
const auto = ref(false),
  now = ref(Date.now());
const observations = ref<{ at: number; status: Task["status"] }[]>([]);
const labels = { retry: "重新尝试", cancel: "取消任务", recover: "恢复原尝试" };
const version = (t: Task) => ({
  name: "versions",
  params: { documentId: t.document_id, digest: t.result_sha256 },
});
const taskUrl = (id: string) => apiRoot + "/tasks/" + encodeURIComponent(id);
const clock = window.setInterval(() => (now.value = Date.now()), 1000);
let controller: AbortController | undefined, timer: number | undefined;
function stop() {
  clearTimeout(timer);
  controller?.abort();
}
function stay() {
  auto.value = false;
}
function leave() {
  stay();
  stop();
}
onBeforeRouteLeave(leave);
onBeforeRouteUpdate(stay);
window.addEventListener("blur", stay);
document.addEventListener("visibilitychange", stay);
onUnmounted(() => {
  leave();
  clearInterval(clock);
  window.removeEventListener("blur", stay);
  document.removeEventListener("visibilitychange", stay);
});

function failure(e: unknown) {
  return e instanceof HttpError ? e.message : "连接中断或请求超时";
}

async function checkResult(t: Task, signal: AbortSignal) {
  if (!auto.value || t.status !== "succeeded" || !t.result_sha256) return;
  const versions = await request<API["Candidate"][]>(
    apiRoot + "/assets/" + t.document_id + "/versions",
    signal,
  );
  const result = versions.find(
    (c) =>
      c.result.document_id === t.document_id &&
      c.result.result_sha256 === t.result_sha256,
  )?.result;
  if (signal.aborted || !auto.value) return;
  if (!result?.readable) {
    notice.value = result?.error || "结果尚不可读，请在结果版本中查看。";
    stay();
    return;
  }
  stay();
  if (
    route.name === "tasks" &&
    document.visibilityState === "visible" &&
    document.hasFocus()
  )
    await router.replace(version(t));
}

async function refresh() {
  if (busy.value) return;
  stop();
  controller = new AbortController();
  const { signal } = controller;
  loading.value = true;
  let delay = 3000;
  try {
    const b = batchId.value,
      d = doc.value;
    const get = (offset: number) =>
      request<API["TaskList"]>(
        apiRoot + taskQuery(b, d, offset, b ? 100 : size),
        signal,
      );
    const list = await get(b ? 0 : (page.value - 1) * size);
    if (b && !batch.value) {
      const info = await request<API["Batch"]>(
        apiRoot + "/batches/" + encodeURIComponent(b),
        signal,
      );
      if (signal.aborted) return;
      batch.value = info;
    }
    // Batch counters include all pages. The unfiltered archive stays server-paged.
    while (b && list.items.length < list.total) {
      const more = await get(list.items.length);
      if (!more.items.length) break;
      list.items.push(...more.items);
    }
    if (signal.aborted) return;
    const index = list.items.findIndex((t) => t.id === selected.value);
    const pos = index >= 0 ? index : b ? (page.value - 1) * size : 0;
    const row = list.items[pos];
    if (row) {
      const detail = await request<Task>(taskUrl(row.id), signal);
      if (signal.aborted) return;
      list.items[pos] = detail;
      if (selected.value !== detail.id) observations.value = [];
      selected.value = detail.id;
      if (observations.value.at(-1)?.status !== detail.status)
        observations.value.push({ at: Date.now(), status: detail.status });
    }
    tasks.value = list.items;
    total.value = list.total;
    error.value = "";
    if (list.total && !singleScope(batch.value?.items.length, !!d, list.total))
      stay();
    if (
      current.value &&
      singleScope(batch.value?.items.length, !!d, list.total)
    )
      await checkResult(current.value, signal);
    if (signal.aborted) return;
    if (current.value && terminal(current.value.status)) stay();
    if (tasks.value.every((t) => terminal(t.status))) delay = 0;
  } catch (e) {
    if (signal.aborted) return;
    delay =
      e instanceof HttpError && (e.status < 500 || e.status === 501) ? 0 : 8000;
    error.value =
      failure(e) + (delay ? "，8 秒后自动重试。" : "，请手动刷新。");
  } finally {
    if (!signal.aborted) {
      loading.value = false;
      if (delay) timer = window.setTimeout(refresh, delay);
    }
  }
}

async function act(t: Task, action: Action) {
  if (!writable || busy.value || !actions(t.status, t).includes(action)) return;
  stay();
  if (
    action !== "recover" &&
    !window.confirm(
      action === "retry"
        ? "将发起新的解析尝试。提交状态不明时建议先恢复原尝试。继续吗？"
        : "确认申请取消此任务？",
    )
  )
    return;
  stop();
  busy.value = true;
  controller = new AbortController();
  const { signal } = controller;
  try {
    const updated = await request<Task>(taskUrl(t.id) + "/actions", signal, {
      action,
      revision: t.revision,
    });
    if (signal.aborted) return;
    tasks.value = tasks.value.map((row) => (row.id === t.id ? updated : row));
    notice.value = labels[action] + "请求已受理";
  } catch (e) {
    if (signal.aborted) return;
    notice.value =
      e instanceof HttpError && e.status === 409
        ? "任务已变化，请核对最新状态后再操作。"
        : failure(e) + "，请核对任务状态。";
  } finally {
    if (!signal.aborted) {
      busy.value = false;
      void refresh();
    }
  }
}

function select(id: string) {
  if (busy.value) return;
  stay();
  selected.value = id;
  observations.value = [];
  notice.value = "";
  void refresh();
}
function paginate(n: number) {
  page.value = n;
  select("");
}
watch(
  () => route.fullPath,
  (_, previous) => {
    if (route.name !== "tasks") return;
    stop();
    busy.value = false;
    page.value = 1;
    batch.value = undefined;
    selected.value = notice.value = error.value = "";
    observations.value = [];
    tasks.value = [];
    total.value = 0;
    auto.value =
      previous === undefined &&
      !!(batchId.value || doc.value) &&
      document.visibilityState === "visible" &&
      document.hasFocus();
    void refresh();
  },
  { immediate: true },
);
</script>
<template>
  <section class="panel center">
    <div class="line">
      <h2>{{ doc ? "文档进度" : batchId ? "批次进度" : "解析任务" }}</h2>
      <router-link v-if="batchId || doc" to="/tasks">全部任务</router-link>
      <router-link
        v-if="batchId && doc"
        :to="{ name: 'tasks', query: { batch_id: batchId } }"
        >查看批次</router-link
      >
      <el-button class="refresh" :disabled="busy || loading" @click="refresh"
        >刷新</el-button
      >
    </div>
    <p v-if="batchId">批次 {{ batchId }}</p>
    <p v-if="doc">文档 {{ doc }}</p>
    <details
      v-if="batch"
      @toggle="($event.target as HTMLDetailsElement).open && stay()"
    >
      <summary>上传明细 · {{ batch.items.length }} 份文件</summary>
      <p v-for="i in batch.items" :key="i.position">
        {{ i.name }} ·
        {{
          { created: "已入库", duplicate: "重复", rejected: "拒收" }[
            i.disposition
          ]
        }}
        {{ i.error }}
      </p>
    </details>
    <p role="alert" v-if="error" class="failed">{{ error }}</p>
    <p role="status" v-if="notice">{{ notice }}</p>
    <template v-if="tasks.length">
      <div class="line stats">
        <strong>共 {{ total }} 个任务</strong>
        <span v-if="!batchId && total > size">本页</span>
        <span v-for="[label, n] in counts" :key="label"
          >{{ label }} {{ n }}</span
        >
      </div>
      <div
        v-if="auto && current && singleScope(batch?.items.length, !!doc, total)"
        class="line"
      >
        结果可读后自动打开
        <el-button link type="primary" @click="stay">留在此页</el-button>
      </div>
      <div class="columns">
        <div>
          <div
            v-for="t in visible"
            :key="t.id"
            class="row"
            :class="{ chosen: selected === t.id }"
          >
            <button
              :disabled="busy"
              :aria-pressed="selected === t.id"
              @click="select(t.id)"
            >
              <strong :title="t.document_id">{{
                names.get(t.document_id) || t.document_id.slice(0, 16) + "…"
              }}</strong>
              <span :class="t.status"
                >{{ stages[t.status]
                }}<template
                  v-if="
                    t.status === 'running' &&
                    t.attempts.at(-1)?.progress != null
                  "
                >
                  · {{ t.attempts.at(-1)?.progress }}%</template
                ></span
              >
              <small
                >{{ new Date(t.created_at).toLocaleString() }} ·
                {{
                  elapsed(t.created_at, terminal(t.status) ? t.updated_at : now)
                }}</small
              >
            </button>
            <router-link v-if="t.result_sha256" :to="version(t)"
              >查看结果</router-link
            >
          </div>
          <el-pagination
            v-if="total > size"
            layout="prev, pager, next"
            :disabled="busy"
            :total="total"
            :page-size="size"
            :current-page="page"
            @current-change="paginate"
          />
        </div>
        <div v-if="current">
          <div class="line">
            <strong :class="current.status">{{
              stages[current.status]
            }}</strong>
            <template v-if="writable"
              ><el-button
                v-for="a in actions(current.status, current)"
                :key="a"
                :disabled="busy || !!error"
                @click="act(current, a)"
                >{{ labels[a] }}</el-button
              ></template
            >
            <span v-else>只读</span>
            <router-link
              v-if="current.batch_id && !batchId"
              :to="{ name: 'tasks', query: { batch_id: current.batch_id } }"
              >查看批次</router-link
            >
            <router-link
              v-if="!doc"
              :to="{
                name: 'tasks',
                query: { document_id: current.document_id },
              }"
              @click="stay"
              >文档任务</router-link
            >
          </div>
          <TaskLog :task="current" :now="now" :observations="observations" />
        </div>
      </div>
    </template>
    <p v-else-if="!error">
      {{ loading ? "正在查询任务…" : "暂无解析任务" }}
      <router-link to="/library">文档库</router-link>
    </p>
  </section>
</template>
<style scoped>
.center {
  overflow-wrap: anywhere;
  line-height: 1.6;
}
.line,
.row {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}
h2 {
  margin: 0;
  font-size: 18px;
}
.refresh {
  margin-left: auto;
}
.stats {
  background: #f4f7fc;
  padding: 12px;
  margin: 16px 0;
}
.columns {
  display: grid;
  grid-template-columns: minmax(290px, 2fr) minmax(0, 3fr);
  gap: 24px;
  margin-top: 14px;
}
.row {
  padding: 10px;
  border-bottom: 1px solid #e8edf6;
}
.chosen {
  background: #eef4ff;
  box-shadow: inset 3px 0 #2864ff;
}
.row button {
  background: none;
  border: none;
  text-align: left;
  display: grid;
  gap: 5px;
  color: inherit;
  font: inherit;
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
button,
summary {
  cursor: pointer;
}
small,
details {
  color: #586780;
}
.failed {
  color: #b42318;
}
.succeeded {
  color: #067753;
}
@media (max-width: 1050px) {
  .columns {
    grid-template-columns: 1fr;
  }
}
</style>
