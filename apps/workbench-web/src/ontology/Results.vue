<script setup lang="ts">
import GraphStudio from "./GraphStudio.vue";
import { computed, ref, shallowRef, onBeforeUnmount, watch } from "vue";
import {
  api,
  base,
  names,
  tabs,
  revisionKey,
  scopedReport,
  type Revision,
  type ResultTab,
  citeKey,
  type Build,
  type Report,
  type Cite,
  type Stage,
} from "./model";
const props = defineProps<{
  build: Build;
  tab: ResultTab;
  scope: Revision[];
  projected: boolean;
  retrieval: boolean;
}>();
const url = base + "/" + props.build.build_id;
const counts: Record<string, string> = {
  terms: "术语",
  cq: "CQ",
  tbox: "TBox",
  abox: "ABox",
};
const tab = computed(() => props.tab);
const lifetime = new AbortController();
onBeforeUnmount(() => lifetime.abort());
const params = new URLSearchParams();
for (const rev of props.scope) params.append("revision", revisionKey(rev));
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
watch(tab, () => {
  filter.value = "";
  visible.value = false;
  focus.value = [];
});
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
    const result = await api<Report>(
      url + "/report?" + params,
      undefined,
      false,
      lifetime.signal,
    );
    if (!scopedReport(result, props.scope, props.projected))
      throw Error("证据与所选文档版本不一致，已隐藏结果。请刷新版本。");
    report.value = result;
  } catch (e) {
    error.value = (e as Error).message;
  }
}
void load();
async function search() {
  if (loading.value) return;
  if (props.build.experimental_batch) {
    const materials = report.value?.materials ?? [];
    const term = query.value.trim();
    hits.value = {
      chunks: materials.length,
      hits: materials.filter(m => m.unit.text.includes(term))
        .map(m => ({ text: m.unit.text, score: 1, evidence: [m] })),
    };
    return;
  }
  loading.value = true;
  error.value = "";
  hits.value = undefined;
  try {
    const result = await api<NonNullable<(typeof hits)["value"]>>(
      url + "/search?" + params,
      { query: query.value.trim() },
      false,
      lifetime.signal,
    );
    const allowed = new Set(report.value?.materials.map(citeKey));
    if (
      !result.hits.every(
        (h) =>
          h.evidence.length && h.evidence.every((c) => allowed.has(citeKey(c))),
      )
    )
      throw Error("检索证据与当前文档不一致");
    hits.value = result;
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
const active = computed(() =>
  output(tab.value === "tree" ? "tbox" : (tab.value as Stage)),
);
const rows = computed(
  () =>
    active.value?.items.filter(
      (r) =>
        !filter.value ||
        [r.label, r.question, r.message, r.subject, r.predicate, r.object].some(
          (t) =>
            t && (t.includes(filter.value) || label(t).includes(filter.value)),
        ),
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
  if (props.build.experimental_batch || props.projected || report.value?.reports.blocked) return;
  try {
    const res = await fetch(url + "/files/" + encodeURIComponent(name), {
      signal: lifetime.signal,
    });
    if (!res.ok) {
      error.value =
        (await res.json().catch(() => null))?.detail || "下载复验未通过";
      report.value = undefined;
      return;
    }
    const a = document.createElement("a");
    const blob = await res.blob();
    if (lifetime.signal.aborted) return;
    a.href = URL.createObjectURL(blob);
    a.download = props.build.build_id.slice(0, 12) + "-" + name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  } catch (e) {
    if (!lifetime.signal.aborted) error.value = (e as Error).message;
  }
}
</script>
<template>
  <section>
    <p v-if="error" role="alert" class="block">{{ error }}</p>
    <p v-if="!error && !report">正在核验当前版本及证据…</p>
    <template v-if="report">
        <div v-if="build.experimental_batch">35 个实例 · 96 条业务断言 · 185 项关联 · ABox 展示行含类型和名称</div>
      <section
        v-if="report.reports.queries"
        style="padding: 12px 16px; background: #eef7f7; border-radius: 8px"
      >
        <strong
          >{{
            projected ? "单篇证据" : scope.length > 1 ? "联合构建" : "当前文档"
          }}
          · 查询汇总</strong
        >　
        <span v-for="o in report.outputs.slice(0, 4)" :key="o.stage"
          >{{ o.items.length }} {{ counts[o.stage] }}　</span
        >
        {{ report.reports.triples }} 三元组 ·
        {{ report.reports.queries_passed ?? report.reports.queries_executed }} /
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
              <span v-if="q.sparql_rows"> · {{ q.answers[0]?.[0] }} · {{ q.sparql_rows.length }} 行</span>
            </summary>
            <p>{{ q.answer }}</p>
            <small>{{ q.selection }}</small>
            <pre style="white-space: pre-wrap; overflow-wrap: anywhere">{{
              JSON.stringify(q.sparql_rows ? [q.query, q.answers, q.sparql_rows] : [q.query, q.answers], null, 2)
            }}</pre>
            <el-button
              @click="
                show(
                  q.question,
                  output('cq')?.items.find((row) => row.id === q.query.cq_id)
                    ?.evidence ?? [],
                )
              "
              >查看原文证据</el-button
            >
          </details>
        </details>
      </section>
      <p
        v-if="
          !projected &&
          (tab === 'validation' || tab === 'export' || tab === 'cq')
        "
        :class="report.reports.validation === 'passed' ? 'pass' : 'block'"
      >
        {{
          report.reports.validation === "passed"
            ? "验证通过"
            : report.reports.validation === "failed"
              ? "验证未通过，已阻断导出"
              : "图谱可回答性未验证，已阻断导出"
        }}
        · 实际查询 {{ report.reports.queries_attempted ?? report.reports.queries_executed }} 条
      </p>
      <p v-if="projected && (tab === 'validation' || tab === 'export')">
        验证和导出属于整项联合构建，无法拆分。请切换至完整联合范围查看。
      </p>
      <p v-else-if="projected && tab !== 'search' && !active?.items.length">
        当前文档暂无可独立归属的{{ tabs[tab] }}结果。
      </p>
      <GraphStudio
        v-else-if="
          active && (tab === 'tree' || tab === 'tbox' || tab === 'abox')
        "
        :key="tab"
        :mode="tab"
        :catalog="!!build.experimental_batch"
        :report="report"
        :label="label"
        @trace="show"
      />
      <template v-else-if="tab === 'search'">
        <p
          v-if="
            projected &&
            !report.materials.some(
              (m) => m.purposes.includes('cq') && m.purposes.includes('rag'),
            )
          "
        >
          当前文档没有 RAG 与 CQ 双放行单元。
        </p>
        <p v-else-if="!retrieval">本地检索处理器尚未安装。</p>
        <p v-else-if="build.request.target === 'terms'">
          独立术语任务不提供 CQ 检索。请发起能力问题构建。
        </p>
        <template v-else>
          <p v-if="build.experimental_batch">仅在本批 6 个双放行证据单元内按原文子串匹配。</p>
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
              >{{ build.experimental_batch ? "原文匹配" : "相关度 " + hit.score.toFixed(3) }}　·　查看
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
        <p v-if="tab === 'cq' && report.reports.draft_calls?.length">
          生成草稿时的模型尝试 · {{ report.reports.draft_calls.join(" → ") }}
        </p>
        <p v-if="tab === 'export' && report.reports.blocked" class="block">
          {{ report.reports.blocked }}
        </p>
        <p v-if="!rows.length && active.items.length">没有匹配的结果。</p>
        <div v-for="r in rows" :key="r.id" class="result">
          <div v-if="tab === 'terms'">
            <b>{{ r.label }}</b>　{{
              report.reports.terms?.items.find((i) => i.id === r.id)?.category
            }}　{{ r.aliases.join(" / ") }}
            <p>{{ r.definition }}</p>
          </div>
          <div v-if="tab === 'cq'">
            <b><template v-if="build.experimental_batch">{{ report.reports.queries?.find(q => q.query.cq_id === r.id)?.answers[0]?.[0] }} · </template>{{ r.question }}</b>
            <p v-if="build.experimental_batch" class="answer">
              {{ report.reports.queries?.find(q => q.query.cq_id === r.id)?.answer }}
            </p>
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
                      output("terms")?.items.find((t) => t.id === id)?.label ??
                      id,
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
              {{ output("cq")?.items.find((q) => q.id === r.target)?.question }}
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
.result {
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
