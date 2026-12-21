<script setup lang="ts">
import GraphStudio from "./GraphStudio.vue";
import { computed, ref, shallowRef } from "vue";
import {
  api,
  base,
  names,
  concepts,
  citeKey,
  type Build,
  type Report,
  type Cite,
  type Stage,
  type Row,
} from "./model";
const props = defineProps<{ build: Build; rag: boolean; retrieval: boolean }>();
const url = base + "/" + props.build.build_id;
const counts: Record<string, string> = {
  terms: "术语",
  cq: "CQ",
  tbox: "TBox",
  abox: "ABox",
};
const tabs = {
  search: "双放行检索",
  terms: "术语表",
  cq: "能力问题",
  tree: "概念树",
  tbox: "结构图",
  abox: "实例图",
  validation: "验证报告",
  export: "导出下载",
};
const tab = ref<keyof typeof tabs>(
  props.rag || !props.build.completed.length
    ? "search"
    : props.build.completed.at(-1)!,
);
const error = ref(""),
  query = ref(""),
  loading = ref(false),
  report = shallowRef<Report>(),
  hits = shallowRef<{
    chunks: number;
    hits: { text: string; score: number; evidence: Cite[] }[];
  }>();
const focus = ref<Cite[]>([]),
  caption = ref(""),
  visible = ref(false),
  filter = ref("");
const sources = computed(() => {
  const keys = new Set(focus.value.map(citeKey));
  return report.value?.materials.filter((m) => keys.has(citeKey(m))) ?? [];
});
function show(title: string, evidence: Cite[]) {
  caption.value = title;
  focus.value = evidence;
  visible.value = true;
}
async function load() {
  try {
    report.value = await api<Report>(url + "/report");
  } catch (e) {
    error.value = (e as Error).message;
  }
}
void load();
async function search() {
  loading.value = true;
  error.value = "";
  hits.value = undefined;
  try {
    hits.value = await api(url + "/search", { query: query.value.trim() });
  } catch (e) {
    error.value = (e as Error).message;
    report.value = undefined;
  } finally {
    loading.value = false;
  }
}
const output = (stage: Stage) =>
  report.value?.outputs.find((o) => o.stage === stage);
const graph = computed(() => [
  ...(output("tbox")?.items ?? []),
  ...(output("abox")?.items ?? []),
]);
const labels = computed(
  () =>
    new Map(
      graph.value
        .filter((r) => r.predicate === "rdfs:label")
        .map((r) => [r.subject, r.object]),
    ),
);
const terms: Record<string, string> = {
  "o4:coversCQ": "覆盖问题",
  "o4:sourceTerm": "来源术语",
  "rdf:type": "类型",
  "rdfs:label": "名称",
  "rdfs:subClassOf": "上位类",
  "rdfs:domain": "定义域",
  "rdfs:range": "值域",
  "skos:altLabel": "别名",
  "skos:definition": "定义",
  "owl:Class": "类",
  "owl:ObjectProperty": "对象属性",
  "owl:DatatypeProperty": "数据属性",
  "owl:Restriction": "限制",
};
const label = (id: string) =>
  labels.value.get(id) ??
  (Object.hasOwn(terms, id) ? terms[id] : undefined) ??
  (id.startsWith("urn:") ? id.slice(0, 26) + "…" : id);
function node(id: string, r: Row) {
  const refs = graph.value
    .filter((x) => x.subject === id)
    .flatMap((x) => x.evidence);
  show(label(id), refs.length ? refs : r.evidence);
}
const active = computed(() =>
  output(tab.value === "tree" ? "tbox" : (tab.value as Stage)),
);
const tree = computed(() => concepts(output("tbox")?.items ?? []));
const center = ref("");
const subjects = computed(() => [
  ...new Set(active.value?.items.map((r) => r.subject)),
]);
const rows = computed(
  () =>
    active.value?.items.filter(
      (r) =>
        (!center.value ||
          r.subject === center.value ||
          r.object === center.value) &&
        (!filter.value ||
          [
            r.label,
            r.question,
            r.message,
            r.subject,
            r.predicate,
            r.object,
          ].some(
            (t) =>
              t &&
              (t.includes(filter.value) || label(t).includes(filter.value)),
          )),
    ) ?? [],
);
const categories: Record<string, string> = {
  definition: "定义",
  attribute: "属性",
  relation: "关系",
  constraint: "约束",
  event: "事件",
  entity: "实体",
  list: "列表",
  number: "数值",
  boolean: "是非",
  date: "日期",
  text: "文本",
  error: "错误",
  warning: "警告",
  info: "信息",
  answered: "已回答",
  unanswered: "未回答",
  missing_evidence: "缺少证据",
  no_plan: "未配置查询方案",
  invalid_graph: "图谱未通过验证",
  explicit_match: "存在匹配断言",
  no_explicit_match: "缺少匹配断言",
  unmapped_pattern: "查询未关联问题",
  expected_class: "需要类",
  expected_instance: "需要实例",
  expected_property: "需要属性",
  cq: "能力问题",
  unverified: "未验证",
};
function finding(message: string) {
  try {
    const m = JSON.parse(message);
    return (
      [
        categories[m.status] ?? m.status,
        categories[m.code] ?? m.code,
        categories[m.reason] ?? m.reason,
      ]
        .filter(Boolean)
        .join(" · ") || message
    );
  } catch {
    return message;
  }
}
function answers(message: string): string[] {
  try {
    const result = JSON.parse(message);
    if (result.status !== "answered" || !Array.isArray(result.answers))
      return [];
    return result.answers.map(([s, p, o]: string[]) =>
      [label(s), p === "skos:definition" ? "定义" : label(p), label(o)].join(
        " · ",
      ),
    );
  } catch {
    return [];
  }
}
async function download(name: string) {
  const res = await fetch(url + "/files/" + encodeURIComponent(name));
  if (!res.ok) {
    error.value =
      (await res.json().catch(() => null))?.detail || "下载复验未通过";
    report.value = undefined;
    return;
  }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await res.blob());
  a.download = props.build.build_id.slice(0, 12) + "-" + name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
</script>
<template>
  <section>
    <p v-if="error" role="alert" class="block">{{ error }}</p>
    <el-tabs
      v-model="tab"
      @tab-change="
        filter = '';
        center = '';
      "
      ><el-tab-pane
        v-for="(title, k) in tabs"
        :key="k"
        :name="k"
        :label="title"
    /></el-tabs>
    <template v-if="report">
      <section
        v-if="report.reports.queries"
        style="padding: 12px 16px; background: #eef7f7; border-radius: 8px"
      >
        <strong>矿用炮孔钻机 · 原构建 V6</strong>　
        <span v-for="o in report.outputs.slice(0, 4)" :key="o.stage"
          >{{ o.items.length }} {{ counts[o.stage] }}　</span
        >
        {{ report.reports.triples }} 三元组 ·
        {{ report.reports.queries_executed }} /
        {{ report.reports.queries.length }} 查询命中
        <details style="margin-top: 8px">
          <summary style="cursor: pointer">逐题查询、答案与原文证据</summary>
          <details
            v-for="(q, i) in report.reports.queries"
            :key="q.query.cq_id"
            style="margin: 12px 0"
          >
            <summary style="cursor: pointer">
              {{ i + 1 }}. {{ q.question }}
            </summary>
            <p>{{ q.answer }}</p>
            <small>{{ q.selection }}</small>
            <pre style="white-space: pre-wrap; overflow-wrap: anywhere">{{
              JSON.stringify([q.query, q.answers], null, 2)
            }}</pre>
            <el-button
              @click="show(q.question, report.outputs[1].items[i].evidence)"
              >查看原文证据</el-button
            >
          </details>
        </details>
      </section>
      <p
        v-if="tab === 'validation' || tab === 'export' || tab === 'cq'"
        :class="report.reports.validation === 'passed' ? 'pass' : 'block'"
      >
        {{
          report.reports.validation === "passed"
            ? "验证通过"
            : report.reports.validation === "failed"
              ? "验证未通过，已阻断导出"
              : "图谱可回答性未验证，已阻断导出"
        }}
        · 实际查询 {{ report.reports.queries_executed }} 条
      </p>
      <GraphStudio
        v-if="active && (tab === 'tree' || tab === 'tbox' || tab === 'abox')"
        :key="tab"
        :mode="tab"
        :report="report"
        :label="label"
        @trace="show"
      />
      <template v-if="tab === 'search'">
        <p v-if="!retrieval">本地检索处理器尚未安装。</p>
        <p v-else-if="build.request.target === 'terms'">
          独立术语任务不提供 CQ 检索。请发起能力问题构建。
        </p>
        <template v-else>
          <form @submit.prevent="search">
            <el-input
              maxlength="100"
              v-model="query"
              clearable
              placeholder="输入关键词，在当前构建的双放行单元内检索"
            /><el-button
              native-type="submit"
              type="primary"
              :disabled="!query.trim()"
              :loading="loading"
              >本地检索</el-button
            >
          </form>
          <p v-if="hits">
            已核验 {{ hits.chunks }} 个文本块 · 命中 {{ hits.hits.length }} 个
          </p>
          <button
            v-for="(hit, i) in hits?.hits"
            :key="i"
            class="entry"
            @click="show('检索命中 ' + (i + 1), hit.evidence)"
          >
            <small
              >相关度 {{ hit.score.toFixed(3) }}　·　查看
              {{ hit.evidence.length }} 个单元的原文定位 ›</small
            >{{ hit.text }}
          </button>
        </template></template
      >
      <p v-else-if="!active">
        尚无{{ tabs[tab] }}结果。当前构建目标为{{
          names[build.request.target]
        }}，已完成 {{ build.completed.length }} 个阶段。
      </p>
      <template v-else-if="tab === 'tree'">
        <p>概念列表 · 多父级仅展示首次遍历路径，点击查看来源。</p>
        <button
          class="entry"
          v-for="n in tree"
          :key="n.row.id"
          :style="{ paddingLeft: 12 + n.depth * 24 + 'px' }"
          @click="node(n.row.subject, n.row)"
        >
          {{ n.depth ? "└ " : "◇ " }}{{ label(n.row.subject) }}
        </button>
      </template>
      <template v-else>
        <el-input
          v-if="active.items.length > 5"
          v-model="filter"
          placeholder="筛选当前结果"
          clearable
        />
        <template v-if="tab === 'validation'">
          <p>{{ active.checks?.join("　") }}</p>
          <el-button @click="show('验证依据', active.evidence ?? [])"
            >验证依据</el-button
          ></template
        >
        <p v-if="tab === 'cq' && report.reports.draft_calls">
          生成草稿时的模型尝试 · {{ report.reports.draft_calls.join(" → ") }}
        </p>
        <p v-if="tab === 'export' && report.reports.blocked" class="block">
          {{ report.reports.blocked }}
        </p>
        <p v-if="tab === 'tbox' || tab === 'abox'">
          {{ tab === "tbox" ? "类、属性与约束" : "实例与事实断言" }} ·
          点击节点或关系查看证据
          <el-select
            v-model="center"
            filterable
            clearable
            placeholder="聚焦节点及其相邻关系"
            style="width: min(340px, 100%)"
          >
            <el-option
              v-for="id in subjects"
              :key="id"
              :label="label(id)"
              :value="id"
            />
          </el-select>
        </p>
        <p v-if="!rows.length && active.items.length">没有匹配的结果。</p>
        <div v-for="r in rows" :key="r.id" class="result">
          <div class="edge" v-if="tab === 'tbox' || tab === 'abox'">
            <button :title="r.subject" @click="node(r.subject, r)">
              {{ label(r.subject) }}
            </button>
            <button
              class="arrow"
              :title="r.predicate"
              @click="show(label(r.predicate), r.evidence)"
            >
              {{ label(r.predicate) }} →
            </button>
            <button :title="r.object" @click="node(r.object, r)">
              {{ label(r.object) }}
            </button>
          </div>
          <template v-else>
            <div v-if="tab === 'terms'">
              <b>{{ r.label }}</b>　{{
                report.reports.terms?.items.find((i) => i.id === r.id)
                  ?.category
              }}　{{ r.aliases.join(" / ") }}
              <p>{{ r.definition }}</p>
            </div>
            <div v-if="tab === 'cq'">
              <b>{{ r.question }}</b>
              <p v-for="detail in report.reports.cq?.[r.id]">
                {{ categories[detail.category] }} ·
                {{ categories[detail.answer_type] }} · 原文锚点「{{
                  detail.anchor
                }}」
              </p>
              <p v-if="report.reports.diagnostic?.[r.id]">
                原文定位 {{ report.reports.diagnostic[r.id].source_count }} 处 ·
                {{
                  report.reports.diagnostic[r.id].status === "missing_evidence"
                    ? "证据缺失"
                    : "尚无图谱，问题可回答性未验证"
                }}
              </p>
              <small v-if="r.term_ids.length"
                >关联术语 ·
                {{
                  r.term_ids
                    .map(
                      (id) =>
                        output("terms")?.items.find((t) => t.id === id)
                          ?.label ?? id,
                    )
                    .join("、")
                }}</small
              >
            </div>
            <div v-if="tab === 'validation'">
              <b :class="r.severity === 'error' ? 'block' : ''"
                >{{ categories[r.severity] }} · {{ finding(r.message) }}</b
              >
              <p v-if="output('cq')?.items.some((q) => q.id === r.target)">
                {{
                  output("cq")?.items.find((q) => q.id === r.target)?.question
                }}
              </p>
              <p v-for="answer in answers(r.message)" :key="answer">
                {{ answer }}
              </p>
              <details>
                <summary>检查详情</summary>
                {{ r.target }} · {{ r.message }}
              </details>
            </div>
            <div v-if="tab === 'export'">
              <el-button
                :disabled="!!report.reports.blocked"
                @click="download(r.id)"
                >下载 {{ r.id }}</el-button
              >　{{ r.size }} 字节 · SHA-256 {{ r.sha256 }}
            </div>
            <el-button link type="primary" @click="show(tabs[tab], r.evidence)"
              >来源 {{ r.evidence.length }} ›</el-button
            >
          </template>
        </div>
      </template>
    </template>
    <el-drawer v-model="visible" title="证据追溯" size="min(540px,95vw)">
      <b>{{ caption }}</b>
      <p>显示引用单元的全部原文框。点击页码，在新窗口核对 PDF。</p>
      <div v-for="m in sources" :key="citeKey(m)" class="source">
        <small
          >{{ m.release.document_sha256.slice(0, 10) }} · v{{
            m.release.version
          }}
          · {{ m.unit.section_path.join(" / ") }}</small
        >
        <p>{{ m.unit.text }}</p>
        <router-link
          v-for="s in m.unit.sources"
          :key="s.block"
          target="_blank"
          rel="noopener"
          :to="{
            path: '/review/' + m.release.document_sha256,
            query: {
              page: s.physical_page,
              block: s.block,
              result: m.release.result_sha256,
              version: m.release.version,
            },
          }"
          >第 {{ s.physical_page }} 页
          {{ s.printed ? "（印刷页 " + s.printed + "）" : "" }} · 框
          {{ s.evidence.bbox.map((n) => n.toFixed(3)).join(", ") }}
          ↗</router-link
        >
      </div></el-drawer
    >
  </section>
</template>
<style scoped>
form,
.result,
.edge {
  display: flex;
  align-items: center;
  gap: 12px;
}
.result,
.source {
  justify-content: space-between;
  padding: 13px 0;
  line-height: 1.75;
  overflow-wrap: anywhere;
  border-bottom: 1px solid #e5eaf2;
}
.edge {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  width: 100%;
}
.edge button {
  border: 1px solid #b9d3f7;
  padding: 12px;
  background: #edf5ff;
  color: #225491;
  border-radius: 8px;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.edge .arrow {
  border: 0;
  border-bottom: 2px solid #849fc6;
  background: white;
  border-radius: 0;
}
.edge button:last-child {
  background: #ecfafa;
  color: #08756e;
  border-color: #abdbd6;
}
.source a {
  display: block;
  margin-top: 12px;
}
.source small,
p {
  color: #60728c;
}
.entry {
  margin: 8px 0;
}
</style>
