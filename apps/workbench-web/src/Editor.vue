<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  gates,
  reviews,
  type API,
  type EditorProps,
  type EditorEvents,
} from "./contract";
import {
  changes,
  display,
  labels,
  merge,
  type Block,
  type Draft,
} from "./editor/draft";
import { hasWaiver } from "./ontology/model";
import { quality } from "./workbench";
import Reader from "./editor/Reader.vue";
import TablePreview from "./editor/TablePreview.vue";

const props = defineProps<EditorProps>();
const emit = defineEmits<EditorEvents>();
const tab = ref<"preview" | "blocks" | "issues" | "review">("preview");
const list = ref<HTMLElement>();
const actor = ref("");
const reason = ref("");
const drafts = ref(new Map<string, Draft>());
const pending = computed(() =>
  Array.from(drafts.value.values()).filter((d) => changes(d).length),
);
const dirty = computed(() => pending.value.length > 0);
watch(dirty, (value) => emit("dirty", value), { flush: "sync" });

const blocks = computed(() => new Map(props.page.blocks.map((b) => [b.id, b])));
const selectedBlock = computed(() => blocks.value.get(props.selected ?? ""));
const stale = computed(() => props.doc.gate_version !== props.doc.version);
const inconsistent = computed(() => props.page.version !== props.doc.version);
const locked = computed(() => props.readonly || inconsistent.value);
const conflicted = computed(() =>
  pending.value.some(
    (d) => d.version !== props.page.version || !blocks.value.has(d.base.id),
  ),
);
const types = [
  "text",
  "paragraph_title",
  "doc_title",
  "table",
  "image",
  "chart",
  "equation",
  "header",
  "footer",
  "page_number",
  "page_footnote",
  "ref_text",
  "index",
  "aside_text",
];
const purposes = { terms: "术语", rag: "RAG", cq: "CQ" } as const;
type PurposeKey = keyof typeof purposes;
const purposeKeys: PurposeKey[] = ["terms", "rag", "cq"];
const waiverActive = computed(() => hasWaiver(props.doc));
const needsWaiver = computed(
  () =>
    props.doc.quality === "FAILED" ||
    purposeKeys.some((k) => props.doc.gate[k].decision !== "pass"),
);
const waiverCandidateItems = computed(() => {
  const list: string[] = [];
  for (const issue of props.issues) {
    if (issue.severity === "FAILED") {
      list.push(`${issue.code}: ${issue.message}`.slice(0, 200));
    }
  }
  for (const k of purposeKeys) {
    const g = props.doc.gate[k];
    if (g.decision !== "pass") {
      const reasons = g.reasons.filter((r) => r !== "no_ready_units");
      if (reasons.length) {
        list.push(
          `M7 ${purposes[k]}(${gates[g.decision]}): ${reasons.join(", ")}`.slice(
            0,
            200,
          ),
        );
      }
    }
  }
  return Array.from(new Set(list));
});
const waiverItems = ref<string[]>([]);
const waiverPurposes = ref<PurposeKey[]>([]);
const waiverConfirmed = ref(false);
watch(
  () => [props.doc.id, props.doc.result_sha256, props.doc.gate_version, props.issues.length],
  () => {
    waiverItems.value = [...waiverCandidateItems.value];
    waiverPurposes.value = purposeKeys.filter(
      (k) =>
        props.doc.gate[k].scope.length > 0 &&
        (props.doc.quality === "FAILED" ||
          props.doc.gate[k].decision !== "pass"),
    );
    waiverConfirmed.value = false;
  },
  { immediate: true },
);
const canWaive = computed(
  () =>
    !disabled.value &&
    !dirty.value &&
    !stale.value &&
    (props.doc.review === "in_review" || props.doc.review === "approved") &&
    waiverItems.value.length > 0 &&
    waiverPurposes.value.length > 0 &&
    waiverConfirmed.value,
);
function submitWaiver() {
  if (!canWaive.value) return;
  emit("waiver", {
    result_sha256: props.doc.result_sha256,
    base_version: props.page.version,
    actor: actor.value.trim(),
    reason: reason.value.trim(),
    items: [...waiverItems.value],
    purposes: [...waiverPurposes.value],
    confirmed: true,
  });
}
function submitRevokeWaiver() {
  if (disabled.value || dirty.value || !waiverActive.value) return;
  emit("revokeWaiver", {
    result_sha256: props.doc.result_sha256,
    base_version: props.page.version,
    actor: actor.value.trim(),
    reason: reason.value.trim(),
    revoke: true,
  });
}

function local(b: Block) {
  return drafts.value.get(b.id)?.value ?? b;
}
function edit(b: Block, fields: Partial<Pick<Block, keyof typeof labels>>) {
  if (locked.value || b.source !== "mineru") return;
  const draft = drafts.value.get(b.id) ?? {
    base: { ...b },
    version: props.page.version,
    value: { ...b },
  };
  Object.assign(draft.value, fields);
  if (changes(draft).length) drafts.value.set(b.id, draft);
  else drafts.value.delete(b.id);
}
function rebase(d: Draft) {
  const b = blocks.value.get(d.base.id);
  if (!b || locked.value) return;
  const merged = merge(d, b, props.page.version);
  if (changes(merged).length) drafts.value.set(b.id, merged);
  else drafts.value.delete(b.id);
}
async function copyDrafts() {
  const snapshot = {
    document_id: props.doc.id,
    result_sha256: props.doc.result_sha256,
    actor: actor.value,
    reason: reason.value,
    blocks: pending.value.map((d) => ({
      block_id: d.base.id,
      base_version: d.version,
      changes: changes(d).map(({ field, value }) => ({
        field,
        before: d.base[field] ?? null,
        value,
      })),
    })),
  };
  try {
    await navigator.clipboard.writeText(JSON.stringify(snapshot, null, 2));
    ElMessage.info("已复制本地差异，尚未提交");
  } catch {
    ElMessage.warning("剪贴板不可用，请在修订与审核中手动复制差异");
  }
}
// A command event is only an intent. Reconcile against a refreshed page,
// never discard on submit, on readonly changes, or on a failed request.
watch(
  () => [props.doc.id, props.doc.result_sha256],
  (_, old) => {
    if (
      old &&
      (old[0] !== props.doc.id || old[1] !== props.doc.result_sha256)
    ) {
      drafts.value.clear();
      reason.value = "";
      tab.value = "blocks";
    }
  },
);
watch(
  () => [props.page, props.doc.version, props.page.version],
  () => {
    if (inconsistent.value) return;
    for (const d of pending.value) {
      const b = blocks.value.get(d.base.id);
      if (
        b &&
        props.page.version > d.version &&
        !changes(merge(d, b, props.page.version)).length
      )
        drafts.value.delete(b.id);
    }
  },
);
// Workspace confirms discarding drafts before it publishes a different page.
watch(
  () => props.page.physical_page,
  () => {
    drafts.value.clear();
    if (tab.value === "review") tab.value = "preview";
  },
);
async function reveal() {
  if (!props.selected) return;
  if (tab.value === "preview" && selectedBlock.value?.source === "mineru")
    return;
  tab.value = "blocks";
  await nextTick();
  list.value
    ?.querySelector(".entry.chosen")
    ?.scrollIntoView({ block: "start" });
}
watch([() => props.selected, () => props.page.physical_page], reveal, {
  immediate: true,
  flush: "post",
});
function select(page: number, blockId: string | null) {
  emit("select", { page, blockId });
  if (page === props.page.physical_page && blockId === props.selected) reveal();
}
const related = computed(() => {
  const byBlock = new Map<string, API["Issue"][]>();
  for (const issue of props.issues) {
    for (const id of new Set(issue.locations.map((l) => l.block_id))) {
      if (!id) continue;
      const items = byBlock.get(id) ?? [];
      items.push(issue);
      byBlock.set(id, items);
    }
  }
  return byBlock;
});
const failuresOnly = ref(false);
const visibleIssues = computed(() =>
  props.issues.filter((i) => !failuresOnly.value || i.severity === "FAILED"),
);
const invalid = computed(() =>
  pending.value.some(
    (d) =>
      !d.value.type.trim() ||
      d.value.type.length > 256 ||
      (d.value.level != null && !Number.isSafeInteger(d.value.level)),
  ),
);
const disabled = computed(
  () =>
    locked.value ||
    conflicted.value ||
    invalid.value ||
    !actor.value.trim() ||
    !reason.value.trim(),
);
function submit(action: "save" | "recompute" | API["Transition"]["review"]) {
  if (disabled.value) return;
  const command = {
    result_sha256: props.doc.result_sha256,
    base_version: props.page.version,
    actor: actor.value.trim(),
    reason: reason.value.trim(),
  };
  if (action === "save") {
    if (dirty.value)
      emit("save", { ...command, edits: pending.value.flatMap(changes) });
  } else if (!dirty.value) {
    if (action === "recompute") emit("recompute", command);
    else if (action !== "approved" || !stale.value)
      emit("review", { ...command, review: action });
  }
}
</script>
<template>
  <section class="editor">
    <div class="toolbar">
      <button
        v-for="(title, key) in {
          preview: '解析预览',
          blocks: '解析块 · ' + page.blocks.length,
          issues: 'M7 问题 · ' + issues.length,
          review: '修订与审核',
        }"
        :key="key"
        :aria-pressed="tab === key"
        @click="
          tab = key;
          if (key === 'blocks') reveal();
        "
      >
        {{ title }}
      </button>
    </div>
    <div class="status">
      <span>{{ reviews[doc.review] }} · v{{ doc.version }}</span>
      <span v-if="readonly">只读 · 暂不可提交</span>
      <span v-if="stale" class="review">M7 v{{ doc.gate_version }} 已过期</span>
    </div>
    <div v-if="inconsistent || conflicted" role="alert" class="block">
      版本不一致，已暂停提交。请核对最新页面与本地差异后合并。
    </div>

    <Reader
      v-show="tab === 'preview'"
      :active="tab === 'preview'"
      :busy="busy"
      :doc="doc"
      :page="page.physical_page"
      :selected="selected"
      :drafts="drafts"
      @select="emit('select', $event)"
    />
    <div v-show="tab === 'blocks'" ref="list" class="scroll">
      <p v-if="!page.blocks.length">本页没有解析块</p>
      <p v-if="selected && !selectedBlock">本页未找到对应证据块</p>
      <div v-for="(b, index) in page.blocks" :key="b.id" class="row">
        <button
          class="entry"
          :class="{ chosen: b.id === selected }"
          @click="select(page.physical_page, b.id)"
        >
          <small>
            {{ index + 1 }} ·
            {{ b.source === "mineru" ? "MinerU" : "Docling · 只读" }}　{{
              local(b).type
            }}
            <span v-if="local(b).excluded" class="block">已剔除</span>
            <span v-if="drafts.has(b.id)" class="review">未保存</span>
            <span v-if="related.has(b.id)" class="review"
              >M7 × {{ related.get(b.id)?.length }}</span
            >
          </small>
          <span v-if="selected !== b.id" class="excerpt">{{
            local(b).content || "（无文本）"
          }}</span>
        </button>
        <div v-if="selected === b.id" class="detail">
          <small
            >{{ b.path }}
            <template v-if="b.middle_path"
              >· 原始证据 {{ b.middle_path }}</template
            ></small
          >
          <div
            v-for="issue in related.get(b.id)"
            :key="issue.id"
            :class="issue.severity === 'FAILED' ? 'block' : 'review'"
          >
            {{ issue.code }} · {{ issue.message }}
          </div>
          <template v-if="b.source === 'mineru'">
            <div class="line">
              <el-select
                aria-label="块类型"
                filterable
                allow-create
                default-first-option
                :model-value="local(b).type"
                :disabled="locked"
                @update:model-value="edit(b, { type: $event.trim() })"
              >
                <el-option v-for="kind in types" :key="kind" :value="kind" />
              </el-select>
              <label
                >层级
                <input
                  type="number"
                  :value="local(b).level"
                  :disabled="locked"
                  @input="
                    edit(b, {
                      level:
                        ($event.target as HTMLInputElement).value === ''
                          ? null
                          : ($event.target as HTMLInputElement).valueAsNumber,
                    })
                  "
              /></label>
              <el-button
                :disabled="locked"
                :type="local(b).excluded ? 'primary' : 'danger'"
                plain
                @click="edit(b, { excluded: !local(b).excluded })"
                >{{ local(b).excluded ? "恢复" : "剔除" }}</el-button
              >
            </div>
            <label
              >{{ local(b).type === "table" ? "表格源码" : "正文 · Markdown" }}
              <textarea
                :value="local(b).content"
                :readonly="locked"
                spellcheck="false"
                @input="
                  edit(b, {
                    content: ($event.target as HTMLTextAreaElement).value,
                  })
                "
              />
            </label>
            <TablePreview
              v-if="local(b).type === 'table'"
              :content="local(b).content"
            />
          </template>
          <pre v-else>{{ b.content || "（无文本）" }}</pre>
        </div>
      </div>
    </div>

    <div v-if="tab === 'issues'" class="scroll">
      <el-checkbox v-model="failuresOnly" label="仅看失败" />
      <p v-if="!visibleIssues.length">没有符合条件的问题</p>
      <div v-for="issue in visibleIssues" :key="issue.id" class="card">
        <strong :class="issue.severity === 'FAILED' ? 'block' : 'review'"
          >{{
            issue.severity === "FAILED"
              ? "失败"
              : issue.severity === "WARNING"
                ? "警告"
                : issue.severity
          }}
          · {{ issue.code }}</strong
        >
        <p>{{ issue.message }}</p>
        <small v-if="!issue.locations.length">无定位信息</small>
        <div v-for="(l, k) in issue.locations" :key="k">
          <button
            v-if="l.page_idx != null"
            class="link"
            @click="select(l.page_idx + 1, l.block_id)"
          >
            第 {{ l.page_idx + 1 }} 页 · {{ l.block_id ?? "整页" }}
            {{ l.subpath }}
          </button>
          <small v-else>无页码 · {{ l.block_id }} {{ l.subpath }}</small>
        </div>
      </div>
    </div>

    <div v-if="tab === 'review'" class="scroll">
      <div v-for="d in pending" :key="d.base.id" class="card">
        <div class="line">
          <button class="link" @click="select(page.physical_page, d.base.id)">
            {{ d.base.id }}
          </button>
          <el-popconfirm
            title="放弃该块的全部改动？"
            @confirm="drafts.delete(d.base.id)"
          >
            <template #reference
              ><el-button link type="danger" :disabled="readonly"
                >放弃该块</el-button
              ></template
            >
          </el-popconfirm>
        </div>
        <div v-for="e in changes(d)" :key="e.field">
          <strong>{{ labels[e.field] }}</strong>
          <small> · 原值 v{{ d.version }}</small>
          <pre class="before">{{ display(d.base[e.field]) }}</pre>
          <template v-if="d.version !== page.version && blocks.has(e.block_id)">
            <small>当前值 v{{ page.version }}</small>
            <pre>{{ display(blocks.get(e.block_id)?.[e.field]) }}</pre>
          </template>
          <small>本地草稿</small>
          <pre class="after">{{ display(e.value) }}</pre>
        </div>
        <el-button
          v-if="d.version !== page.version"
          :disabled="locked || !blocks.has(d.base.id)"
          @click="rebase(d)"
          >以草稿覆盖上述字段，保留其他新值</el-button
        >
      </div>
      <p v-if="invalid" class="block">
        类型须为 1 至 256 个字符，层级须为整数或留空。
      </p>
      <label
        >操作人<el-input
          v-model="actor"
          maxlength="256"
          :disabled="locked"
          placeholder="填写姓名"
      /></label>
      <label
        >操作原因<el-input
          v-model="reason"
          type="textarea"
          maxlength="256"
          show-word-limit
          :disabled="locked"
          placeholder="填写修订、审核或重算理由"
      /></label>
      <p v-if="dirty">保存后需重新计算 M5～M7，方可通过审核。</p>
      <el-button
        type="primary"
        :disabled="disabled || !dirty"
        @click="submit('save')"
        >保存草稿 · {{ pending.length }} 块</el-button
      >
      <el-button :disabled="disabled || dirty" @click="submit('recompute')"
        >重算 M5～M7</el-button
      >
      <div class="card">
        <strong
          >M7 用途决策 · v{{ doc.gate_version
          }}{{ stale ? "（已过期）" : "" }} · 机器结论
          {{ stale ? "待重算" : quality[doc.quality] }}</strong
        >
        <p>
          <span
            v-for="(name, key) in purposes"
            :key="key"
            :class="stale ? 'review' : doc.gate[key].decision"
            >{{ name }}
            {{ stale ? "待重算" : gates[doc.gate[key].decision] }}　</span
          >
        </p>
        <p>
          以上为机器质检结果。人工审核 · {{ reviews[doc.review] }}　v{{
            doc.version
          }}
        </p>
        <p v-if="!readonly && !dirty && doc.review !== 'approved'">
          <template v-if="doc.review === 'in_review'">
            核实内容后填写操作人和操作原因，选择“审核通过”并确认，或退回修订。
          </template>
          <template v-else>
            填写操作人和操作原因后点击“开始审核”。进入审核中后，仍需提交审核决定。
          </template>
        </p>
        <template v-if="doc.review === 'in_review'">
          <el-popconfirm
            title="确认通过人工审核？"
            @confirm="submit('approved')"
            ><template #reference
              ><el-button type="primary" :disabled="disabled || dirty || stale"
                >审核通过</el-button
              ></template
            ></el-popconfirm
          >
          <el-button
            type="danger"
            plain
            :disabled="disabled || dirty"
            @click="submit('changes_requested')"
            >退回修订</el-button
          >
        </template>
        <el-button
          v-else
          :disabled="disabled || dirty"
          @click="submit('in_review')"
          >{{ doc.review === "approved" ? "重新打开" : "开始审核" }}</el-button
        >
      </div>
      <div v-if="waiverActive || needsWaiver" class="card waiver-card">
        <div class="line">
          <strong>人工豁免放行（带审计）</strong>
          <el-tag v-if="waiverActive" type="warning" size="small"
            >人工豁免放行已生效</el-tag
          >
        </div>
        <template v-if="waiverActive && doc.waiver">
          <p class="waiver-meta">
            保留原始 M7 机器质检结论（{{ quality[doc.quality] }}），仅放行非排除的就绪语义单元。
          </p>
          <p>
            <b>操作人：</b>{{ doc.waiver.actor }}　<b>时间：</b
            >{{ new Date(doc.waiver.at).toLocaleString("zh-CN", { hour12: false }) }}
          </p>
          <p>
            <b>绑定版本：</b>v{{ doc.waiver.version }} / M7 v{{
              doc.waiver.gate_version
            }}
            / {{ doc.waiver.result_sha256.slice(0, 12) }}
          </p>
          <p><b>豁免理由：</b>{{ doc.waiver.reason }}</p>
          <p>
            <b>豁免放行用途：</b>
            <span v-for="p in doc.waiver.purposes" :key="p">
              {{ purposes[p] }}（{{ doc.waiver.released[p]?.length ?? 0 }} 个单元）　
            </span>
          </p>
          <div>
            <b>已核实豁免项：</b>
            <ul class="waiver-list">
              <li v-for="item in doc.waiver.items" :key="item">{{ item }}</li>
            </ul>
          </div>
          <el-popconfirm
            title="确认撤销当前人工豁免？撤销后将恢复严格 M7 阻断。"
            @confirm="submitRevokeWaiver"
          >
            <template #reference>
              <el-button
                type="danger"
                plain
                :disabled="disabled || dirty"
                >撤销豁免</el-button
              >
            </template>
          </el-popconfirm>
        </template>
        <template v-else>
          <p class="waiver-meta">
            如经人工核实具体 M7 失败项/阻断项不影响非排除语义单元使用，可填写上方操作人与必填理由并勾选确认豁免放行。原始 M7 机器质检结果将完整保留；后续保存修订、重算 M5–M7 或重新解析切换版本后，旧豁免自动失效。
          </p>
          <div v-if="waiverCandidateItems.length" class="waiver-section">
            <small>1. 勾选已逐项核实的 M7 失败/阻断项</small>
            <el-checkbox-group v-model="waiverItems" :disabled="locked || stale">
              <div v-for="item in waiverCandidateItems" :key="item">
                <el-checkbox :value="item" :label="item" />
              </div>
            </el-checkbox-group>
          </div>
          <div class="waiver-section">
            <small>2. 选择豁免放行用途（仅放行非排除就绪单元）</small>
            <el-checkbox-group v-model="waiverPurposes" :disabled="locked || stale">
              <el-checkbox
                v-for="k in purposeKeys"
                :key="k"
                :value="k"
                :disabled="
                  !doc.gate[k].scope.length ||
                  (doc.quality !== 'FAILED' && doc.gate[k].decision === 'pass')
                "
                >{{ purposes[k] }}（作用域 {{ doc.gate[k].scope.length }} 单元{{
                  !doc.gate[k].scope.length
                    ? " · 无可用单元"
                    : doc.quality !== "FAILED" && doc.gate[k].decision === "pass"
                      ? " · M7 已放行"
                      : ""
                }}）</el-checkbox
              >
            </el-checkbox-group>
          </div>
          <div class="waiver-section">
            <el-checkbox
              v-model="waiverConfirmed"
              :disabled="locked || stale"
              label="我已逐项核实上述 M7 失败/阻断项，确认保留原始机器质检结论并仅放行非排除就绪单元"
            />
          </div>
          <p
            v-if="doc.review !== 'in_review' && doc.review !== 'approved'"
            class="review"
          >
            请先点击上方“开始审核”后再执行人工豁免放行。
          </p>
          <el-popconfirm
            title="确认记录人工豁免放行？该操作将写入不可变审计事件链。"
            @confirm="submitWaiver"
          >
            <template #reference>
              <el-button type="warning" :disabled="!canWaive"
                >确认豁免放行</el-button
              >
            </template>
          </el-popconfirm>
        </template>
      </div>
    </div>
    <div v-if="dirty" class="foot">
      <span class="review">本页 {{ pending.length }} 块未保存</span>
      <el-button size="small" @click="copyDrafts">复制草稿</el-button>
      <el-button
        v-if="tab !== 'review'"
        type="primary"
        size="small"
        @click="tab = 'review'"
        >对比与保存</el-button
      >
    </div>
  </section>
</template>
<style scoped>
.editor {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.toolbar,
.line,
.status,
.foot {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.toolbar {
  border-bottom: 1px solid #dae3ef;
  gap: 0;
}
.toolbar button,
.link {
  color: #496181;
  background: none;
  border: none;
  font: inherit;
  cursor: pointer;
  padding: 6px 8px;
}
.toolbar button[aria-pressed="true"] {
  color: #215bea;
  box-shadow: inset 0 -3px #2864ff;
  font-weight: bold;
}
.status {
  font-size: 13px;
  color: #566b86;
}
.scroll {
  flex: 1;
  min-height: 130px;
  overflow: auto;
  padding: 3px;
  scroll-padding-top: 3px;
}
.row {
  margin-bottom: 6px;
}
button.entry {
  display: block;
  width: 100%;
  text-align: left;
  border-radius: 4px;
  background: white;
  border: 1px solid #dfe7f2;
  padding: 9px 11px;
  cursor: pointer;
  color: inherit;
  font: inherit;
}
.entry:hover,
.entry.chosen {
  background: #edf4ff;
  outline: 1px solid #2864ff;
}
.entry small {
  color: #2456b8;
  display: block;
}
.entry small span {
  margin-left: 8px;
}
.excerpt {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
}
.detail,
.card {
  border: 1px solid #dae3ef;
  border-radius: 4px;
  padding: 10px;
  margin: 6px 0 12px;
}
.detail {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 9px;
}
.line .el-select {
  flex: 1;
  min-width: 115px;
}
input,
textarea {
  padding: 6px;
  color: inherit;
  border: 1px solid #becce0;
  border-radius: 4px;
  font: inherit;
}
input {
  width: 58px;
}
textarea {
  display: block;
  width: 100%;
  min-height: 155px;
  resize: vertical;
  margin-top: 4px;
}
textarea:read-only {
  background: #f6f8fc;
}
.scroll > label {
  display: block;
  margin: 8px 0;
}
.link {
  color: #205ce5;
  padding: 3px 0;
  text-align: left;
  overflow-wrap: anywhere;
}
.link:hover {
  text-decoration: underline;
}
pre {
  margin: 3px 0 8px;
  background: #f5f8fe;
  white-space: pre-wrap;
  font: inherit;
  padding: 6px;
  max-height: 290px;
  overflow: auto;
}
.before {
  background: #fff1ef;
}
.after {
  background: #e8faf2;
}
.foot {
  justify-content: space-between;
  border-top: 1px solid #dae3ef;
  padding-top: 9px;
}
.waiver-card {
  background: #fffdf7;
  border-color: #f0d7a7;
}
.waiver-meta {
  font-size: 13px;
  color: #6b5324;
  margin: 6px 0;
}
.waiver-section {
  margin: 8px 0;
}
.waiver-section small {
  display: block;
  color: #566b86;
  margin-bottom: 4px;
}
.waiver-list {
  margin: 4px 0 10px;
  padding-left: 18px;
  font-size: 13px;
}
</style>
