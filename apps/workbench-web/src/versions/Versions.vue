<script setup lang="ts">
import { computed, onUnmounted, ref, shallowRef, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { apiRoot, gates, reviews, type API } from "../contract";
import { purposes, quality, writable } from "../workbench";
import { neighbours, request, RequestError } from "./versions";
import Original from "./Original.vue";
import Parsed from "./Parsed.vue";

const route = useRoute(),
  router = useRouter();
const id = String(route.params.documentId);
const digest = String(route.params.digest || "");
const path = "/assets/" + encodeURIComponent(id);
const asset = shallowRef<API["Asset"]>();
const list = shallowRef<API["Candidate"][]>([]);
const active = computed(() => list.value.find((item) => item.active));
const selected = computed(() =>
  digest
    ? list.value.find((item) => item.result.result_sha256 === digest)
    : (active.value ?? list.value[0]),
);
const target = computed(() => selected.value?.result.result_sha256);
const versionPath = computed(() => path + "/versions/" + target.value);
const reading = shallowRef<API["Reading"]>();
const page = ref(1),
  block = ref<number | null>(null);
const blocks = computed(() => reading.value?.pages[page.value - 1] ?? []);
const links = ref<{ prev?: string; next?: string }>({});
const navError = ref(""),
  error = ref(""),
  message = ref("");
const busy = ref(false),
  loading = ref(false);
const action = ref<"parse" | "activate" | null>(null);
const actor = ref(""),
  reason = ref(""),
  failure = ref("");
const engine = ref<API["ParseRequest"]["engine"]>("auto");
const stale = ref(false);
const showDialog = computed({
  get: () => action.value !== null,
  set: (value) => {
    if (!value) action.value = null;
  },
});
const controller = new AbortController();
const { signal } = controller;
let timer: ReturnType<typeof setTimeout> | undefined;
onUnmounted(() => {
  clearTimeout(timer);
  controller.abort();
});

const prep = computed(() => selected.value?.preparation);
const preparing = computed(
  () => prep.value?.status === "queued" || prep.value?.status === "running",
);

// Refresh metadata only. Keep the reader, current page and selected block mounted.
function followPreparation() {
  clearTimeout(timer);
  if (!preparing.value || signal.aborted) return;
  const current = target.value;
  timer = setTimeout(async () => {
    try {
      const rows = await request<API["Candidate"][]>(
        path + "/versions",
        undefined,
        signal,
      );
      if (signal.aborted || loading.value || current !== target.value) return;
      const next = rows.find((row) => row.result.result_sha256 === current);
      if (
        !next ||
        (!digest && rows.some((row) => row.active && row !== next)) ||
        (reading.value && next.version !== reading.value.version)
      ) {
        message.value = "版本已变化，请刷新核对";
        stale.value = true;
        return;
      }
      list.value = rows;
      followPreparation();
    } catch {
      if (!signal.aborted) message.value = "质检进度暂不可用，请刷新";
    }
  }, 1500);
}

async function retryPreparation() {
  if (!writable || busy.value || prep.value?.status !== "failed") return;
  busy.value = true;
  try {
    const state = await request<API["Preparation"]>(
      versionPath.value + "/prepare",
      {},
      signal,
    );
    list.value = list.value.map((row) =>
      row === selected.value ? { ...row, preparation: state } : row,
    );
    message.value = "已重新排队，仅在本机处理";
    followPreparation();
  } catch (e) {
    message.value = String(e);
  } finally {
    busy.value = false;
  }
}

function go(documentId?: string, result?: string) {
  if (documentId)
    void router.push({
      name: "versions",
      params: { documentId, digest: result ?? "" },
      query: route.query,
    });
}
watch(
  () => route.query,
  async (query, _, cleanup) => {
    const nav = new AbortController();
    cleanup(() => nav.abort());
    links.value = {};
    navError.value = "";
    try {
      const data = await neighbours(
        id,
        String(query.batch_id || ""),
        String(query.q || ""),
        nav.signal,
      );
      if (!nav.signal.aborted) links.value = data;
    } catch (e) {
      if (!nav.signal.aborted) navError.value = "文档导航不可用 · " + String(e);
    }
  },
  { immediate: true },
);
watch(page, () => (block.value = null));

async function load() {
  if (loading.value) return;
  error.value = "";
  clearTimeout(timer);
  loading.value = true;
  reading.value = undefined;
  block.value = null;
  list.value = [];
  try {
    asset.value = await request<API["Asset"]>(path, undefined, signal);
    list.value = await request<API["Candidate"][]>(
      path + "/versions",
      undefined,
      signal,
    );
    if (!selected.value) {
      if (digest) error.value = "此文档没有指定的解析结果";
      return;
    }
    if (!selected.value.result.readable)
      throw Error(selected.value.result.error || "归档不可读");
    const preview = await request<API["Reading"]>(
      versionPath.value + "/preview",
      undefined,
      signal,
    );
    if (preview.version !== selected.value.version)
      throw Error("审核修订已变化，请刷新");
    reading.value = preview;
    stale.value = false;
  } catch (e) {
    error.value = String(e);
  } finally {
    loading.value = false;
    followPreparation();
  }
}
void load();

function open(kind: "parse" | "activate") {
  failure.value = "";
  action.value = kind;
}
async function submit() {
  if (!writable || busy.value || !action.value) return;
  busy.value = true;
  failure.value = "";
  message.value = "";
  try {
    if (action.value === "parse") {
      const task = await request<API["ParseTask"]>(
        "/tasks",
        { document_id: id, engine: engine.value },
        signal,
      );
      message.value = "已创建解析任务 " + task.id + "，完成后请刷新版本。";
    } else {
      if (!target.value || stale.value || !reading.value) return;
      await request<API["Candidate"]>(
        path + "/active",
        {
          result_sha256: target.value,
          base_result_sha256: active.value?.result.result_sha256 ?? null,
          base_version: active.value?.version ?? 0,
          actor: actor.value.trim(),
          reason: reason.value.trim(),
        },
        signal,
      );
      message.value = "已切换当前版本，历史修订与审核记录已保留。";
      reason.value = "";
      await load();
    }
    action.value = null;
  } catch (e) {
    failure.value = String(e);
    if (
      action.value === "activate" &&
      e instanceof RequestError &&
      e.status === 409
    ) {
      stale.value = true;
      failure.value += "。已保留填写内容，请刷新核对后重新确认。";
    }
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="versions">
    <section class="panel">
      <div class="bar">
        <router-link to="/library">‹ 文档库</router-link>
        <strong :title="asset?.name">{{ asset?.name || "结果版本" }}</strong>
        <el-button :disabled="!links.prev" @click="go(links.prev)"
          >上一份</el-button
        >
        <el-button :disabled="!links.next" @click="go(links.next)"
          >下一份</el-button
        >
        <el-button :disabled="loading || busy" @click="load">刷新</el-button>
        <el-button
          v-if="writable"
          :disabled="!asset || busy"
          @click="open('parse')"
          >{{ list.length ? "重新解析" : "发起解析" }}</el-button
        >
        <router-link :to="{ name: 'tasks', query: { document_id: id } }"
          >解析任务</router-link
        >
      </div>
      <div class="bar" v-if="list.length">
        <label
          >解析结果
          <select
            :value="target ?? ''"
            @change="go(id, ($event.target as HTMLSelectElement).value)"
          >
            <option v-if="!target" value="" disabled>选择版本</option>
            <option
              v-for="v in list"
              :key="v.result.result_sha256"
              :value="v.result.result_sha256"
              :title="v.result.result_sha256"
            >
              {{ v.active ? "当前" : "候选" }} ·
              {{ v.result.result_sha256.slice(0, 12) }} ·
              {{ new Date(v.created_at).toLocaleString() }} · 修订 {{ v.version
              }}{{ v.result.readable ? "" : " · 不可读" }}
            </option>
          </select>
        </label>
        <template v-if="selected">
          <span
            >质检
            {{ selected.quality ? quality[selected.quality] : "暂无" }}</span
          >
          <span
            >人工审核 ·
            {{ selected.review ? reviews[selected.review] : "暂无" }}</span
          >
          <router-link
            v-if="selected.active && selected.quality && reading"
            :to="'/review/' + id"
            >进入审核</router-link
          >
          <el-button
            v-if="writable && !selected.active"
            type="primary"
            :disabled="busy || !reading"
            @click="open('activate')"
            >设为当前版本</el-button
          >
        </template>
      </div>
      <div v-if="selected" class="bar hint">
        <span
          >{{ selected.result.pages }} 页 ·
          {{ selected.result.blocks }} 块</span
        >
        <span v-if="preparing" role="status" class="review">
          M5–M7 {{ prep?.status === "queued" ? "排队中" : "本地质检中" }} ·
          可先阅读
        </span>
        <template v-else-if="prep?.status === 'failed'">
          <span role="alert" class="block">{{ prep.error }}</span>
          <el-button
            v-if="writable"
            :disabled="busy"
            size="small"
            @click="retryPreparation"
            >重试本地质检</el-button
          >
        </template>
        <span v-else-if="prep?.status === 'ready'">M5–M7 已完成</span>
        <span v-if="!selected.active">仅预览 · 未启用</span>
        <span
          v-if="selected.quality === 'FAILED' && !selected.waiver"
          class="block"
          >质检失败，禁止发布</span
        >
        <el-tag
          v-if="selected.waiver"
          type="warning"
          size="small"
          :title="`${selected.waiver.actor}：${selected.waiver.reason}`"
          >人工豁免放行（{{ selected.waiver.reason }}）</el-tag
        >
        <span v-if="!selected.gate">暂无门禁，禁止发布</span>
        <template v-else>
          <span v-if="selected.gate_version !== selected.version" class="review"
            >门禁已过期</span
          >
          <span
            v-for="(label, key) in purposes"
            :key="key"
            :title="selected.gate[key].reasons.join(' · ')"
          >
            M7 {{ label }} · {{ gates[selected.gate[key].decision] }}
            {{ selected.gate[key].released.length }} 个单元
          </span>
          <span
            v-if="selected.active && selected.review !== 'approved'"
            class="review"
          >
            人工审核尚未通过，暂不能构建本体。请进入审核，打开“修订与审核”查看进度。
          </span>
        </template>
        <details>
          <summary>结果摘要与来源</summary>
          {{ target }} · {{ selected.task_id || "导入归档" }}
        </details>
      </div>
      <div class="bar" v-if="asset">
        <el-button size="small" :disabled="page <= 1" @click="page--"
          >上一页</el-button
        >
        <el-input-number
          aria-label="物理页"
          :model-value="page"
          :min="1"
          :max="asset.pages"
          :precision="0"
          size="small"
          @update:model-value="(n: number | undefined) => (page = n || 1)"
        />
        / {{ asset.pages }}
        <el-button size="small" :disabled="page >= asset.pages" @click="page++"
          >下一页</el-button
        >
        <span v-if="loading">读取中…</span>
        <span v-else-if="!list.length && !error"
          >还没有解析结果，可在解析任务中查看进度。</span
        >
      </div>
      <p v-if="message" role="status">{{ message }}</p>
      <p v-if="error || navError" class="block" role="alert">
        {{ error || navError }}
      </p>
    </section>
    <div class="split" v-if="asset">
      <Original
        :url="apiRoot + path + '/pdf'"
        :page="page"
        :blocks="blocks"
        :selected="block"
        @select="block = $event"
      />
      <Parsed
        v-if="reading"
        :key="page"
        :blocks="blocks"
        :base="apiRoot + versionPath + '/pages/' + page"
        :selected="block"
        @select="block = $event"
      />
      <section v-else class="hint">
        {{ loading ? "正在读取解析内容…" : error || "暂无预览" }}
      </section>
    </div>
    <el-dialog
      v-model="showDialog"
      :title="action === 'parse' ? '确认整份解析' : '确认切换当前结果'"
      width="min(520px,90vw)"
      :close-on-click-modal="false"
      :show-close="!busy"
      :close-on-press-escape="!busy"
    >
      <template v-if="action === 'parse'">
        <p>
          将提交整份
          PDF。新结果作为候选保存，相同摘要复用已有结果，当前审核不变。
        </p>
        <label
          >引擎
          <select v-model="engine">
            <option value="auto">自动选择</option>
            <option value="mineru">MinerU</option>
          </select></label
        >
      </template>
      <template v-else>
        <p>
          旧稿 · 修订 {{ active?.version ?? 0 }}<br />{{
            active?.result.result_sha256 ?? "尚未启用"
          }}
        </p>
        <p>目标 · 修订 {{ selected?.version }}<br />{{ target }}</p>
        <p>
          旧稿和审核记录将保留。请先保存其他窗口中的草稿。切换不会自动通过门禁。
        </p>
        <p v-if="!selected?.quality">
          目标缺少完整审核证据，切换后将暂时退出审核队列。
        </p>
        <el-input
          v-model="actor"
          maxlength="256"
          placeholder="操作人"
          aria-label="操作人"
        />
        <el-input
          v-model="reason"
          type="textarea"
          maxlength="256"
          placeholder="切换原因"
          aria-label="切换原因"
        />
      </template>
      <p v-if="failure" role="alert" class="block">{{ failure }}</p>
      <template #footer>
        <el-button :disabled="busy" @click="action = null">取消</el-button>
        <el-button
          v-if="stale && action === 'activate'"
          @click="
            action = null;
            load();
          "
          >刷新并核对</el-button
        >
        <el-button
          v-else
          type="primary"
          :loading="busy"
          :disabled="action === 'activate' && (!actor.trim() || !reason.trim())"
          @click="submit"
          >{{ action === "parse" ? "确认提交" : "确认切换" }}</el-button
        >
      </template>
    </el-dialog>
  </div>
</template>
<style scoped>
.panel {
  margin-bottom: 12px;
  padding-bottom: 4px;
}
strong {
  flex: 1;
  min-width: 140px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
select {
  max-width: 100%;
  border: 1px solid #d8deea;
  padding: 6px;
  border-radius: 4px;
  color: inherit;
}
label {
  min-width: 0;
}
details,
p {
  overflow-wrap: anywhere;
}
.split > section {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 324px);
}
.el-textarea {
  margin-top: 12px;
}
</style>
