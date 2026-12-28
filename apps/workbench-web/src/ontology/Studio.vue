<script setup lang="ts">
import { computed, watch, onBeforeUnmount, ref, shallowRef } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  DocumentChecked,
  Files,
  Connection,
  Lock,
} from "@element-plus/icons-vue";
import { reviews, gates, root, type API } from "../contract";
import {
  api,
  matchingBuilds,
  revision,
  revisionKey,
  tabs,
  type ResultTab,
  base,
  names,
  states,
  blocked,
  effectiveReleased,
  hasWaiver,
  reason,
  pipeline,
  joint,
  type Doc,
  type Stage,
  type Mode,
  type Build,
  type Overview,
} from "./model";
import Results from "./Results.vue";
const route = useRoute(),
  router = useRouter();
const rag = route.path === "/rag";
const docs = shallowRef<Doc[]>([]),
  data = shallowRef<Overview>();
const chosen = ref<string[]>([]),
  key = ref(""),
  mode = ref<Mode>(rag ? "module" : "full"),
  moduleTarget = ref<"terms" | "cq">(rag ? "cq" : "terms"),
  target = computed<Stage>(() =>
    mode.value === "module" ? moduleTarget.value : "validation",
  ),
  busy = ref(false),
  error = ref(""),
  filter = ref("");
const selected = computed(() =>
  docs.value.filter((d) => chosen.value.includes(d.id)),
);
const revisions = computed(() => selected.value.map(revision));
const missing = computed(() => selected.value.length !== chosen.value.length);
const scopeId = computed(() => revisions.value.map(revisionKey).join(","));
// A snapshot is selectable for its exact document only. Keep it out of job controls.
const available = computed(() => {
  const jobs = data.value?.builds ?? [];
  const trial = data.value?.experiment;
  return trial ? [...jobs, trial] : jobs;
});
const matches = computed(() =>
  missing.value || selected.value.some((d) => blocked(d))
    ? []
    : matchingBuilds(available.value, revisions.value),
);
const current = computed(
  () => matches.value.find((b) => b.build_id === key.value) ?? matches.value[0],
);
const projected = computed(
  () =>
    !!current.value &&
    current.value.request.documents.length > selected.value.length,
);
const tabChoice = ref<ResultTab>();
const tab = computed<ResultTab>({
  get: () =>
    tabChoice.value ??
    (rag ? "search" : current.value?.experimental_batch ? "cq" : (current.value?.completed.at(-1) ?? "search")),
  set: (t) => (tabChoice.value = t),
});
const stop = computed(() =>
  missing.value
    ? "所选文档缺少当前解析版本"
    : reason(selected.value, target.value),
);
const selectionError = computed(() => {
  if (!data.value) return error.value || "正在核对文档与构建记录…";
  if (missing.value)
    return "所选文档没有当前解析结果，请先在文档库核对激活版本。";
  if (!selected.value.length)
    return "请选择文档查看成果。勾选多份文档可查看或创建对应的联合构建。";
  const stale = selected.value.some((d) =>
    data.value?.builds.some((b) =>
      b.request.documents.some(
        (r) =>
          r.document_sha256 === d.id &&
          revisionKey(r) !== revisionKey(revision(d)),
      ),
    ),
  );
  if (stale)
    return "历史构建与当前版本不匹配。请核对当前版本及放行范围，再按需构建。";
  if (selected.value.some((d) => blocked(d)))
    return "当前版本暂无可查看的构建。请先核对审核和质检放行状态。";
  return selected.value.length > 1
    ? "所选版本组合尚未联合构建。可单独查看各篇成果，或在上方选择模式构建。"
    : "当前版本尚未构建。请在上方选择已放行的构建模式。";
});
function setSelection(ids: string[]) {
  if (
    chosen.value.length === ids.length &&
    chosen.value.every((id, i) => ids[i] === id)
  )
    return;
  chosen.value = ids;
  key.value = "";
  error.value = "";
  dialog.value?.close();
  submission.value = undefined;
}
function choose(ids: string[]) {
  setSelection(ids);
  void router.replace({
    query: { ...route.query, doc: ids.length ? ids : undefined },
  });
}
function toggle(id: string) {
  const active = selected.value.filter((d) => !blocked(d)).map((d) => d.id);
  choose(
    active.includes(id) ? active.filter((k) => k !== id) : [...active, id],
  );
}
function readRoute() {
  const raw = route.query.doc;
  const ids = Array.isArray(raw) ? raw : [raw];
  setSelection([...new Set(ids.filter((v): v is string => !!v))]);
}
function openJoint(b: Build) {
  choose(b.request.documents.map((r) => r.document_sha256));
  key.value = b.build_id;
}
const hasJointVersions = computed(() =>
  current.value?.request.documents.every((r) =>
    docs.value.some(
      (d) => !blocked(d) && revisionKey(revision(d)) === revisionKey(r),
    ),
  ),
);
const matchingCount = (d: Doc) =>
  blocked(d)
    ? 0
    : matchingBuilds(available.value, [revision(d)]).length;
const metrics = computed(() => [
  {
    title: "审核通过",
    value: docs.value.filter((d) => d.review === "approved").length,
    unit: "份",
    hint: "共 " + docs.value.length + " 份当前结果",
    icon: DocumentChecked,
  },
  {
    title: "术语放行",
    value: selected.value.reduce(
      (n, d) => n + effectiveReleased(d, "terms").length,
      0,
    ),
    unit: "个单元",
    hint: "已选 " + selected.value.length + " 份文档",
    icon: Files,
  },
  {
    title: "RAG 与 CQ 双放行",
    value: selected.value.reduce((n, d) => n + joint(d), 0),
    unit: "个单元",
    hint: current.value?.experimental_batch ? "试验版仅匹配 6 个证据单元" : "仅在本地进行 BM25 检索",
    icon: Connection,
  },
  {
    title: projected.value ? "联合构建调用" : "当前构建调用",
    value: current.value?.calls.reduce((n, c) => n + c.count, 0) ?? 0,
    unit: "次",
    hint: data.value?.external ? "按提示逐次核准" : "仅单次授权后外发",
    icon: Lock,
  },
]);
let timer: number,
  alive = true;
const epoch = ref(0);
let requestId = 0;
async function refresh(all = false) {
  clearTimeout(timer);
  const request = ++requestId;
  if (all) {
    data.value = undefined;
    epoch.value++;
  }
  try {
    if (all) {
      const list: Doc[] = [];
      let more = true;
      while (more) {
        const page = await api<API["Queue"]>(
          root + "?limit=100&offset=" + list.length,
        );
        list.push(...page.items);
        more = !!page.items.length && list.length < page.total;
      }
      if (!alive || request !== requestId) return;
      docs.value = list;
    }
    const next = await api<Overview>(base);
    if (!alive || request !== requestId) return;
    data.value = next;
    if (
      all &&
      !rag &&
      current.value?.mode === "guided" &&
      current.value.status === "waiting" &&
      !projected.value
    )
      mode.value = "guided";
  } catch (e) {
    if (!alive || request !== requestId) return;
    error.value = (e as Error).message;
    if (all) {
      docs.value = [];
      data.value = undefined;
    }
  } finally {
    if (
      request === requestId &&
      alive &&
      data.value?.builds.some((b) => ["queued", "running"].includes(b.status))
    )
      timer = window.setTimeout(() => refresh(), 1400);
  }
}
onBeforeUnmount(() => {
  alive = false;
  clearTimeout(timer);
});

const dialog = ref<HTMLDialogElement>();
const modes = {
  full: ["完整构建", "一次授权，自动执行五个阶段至验证。"],
  guided: ["分阶段构建", "每步暂停查看结果，确认后继续。"],
  module: ["指定模块构建", "只运行选定模块，不补跑其他阶段。"],
};
const plans = "/api/v1/ontology/plans";
const pending = computed(() =>
  data.value?.builds.find(
    (b) =>
      b.compatible &&
      b.mode === mode.value &&
      b.request.target === target.value &&
      ["queued", "running", "waiting"].includes(b.status) &&
      revisions.value.length === b.request.documents.length &&
      revisions.value.every((r) =>
        b.request.documents.some(
          (x) =>
            x.document_sha256 === r.document_sha256 &&
            x.result_sha256 === r.result_sha256 &&
            x.version === r.version,
        ),
      ),
  ),
);
function scope(m: Mode, t: Stage, done = 0) {
  const rest = pipeline(t).slice(done);
  return m === "guided" ? rest.slice(0, 1) : rest;
}
function remote(steps: Stage[]) {
  return steps.some((s) => ["cq", "tbox", "abox"].includes(s));
}
const startRemote = computed(() => remote(scope(mode.value, target.value)));
function cannotResume(b: Build) {
  if (!b.compatible) return true;
  if (!b.mode) return !data.value?.handlers.includes(b.stage);
  return (
    remote(scope(b.mode, b.request.target, b.completed.length)) &&
    (!data.value?.deepseek_ready ||
      b.calls.reduce((n, c) => n + c.count, 0) >= 12)
  );
}
function status(b: Build) {
  return b.mode === "guided" && b.status === "waiting"
    ? "待确认"
    : states[b.status];
}
const submission = shallowRef<{
  url: string;
  body: unknown;
  steps: Stage[];
  documents: API["BuildInput"]["documents"];
}>();
let last = "",
  operation = "";
function begin(b?: Build) {
  if (
    busy.value ||
    dialog.value?.open ||
    missing.value ||
    (b ? projected.value : !!stop.value)
  )
    return;
  const steps = b
    ? b.mode
      ? scope(b.mode, b.request.target, b.completed.length)
      : []
    : scope(mode.value, target.value);
  const documents = b?.request.documents ?? revisions.value;
  const payload = { documents, mode: mode.value, target: target.value };
  if (!b && last !== JSON.stringify(payload)) {
    last = JSON.stringify(payload);
    operation = crypto.randomUUID().replaceAll("-", "");
  }
  submission.value = {
    url: b
      ? b.mode
        ? plans + "/" + b.build_id + "/continue"
        : base + "/" + b.build_id + "/resume"
      : plans,
    body: b ? { attempt: b.attempt } : { ...payload, operation },
    steps,
    documents,
  };
  if (remote(steps)) dialog.value?.showModal();
  else void run();
}
async function run() {
  if (busy.value || !submission.value) return;
  const { url, body, steps } = submission.value;
  const startScope = scopeId.value;
  dialog.value?.close();
  busy.value = true;
  error.value = "";
  try {
    const state = await api<{ build_id: string }>(url, body, remote(steps));
    if (startScope === scopeId.value) key.value = state.build_id;
    await refresh(true);
    if (current.value?.build_id === state.build_id) last = "";
  } catch (e) {
    if (startScope === scopeId.value) error.value = (e as Error).message;
    await refresh();
  } finally {
    busy.value = false;
  }
}
const warning = computed(() => {
  const b = current.value;
  if (!b) return "";
  if (b.experimental_batch)
    return "SAMOD 首批五题 · 单文档试验版 · 只读。离线验证通过，未获业务下载授权。时效未知，M7 WARNING。A101 仅呈现一般条件，A057 为强制防范替代题。";
  if (
    !b.compatible &&
    b.calls.some((c) => c.model === "deepseek-v4-pro") &&
    b.calls.every((c) => c.model === "deepseek-v4-pro")
  ) {
    if (b.status === "failed" || b.status === "invalid")
      return "构建中止 · " + b.error + "。已保留完成阶段，重新构建需再次授权。";
    return "DeepSeek 单次授权 · 不自动续发";
  }
  if (!b.compatible && b.status === "succeeded")
    return "历史构建 · 已保留原调用记录，业务验收前禁止下载。";
  if (!b.compatible) return "配置已变化。如需继续，请按当前配置发起新构建。";
  if (
    b.mode &&
    ["waiting", "failed"].includes(b.status) &&
    remote(scope(b.mode, b.request.target, b.completed.length))
  ) {
    if (b.calls.reduce((n, c) => n + c.count, 0) >= 12)
      return "已用完 12 次调用额度，无法继续外发。";
    if (!data.value?.deepseek_ready)
      return "服务端加密配置不可用，无法继续外发。";
  }
  if (b.status === "waiting" && b.mode === "guided")
    return (
      "已保存" +
      names[b.completed.at(-1)!] +
      "结果。请在下方核对，确认后仅执行" +
      names[b.stage] +
      "。"
    );
  if (b.status === "waiting")
    return !data.value?.external && ["cq", "tbox", "abox"].includes(b.stage)
      ? "未配置外发许可，模型生成已暂停。双放行材料可在下方本地检索。"
      : names[b.stage] + "处理器未装配，请检查服务端配置。";
  if (b.status === "invalid")
    return b.error === "validation unverified"
      ? "实际查询尚未覆盖全部问题，禁止导出。请核对查询计划并重新构建。"
      : "验证存在错误，禁止导出。请查看验证报告。";
  if (b.status === "failed" && b.mode && b.error === "ValueError")
    return (
      names[b.stage] +
      "的输入或生成结果未通过校验，请核对上游结果与证据。重试将从此阶段开始。"
    );
  if (b.status === "failed")
    return b.error === "interrupted"
      ? "上次执行中断，已保留已提交阶段。"
      : b.error === "PermissionError"
        ? "请核对当前版本、用途、外发许可及调用限额。"
        : "处理器失败 · " + b.error;
  return "";
});
const tableView = ref<HTMLElement>();
const modePanel = ref<HTMLElement>();
watch(
  [selected, filter],
  () => {
    const box = tableView.value;
    const row = box?.querySelector("tr.picked");
    if (!box || !row || selected.value.length !== 1) return;
    const bounds = box.getBoundingClientRect();
    const rect = row.getBoundingClientRect();
    if (rect.top < bounds.top + 40 || rect.bottom > bounds.bottom)
      box.scrollTop += rect.top - bounds.top - 60;
  },
  { flush: "post" },
);
function chooseMode(m: Mode, module?: "terms" | "cq") {
  mode.value = m;
  if (module) moduleTarget.value = module;
  modePanel.value?.scrollIntoView({ block: "center" });
}
watch(() => route.query.doc, readRoute, { immediate: true });
void refresh(true);
</script>
<template>
  <div class="studio">
    <div class="metrics">
      <section v-for="m in metrics" :key="m.title" class="panel">
        <el-icon><component :is="m.icon" /></el-icon>{{ m.title
        }}<b
          >{{ m.value }} <small>{{ m.unit }}</small></b
        >
        <footer>{{ m.hint }}</footer>
      </section>
    </div>
    <section class="panel">
      <div class="tools">
        <h3>{{ rag ? "检索材料" : "构建范围" }}</h3>
        <el-input
          style="width: 205px"
          v-model="filter"
          clearable
          placeholder="查找当前文档"
        /><span class="grow" /><el-button
          @click="
            error = '';
            refresh(true);
          "
          >刷新版本</el-button
        >
      </div>
      <div class="scroll" ref="tableView">
        <table>
          <thead>
            <tr>
              <th>选用</th>
              <th>文档 / 当前版本</th>
              <th>审核状态</th>
              <th>术语门禁</th>
              <th>RAG</th>
              <th>CQ</th>
              <th>双放行</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="d in docs.filter((x) => x.name.includes(filter))"
              :key="d.id"
              :class="{ picked: chosen.includes(d.id) }"
            >
              <td>
                <input
                  type="checkbox"
                  :checked="chosen.includes(d.id) && !blocked(d)"
                  @change="toggle(d.id)"
                  :disabled="!!blocked(d)"
                  :value="d.id"
                  :aria-label="d.name"
                />
              </td>
              <td>
                <button
                  type="button"
                  class="filename"
                  :title="d.name"
                  @click="choose([d.id])"
                >
                  {{ d.name }}
                </button>
                <small :title="d.result_sha256"
                  >v{{ d.version }} · {{ d.pages }} 页 ·
                  {{ d.result_sha256.slice(0, 10) }}</small
                >
              </td>
              <td>
                <span :class="blocked(d) ? 'warn' : 'pass'">{{
                  reviews[d.review]
                }}</span><small v-if="d.review === 'approved'">
                  {{ blocked(d) }}</small
                ><small v-else> · 不可构建</small>
                <div
                  v-if="hasWaiver(d) && d.waiver"
                  class="waiver-badge"
                  :title="`${d.waiver.actor}（${new Date(d.waiver.at).toLocaleString('zh-CN', { hour12: false })}）：${d.waiver.reason}`"
                >
                  <el-tag type="warning" size="small">人工豁免放行</el-tag>
                  <small> {{ d.waiver.reason }}</small>
                </div>
              </td>
              <td
                v-for="key in ['terms', 'rag', 'cq'] as const"
                :key="key"
                :class="
                  d.review === 'approved'
                    ? effectiveReleased(d, key).length
                      ? 'pass'
                      : d.gate[key].decision
                    : 'muted'
                "
                :title="
                  hasWaiver(d) && d.waiver?.purposes.includes(key)
                    ? `原始 M7：${gates[d.gate[key].decision]}（${d.gate[key].reasons.join(' · ')}）｜人工豁免：${d.waiver.reason}`
                    : d.gate[key].reasons.join(' · ')
                "
              >
                {{
                  d.version !== d.gate_version
                    ? "已过期"
                    : hasWaiver(d) &&
                        d.waiver?.purposes.includes(key) &&
                        (d.quality === "FAILED" ||
                          d.gate[key].decision !== "pass")
                      ? "豁免放行"
                      : gates[d.gate[key].decision]
                }}
                {{ effectiveReleased(d, key).length }}
              </td>
              <td>{{ joint(d) }}</td>
              <td>
                <button type="button" class="peek" @click="choose([d.id])">
                  {{
                    data?.experiment?.request.documents[0]?.document_sha256 === d.id
                      ? '查看成果 · SAMOD'
                      : matchingCount(d)
                      ? "查看成果 · " + matchingCount(d)
                      : "查看状态"
                  }}
                </button>
                <router-link :to="'/review/' + d.id">{{
                  blocked(d) ? "去审核" : "核对原文"
                }}</router-link>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="!docs.length">
        暂无可审核的解析结果。<router-link to="/library"
          >查看文档库</router-link
        >
      </p>
      <div class="selection" v-if="selected.length">
        <b>{{
          selected.length === 1
            ? "当前文档"
            : "联合范围 · " + selected.length + " 份"
        }}</b>
        <button
          v-for="d in selected"
          :key="d.id"
          @click="choose([d.id])"
          :title="d.result_sha256"
        >
          {{ d.name }} · v{{ d.version }}
        </button>
        <button class="clear" @click="choose([])">清空选择</button>
      </div>
      <h3>构建模式</h3>
      <div class="modes" ref="modePanel" role="group" aria-label="构建模式">
        <button
          v-for="(item, id) in modes"
          :key="id"
          :aria-pressed="mode === id"
          :disabled="busy"
          @click="mode = id"
        >
          <b>{{ item[0] }}{{ id === "full" ? "（推荐）" : "" }}</b>
          <small>{{ item[1] }}</small>
        </button>
      </div>
      <div v-if="mode === 'module'" class="tools">
        <el-radio-group v-model="moduleTarget">
          <el-radio-button value="terms">术语提取</el-radio-button>
          <el-radio-button value="cq">CQ 提炼</el-radio-button>
        </el-radio-group>
        <small
          >{{
            target === "terms"
              ? "仅本地处理，需术语放行。"
              : "需 RAG 与 CQ 双放行及外发授权，无需术语结果。"
          }}
          建模、实例和验证依赖上游结果，请用分阶段构建。</small
        >
      </div>
      <small v-else
        >需审核通过、术语放行及 RAG 与 CQ 双放行。{{
          mode === "guided"
            ? "先本地提取术语，涉及外发时逐阶段授权。"
            : "涉及外发，启动前需授权。"
        }}
        验证后不自动导出。</small
      >
      <div class="tools action">
        <b>执行范围 · {{ selected.length }} 份</b>
        <span class="grow">{{
          pipeline(target)
            .map((s) => names[s])
            .join(" → ")
        }}</span>
        <el-button v-if="pending && !missing" @click="key = pending.build_id"
          >查看已有任务 · {{ status(pending) }}</el-button
        >
        <el-button
          v-else
          type="primary"
          :loading="busy"
          :disabled="!!stop || !data || (startRemote && !data.deepseek_ready)"
          @click="begin()"
        >
          {{
            startRemote
              ? "授权并启动"
              : mode === "guided"
                ? "启动第一阶段"
                : "本地提取"
          }}
        </el-button>
      </div>
      <p class="warn" v-if="stop">{{ stop }}</p>
      <p
        v-if="target !== 'terms' && data?.deepseek_ready === false"
        role="alert"
      >
        服务端 DeepSeek 加密配置不可用，外发阶段无法执行。
      </p>
      <dialog
        ref="dialog"
        style="
          max-width: min(490px, 88vw);
          border: 0;
          border-radius: 12px;
          padding: 26px;
          line-height: 1.65;
          color: #233953;
        "
      >
        <form @submit.prevent="run">
          <h3>
            单次授权 · {{ submission?.steps.map((s) => names[s]).join(" → ") }}
          </h3>
          <p v-for="d in submission?.documents" :key="d.document_sha256">
            {{
              docs.find((x) => x.id === d.document_sha256)?.name ||
              d.document_sha256
            }}
            · v{{ d.version }}
          </p>
          <p>
            将向 api.deepseek.com 的 deepseek-v4-pro
            发送已放行内容，可能产生费用。CQ 取最多 10
            个双放行片段（优先术语），结构建模使用放行术语和问题，实例抽取使用所选单元原文。仅执行标题所列阶段，整项构建累计最多
            12 次请求，不自动重试。
          </p>
          <p>新任务仅自动核验可唯一定位的定义题。未覆盖的问题会阻断导出。</p>
          <el-button @click="dialog?.close()">取消</el-button
          ><el-button native-type="submit" type="primary"
            >同意外发并构建</el-button
          >
        </form>
      </dialog>
      <p v-if="error" class="block" role="alert">{{ error }}</p>
    </section>
    <section class="panel history">
      <div class="heading">
        <small>{{
          selected.length > 1
            ? "联合成果"
            : projected
              ? "联合构建 · 单篇证据"
              : "文档成果"
        }}</small>
        <h3>
          {{
            selected.map((d) => d.name + " · v" + d.version).join("、") ||
            "未选择可用文档"
          }}
        </h3>
      </div>
      <div class="tools" v-if="current">
        <h3>匹配构建 · {{ matches.length }}</h3>
        <el-select
          :model-value="current.build_id"
          @update:model-value="key = $event"
          style="width: min(375px, 100%)"
          ><el-option
            v-for="b in matches"
            :key="b.build_id"
            :value="b.build_id"
            :label="
              b.experimental_batch ? 'SAMOD · 单文档试验版 · 只读' : (b.request.documents.length > 1 ? '联合 · ' : '单篇 · ') +
              (b.mode ? modes[b.mode][0] + ' · ' + status(b) + ' · ' : '') +
              names[b.request.target] +
              ' · ' +
              b.build_id.slice(0, 10) +
              ' · ' +
              new Date(b.updated_at).toLocaleString()
            "
        /></el-select>
        <template v-if="current && !current.experimental_batch"
          ><el-tag>{{
            current.error === "validation unverified"
              ? "未验证"
              : status(current)
          }}</el-tag
          ><span>阶段执行 {{ current.attempt }} 次</span
          ><span class="grow" /><el-button
            v-if="!projected && ['failed', 'waiting'].includes(current.status)"
            :disabled="cannotResume(current)"
            :loading="busy"
            @click="begin(current)"
            >{{
              current.status === "failed"
                ? "重试 · " + names[current.stage]
                : current.mode
                  ? "确认继续 · " + names[current.stage]
                  : "恢复构建"
            }}</el-button
          ></template
        >
      </div>
      <div class="notice" v-if="projected && current">
        仅展示证据全部来自当前版本的条目。跨文档内容、联合验证和导出仅在完整联合范围可见。
        <el-button v-if="hasJointVersions" @click="openJoint(current)"
          >切换至联合范围 · {{ current.request.documents.length }} 份</el-button
        >
      </div>
      <template v-if="current && !projected">
        <p>
          <router-link
            v-for="r in current.request.documents"
            :key="r.document_sha256"
            :to="'/review/' + r.document_sha256"
            >{{
              docs.find((d) => d.id === r.document_sha256)?.name ||
              r.document_sha256.slice(0, 10)
            }}
            · v{{ r.version }}　</router-link
          ><small v-for="c in current.calls" :key="c.stage + c.model"
            >{{ names[c.stage] || "探测" }} · {{ c.model }} ×
            {{ c.count }}　</small
          >
        </p>
        <div class="tools" v-if="!current.experimental_batch">
          <small
            v-for="s in pipeline(current.request.target)"
            :key="s"
            :class="{
              pass: current.completed.includes(s),
              warn: s === current.stage && !current.completed.includes(s),
            }"
            >{{
              current.completed.includes(s)
                ? "✓ "
                : s === current.stage
                  ? "▶ "
                  : ""
            }}{{ names[s] }}</small
          ><el-progress class="grow" :percentage="current.percent" />
        </div>
        <p class="notice" v-if="warning">{{ warning }}</p>
      </template>
      <el-tabs v-model="tab"
        ><el-tab-pane
          v-for="(title, k) in tabs"
          :key="k"
          :name="k"
          :label="title"
      /></el-tabs>
      <Results
        v-if="current"
        :key="
          [current.build_id, scopeId, current.completed.length, epoch].join('/')
        "
        :build="current"
        :scope="revisions"
        :projected="projected"
        :tab="tab"
        :retrieval="!!data?.retrieval"
      />
      <div v-else class="no-results" role="status">
        <b>{{ tabs[tab] }} · 暂无结果</b>
        <p>{{ selectionError }}</p>
        <router-link v-if="missing" to="/library">查看文档库</router-link>
        <template v-else>
          <router-link
            v-for="d in selected.filter((x) => blocked(x))"
            :key="d.id"
            :to="'/review/' + d.id"
            >去审核 · {{ d.name }}</router-link
          >
          <button
            v-if="selected.length === 1 && !reason(selected, 'validation')"
            class="peek"
            @click="chooseMode('guided')"
          >
            选择分阶段构建
          </button>
          <button
            v-else-if="selected.length === 1 && !reason(selected, 'terms')"
            class="peek"
            @click="chooseMode('module', 'terms')"
          >
            选择术语提取
          </button>
          <button
            v-else-if="selected.length === 1 && !reason(selected, 'cq')"
            class="peek"
            @click="chooseMode('module', 'cq')"
          >
            选择 CQ 提炼
          </button>
          <button
            v-for="d in (selected.length > 1
              ? selected
              : !chosen.length
                ? docs
                : []
            ).filter((d) => matchingCount(d))"
            :key="d.id"
            class="peek"
            @click="choose([d.id])"
          >
            查看{{ d.name }} · v{{ d.version }}
          </button>
        </template>
      </div>
    </section>
  </div>
</template>
<style scoped>
.modes {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(225px, 100%), 1fr));
  gap: 10px;
  margin: 12px 0;
}
.modes button {
  background: white;
  border: 1px solid #d7e1ed;
  border-radius: 9px;
  text-align: left;
  padding: 13px;
  cursor: pointer;
  font: inherit;
  color: #233953;
}
.modes button[aria-pressed="true"] {
  background: #eff6ff;
  border-color: #2864ff;
  color: #1650bf;
}
.modes small {
  display: block;
  margin-top: 5px;
}
.history {
  margin-top: 14px;
}
.tools {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
h3 {
  margin: 0;
  font-size: 16px;
}
.grow {
  flex: 1;
  min-width: 145px;
}
.scroll {
  overflow: auto;
  max-height: 248px;
  margin: 14px 0;
}
table {
  border-collapse: collapse;
  width: 100%;
  text-align: left;
  white-space: nowrap;
}
th,
td {
  padding: 11px;
  border-bottom: 1px solid #edf0f5;
}
th {
  position: sticky;
  top: 0;
  background: #f5f7fb;
  color: #536884;
  font-weight: 500;
}
.filename {
  max-width: clamp(200px, 27vw, 540px);
  overflow: hidden;
  text-overflow: ellipsis;
  margin-bottom: 4px;
}
input {
  width: 16px;
  height: 16px;
  accent-color: #2864ff;
}
.picked {
  background: #f5f9ff;
}
small,
.action span {
  font: 13px "Microsoft Yahei";
  color: #677a95;
}
.warn,
.action .warn,
.notice {
  color: #9c550e;
}
.notice {
  background: #fff7e8;
  padding: 10px 14px;
  border-radius: 5px;
}
.muted {
  color: #677a95;
}
.pass {
  color: #087962;
}
.action {
  padding-top: 14px;
}
.history p {
  word-break: break-word;
}
.waiver-badge {
  margin-top: 4px;
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
}
button.filename,
.peek,
.selection button {
  font: inherit;
  border: 0;
  padding: 0;
  background: transparent;
  cursor: pointer;
  color: #185cca;
}
button.filename {
  display: block;
  text-align: left;
  white-space: nowrap;
}
.peek {
  margin-right: 14px;
}
.peek:hover,
.filename:hover,
.selection button:hover {
  text-decoration: underline;
}
.selection,
.heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 16px;
}
.selection {
  padding: 12px 14px;
  background: #eff6ff;
  border-radius: 8px;
}
.selection button,
.heading h3 {
  overflow-wrap: anywhere;
  text-align: left;
}
.selection .clear {
  margin-left: auto;
}
.heading small {
  background: #dff5f4;
  padding: 5px 9px;
  color: #126565;
  border-radius: 5px;
}
.no-results {
  background: #f6f9fd;
  border-radius: 10px;
  padding: 22px;
  line-height: 1.65;
}
.no-results p {
  margin: 6px 0;
  color: #526681;
}
</style>
