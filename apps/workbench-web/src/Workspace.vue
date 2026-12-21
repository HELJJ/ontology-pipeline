<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from "vue";
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute } from "vue-router";
import { read, root, reviews, gates, type API, type Focus } from "./contract";
import { fresh, purposes, quality, writable } from "./workbench";
import { blocked, hasWaiver } from "./ontology/model";
import Viewer from "./Viewer.vue";
import Editor from "./Editor.vue";
const route = useRoute();
const path = "/" + route.params.id;
const evidence = route.query;

const doc = shallowRef<API["Summary"]>();
const page = shallowRef<API["Page"]>();
const issues = shallowRef<API["Issue"][]>([]);
const selected = ref<string | null>(null);
const busy = ref(false),
  dirty = ref(false),
  locked = ref(!writable);
const message = ref(""),
  error = ref(""),
  needsReload = ref(false);
const job = ref<API["Job"]>();
let stopped = false;
function canLeave() {
  return (
    !busy.value &&
    (!dirty.value || window.confirm("有未保存的修订，确定放弃草稿并离开？"))
  );
}
onBeforeRouteLeave(canLeave);
onBeforeRouteUpdate((to, from) => to.path === from.path || canLeave());
function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value || busy.value) {
    event.preventDefault();
    event.returnValue = true;
  }
}
window.addEventListener("beforeunload", beforeUnload);
onBeforeUnmount(() => {
  stopped = true;
  window.removeEventListener("beforeunload", beforeUnload);
});

async function load(target: Focus) {
  const [summary, p, all] = await Promise.all([
    read<API["Summary"]>(path),
    read<API["Page"]>(path + "/pages/" + target.page),
    read<API["Issue"][]>(path + "/issues"),
  ]);
  const latest = await read<API["Summary"]>(path);
  if (
    (evidence.result &&
      (evidence.result !== summary.result_sha256 ||
        evidence.version !== String(summary.version))) ||
    p.version !== summary.version ||
    latest.version !== summary.version ||
    latest.gate_version !== summary.gate_version ||
    latest.result_sha256 !== summary.result_sha256
  )
    throw Error();
  // Same-page refresh must preserve local drafts, including on a 409.
  // Editor reconciles saved fields and emits dirty when they match.
  if (page.value?.physical_page !== p.physical_page) dirty.value = false;
  doc.value = summary;
  page.value = p;
  selected.value = p.blocks.some((b) => b.id === target.blockId)
    ? target.blockId
    : null;
  issues.value = all;
  needsReload.value = false;
}
async function reload(
  target: Focus = {
    page: page.value?.physical_page ?? 1,
    blockId: selected.value,
  },
) {
  if (job.value || busy.value) return;
  if (target.page !== page.value?.physical_page && !canLeave()) return;
  busy.value = true;
  message.value = error.value = "";
  try {
    await load(target);
  } catch {
    error.value = "文档读取失败或版本发生变化，请重试。";
  } finally {
    busy.value = false;
  }
}
function select(f: Focus) {
  if (busy.value || job.value) return;
  if (page.value?.physical_page === f.page) selected.value = f.blockId;
  else void reload(f);
}
void reload({
  page: Number(evidence.page) || 1,
  blockId: typeof evidence.block === "string" ? evidence.block : null,
});

async function track(initial: API["Job"]) {
  job.value = initial;
  const deadline = Date.now() + 120000;
  while (job.value.status === "queued" || job.value.status === "running") {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    if (stopped) return;
    if (Date.now() > deadline) throw Error("poll timeout");
    job.value = await read<API["Job"]>(
      path + "/jobs/" + encodeURIComponent(initial.id),
    );
  }
  const status = job.value.status;
  job.value = undefined;
  await load({ page: page.value!.physical_page, blockId: selected.value });
  if (
    status === "succeeded" &&
    doc.value?.version === initial.version &&
    fresh(doc.value)
  )
    message.value = "重算完成";
  else
    error.value =
      status === "failed"
        ? "重算失败，保留原报告。"
        : "重算版本已过期，请核对最新文档。";
}
async function poll(initial: API["Job"]) {
  busy.value = true;
  error.value = "";
  try {
    await track(initial);
  } catch {
    error.value = job.value
      ? "任务状态查询失败，请重试。"
      : "重算结束，请重新读取文档。";
    needsReload.value = true;
  } finally {
    busy.value = false;
  }
}
async function submit(
  action: "patches" | "review" | "recompute" | "waiver" | "waiver/revoke",
  body: API["Command"],
) {
  if (busy.value || locked.value || needsReload.value || !doc.value) return;
  message.value = error.value = "";
  if (action !== "patches" && dirty.value) {
    error.value = "请先保存或撤销草稿。";
    return;
  }
  if (
    doc.value.version !== body.base_version ||
    doc.value.result_sha256 !== body.result_sha256
  ) {
    error.value = "草稿版本不一致，请核对并手动合并。";
    return;
  }
  busy.value = true;
  try {
    const response = await fetch(root + path + "/" + action, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (response.status === 409) {
      const conflict: API["Conflict"] = await response.json();
      error.value =
        "版本冲突，服务端已更新至 v" +
        conflict.current_version +
        "。重新读取将保留本页草稿，请核对差异并手动合并。";
      needsReload.value = true;
    } else if (response.status === 501) {
      locked.value = true;
      error.value = "当前服务仅支持读取，未提交更改。";
    } else if (!response.ok) {
      error.value = "提交失败（" + response.status + "），请检查操作及输入。";
    } else if (action === "recompute") {
      await poll(await response.json());
    } else {
      needsReload.value = true;
      const revision: API["Revision"] = await response.json();
      if (revision.version !== body.base_version + 1) throw Error();
      await load({ page: page.value!.physical_page, blockId: selected.value });
      if (
        doc.value.version !== revision.version ||
        doc.value.review !== revision.review ||
        doc.value.gate_version !== revision.gate_version ||
        doc.value.result_sha256 !== body.result_sha256
      ) {
        error.value = "提交后版本已再次更新，请核对最新内容和本地差异。";
        return;
      }
      message.value =
        action === "patches"
          ? "修订已保存"
          : action === "waiver"
            ? `已记录人工豁免放行 · v${doc.value.version}`
            : action === "waiver/revoke"
              ? `已撤销人工豁免 · v${doc.value.version}`
              : `人工审核状态已更新 · ${reviews[doc.value.review]} v${doc.value.version}`;
    }
  } catch {
    error.value = needsReload.value
      ? "未能核实提交后的版本，请重新读取。"
      : "提交结果未知。请重新读取核对，本页草稿会保留。";
    needsReload.value = true;
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <div class="audit-workspace">
    <div v-if="error" class="bar" role="alert">
      <span class="block">{{ error }}</span>
      <el-button v-if="job" @click="poll(job)">重新查询任务</el-button>
      <el-button v-else @click="reload()">重新读取</el-button>
    </div>
    <div v-if="busy || message" role="status">
      {{ job ? "正在重算…" : busy ? "正在处理…" : message }}
    </div>
    <template v-if="doc && page">
      <section class="panel bar">
        <router-link to="/review">‹ 返回队列</router-link>
        <router-link
          v-if="!blocked(doc)"
          :to="{ path: '/ontology', query: { doc: doc.id } }"
          >发起本体构建</router-link
        >
        <span
          v-else-if="doc.review === 'approved'"
          class="block"
          :title="'当前不可进入本体构建：' + blocked(doc)"
          >暂不可构建（{{ blocked(doc) }}）</span
        >
        <strong :title="doc.name">{{ doc.name }}</strong>
        <el-pagination
          layout="prev, pager, next"
          :disabled="busy || !!job"
          :page-size="1"
          :total="doc.pages"
          :current-page="page.physical_page"
          @current-change="select({ page: $event, blockId: null })"
        />
      </section>
      <div class="bar summary">
        <span>人工审核 · {{ reviews[doc.review] }}　v{{ doc.version }}</span>
        <span
          >机器质检 · M7 v{{ doc.gate_version }}
          {{ fresh(doc) ? quality[doc.quality] : "已过期" }}</span
        >
        <template v-if="fresh(doc)"
          ><span
            v-for="(name, key) in purposes"
            :key="key"
            :class="doc.gate[key].decision"
            >{{ name }} {{ gates[doc.gate[key].decision] }}</span
          ></template
        >
        <strong v-else class="block">问题与门禁已过期，重算前禁止放行</strong>
        <el-tag
          v-if="hasWaiver(doc)"
          type="warning"
          size="small"
          :title="`${doc.waiver?.actor}：${doc.waiver?.reason}`"
          >人工豁免放行</el-tag
        >
        <span v-if="dirty">未保存</span>
      </div>
      <div class="split">
        <Viewer
          :key="page.physical_page"
          :doc="doc"
          :page="page"
          :selected="selected"
          @select="select"
        />
        <Editor
          :busy="busy || !!job"
          :doc="doc"
          :page="page"
          :issues="issues"
          :selected="selected"
          :readonly="locked || busy || needsReload"
          @select="select"
          @dirty="dirty = $event"
          @save="submit('patches', $event)"
          @review="submit('review', $event)"
          @recompute="submit('recompute', $event)"
          @waiver="submit('waiver', $event)"
          @revoke-waiver="submit('waiver/revoke', $event)"
        />
      </div>
    </template>
  </div>
</template>
