<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef } from "vue";
import { useRoute } from "vue-router";
import {
  DocumentChecked,
  Files,
  Connection,
  Lock,
} from "@element-plus/icons-vue";
import { reviews, gates, root, type API } from "../contract";
import {
  api,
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
  type Overview,
} from "./model";
import Results from "./Results.vue";
const route = useRoute();
const rag = route.path === "/rag";
const docs = shallowRef<Doc[]>([]),
  data = shallowRef<Overview>();
const chosen = ref<string[]>([]),
  key = ref(""),
  target = ref<Stage>(rag ? "cq" : "export"),
  busy = ref(false),
  error = ref(""),
  filter = ref("");
const selected = computed(() =>
  docs.value.filter((d) => chosen.value.includes(d.id)),
);
const current = computed(() =>
  data.value?.builds.find((b) => b.build_id === key.value),
);
const stop = computed(() => reason(selected.value, target.value));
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
    hint: "仅在本地进行 BM25 检索",
    icon: Connection,
  },
  {
    title: "工作台记录的调用",
    value: current.value?.calls.reduce((n, c) => n + c.count, 0) ?? 0,
    unit: "次",
    hint: data.value?.external ? "按提示逐次核准" : "仅单次授权后外发",
    icon: Lock,
  },
]);
let timer: number,
  alive = true;
const epoch = ref(0);
async function refresh(all = false) {
  clearTimeout(timer);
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
      const previous = docs.value;
      const eligible = list.filter((d) => !blocked(d));
      docs.value = list;
      chosen.value = list
        .filter(
          (d) =>
            !blocked(d) &&
            (previous.length
              ? chosen.value.includes(d.id) &&
                previous.some(
                  (p) =>
                    p.id === d.id &&
                    p.result_sha256 === d.result_sha256 &&
                    p.version === d.version,
                )
              : route.query.doc
                ? d.id === route.query.doc
                : eligible.length === 1),
        )
        .map((d) => d.id);
      epoch.value++;
    }
    data.value = await api<Overview>(base);
    if (!current.value) key.value = data.value.builds[0]?.build_id ?? "";
  } catch (e) {
    error.value = (e as Error).message;
    if (all) {
      docs.value = [];
      chosen.value = [];
      data.value = undefined;
    }
  } finally {
    if (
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
void refresh(true);
const dialog = ref<HTMLDialogElement>();
function authorize() {
  dialog.value!.close();
  void run(false, true);
}
async function run(retry = false, authorized = false) {
  busy.value = true;
  error.value = "";
  try {
    const state = retry
      ? await api<{ build_id: string }>(base + "/" + key.value + "/resume", {
          attempt: current.value?.attempt,
        })
      : await api<{ build_id: string }>(
          authorized ? "/api/v1/ontology/deepseek" : base,
          {
            target: target.value,
            documents: selected.value.map((d) => ({
              document_sha256: d.id,
              result_sha256: d.result_sha256,
              version: d.version,
            })),
          },
          authorized,
        );
    key.value = state.build_id;
    await refresh(true);
    clearTimeout(timer);
    timer = window.setTimeout(() => refresh(), 700);
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    busy.value = false;
  }
}
const warning = computed(() => {
  const b = current.value;
  if (!b) return "";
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
  if (b.status === "waiting")
    return !data.value?.external && ["cq", "tbox", "abox"].includes(b.stage)
      ? "未配置外发许可，模型生成已暂停。双放行材料可在下方本地检索。"
      : names[b.stage] + "处理器未装配，请检查服务端配置。";
  if (b.status === "invalid")
    return b.error === "validation unverified"
      ? "实际查询尚未覆盖全部问题，禁止导出。请核对查询计划并重新构建。"
      : "验证存在错误，禁止导出。请查看验证报告。";
  if (b.status === "failed")
    return b.error === "interrupted"
      ? "上次执行中断，已保留已提交阶段。"
      : b.error === "PermissionError"
        ? "请核对当前版本、用途、外发许可及调用限额。"
        : "处理器失败 · " + b.error;
  return "";
});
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
      <div class="scroll">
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
                  v-model="chosen"
                  :disabled="!!blocked(d)"
                  :value="d.id"
                  :aria-label="d.name"
                />
              </td>
              <td>
                <div class="filename" :title="d.name">{{ d.name }}</div>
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
                v-for="key in (['terms', 'rag', 'cq'] as const)"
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
      <div class="tools action">
        <b>构建至</b
        ><el-select v-model="target" style="width: 174px" :disabled="rag"
          ><el-option
            v-for="(name, id) in names"
            :value="id"
            :key="id"
            :label="name + (id === 'cq' ? '（独立）' : '')"
        /></el-select>
        <span class="grow" :class="{ warn: stop }">{{
          stop ||
          pipeline(target)
            .map((s) => names[s])
            .join(" → ")
        }}</span>
        <el-button
          type="primary"
          :loading="busy"
          :disabled="!!stop || (target !== 'terms' && !data?.deepseek_ready)"
          @click="target === 'terms' ? run() : dialog?.showModal()"
          >{{
            target === "terms" ? "本地提取" : "授权 DeepSeek 构建"
          }}</el-button
        >
      </div>
      <p
        v-if="target !== 'terms' && data?.deepseek_ready === false"
        role="alert"
      >
        服务端 DeepSeek 配置不可用，请检查工作台启动账户和加密配置。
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
        <form @submit.prevent="authorize">
          <h3>单次授权 · {{ names[target] }}</h3>
          <p v-for="d in selected" :key="d.id">
            {{ d.name }} · v{{ d.version }}
          </p>
          <p>
            将向 api.deepseek.com 的 deepseek-v4-pro
            发送已放行内容，可能产生费用。CQ 取最多 10
            个双放行片段（优先术语），结构建模使用放行术语和问题，实例抽取使用所选单元原文。最多
            12 次请求，无重试。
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
      <div class="tools">
        <h3>构建版本</h3>
        <el-select v-if="current" v-model="key" style="width: min(375px, 100%)"
          ><el-option
            v-for="b in data?.builds"
            :key="b.build_id"
            :value="b.build_id"
            :label="
              names[b.request.target] +
              ' · ' +
              b.build_id.slice(0, 10) +
              ' · ' +
              new Date(b.updated_at).toLocaleString()
            "
        /></el-select>
        <template v-if="current"
          ><el-tag>{{
            current.error === "validation unverified"
              ? "未验证"
              : states[current.status]
          }}</el-tag
          ><span>阶段执行 {{ current.attempt }} 次</span
          ><span class="grow" /><el-button
            v-if="['failed', 'waiting'].includes(current.status)"
            :disabled="
              !current.compatible || !data?.handlers.includes(current.stage)
            "
            :loading="busy"
            @click="run(true)"
            >恢复构建</el-button
          ></template
        >
      </div>
      <template v-if="current">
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
        <div class="tools">
          <b>{{ names[current.stage] }}</b><el-progress
            class="grow"
            :percentage="current.percent"
          />
        </div>
        <p class="notice" v-if="warning">{{ warning }}</p>
        <Results
          :key="key + current.completed.length + epoch"
          :build="current"
          :rag="rag"
          :retrieval="!!data?.retrieval"
        />
      </template>
      <p v-else>暂无构建记录。请选择已批准的文档和目标阶段。</p>
    </section>
  </div>
</template>
<style scoped>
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
  padding-top: 4px;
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
</style>
