<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from "vue";
import { defineStore } from "pinia";
import { useRouter } from "vue-router";
import { Refresh, Search, Upload } from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import "element-plus/es/components/message/style/css";
import { apiRoot, gates, reviews, type API } from "../contract";
import { fresh, purposes, quality, writable } from "../workbench";
import { hasWaiver } from "../ontology/model";
import { asset, assets, reports, message } from "./client";
import { sizeLabel, type TaskResults } from "./batch";
import UploadDrawer from "./UploadDrawer.vue";

type Summary = API["Summary"];
type View = "all" | "quality" | "batch";
const state = defineStore("library", {
  state: () => ({
    view: "all" as View,
    q: "",
    review: "" as Summary["review"] | "",
    page: 1,
    size: 10,
    y: 0,
    batch: null as API["Batch"] | null,
    results: {} as TaskResults,
  }),
})();
const router = useRouter();
const open = ref(false);
const query = ref(state.q);
const busy = ref(false);
const error = ref("");
const docs = ref<API["Asset"][]>([]);
const summaries = ref<Summary[]>([]);
const total = ref(0);
const ids = computed(
  () =>
    new Set(
      state.batch?.items.flatMap((item) =>
        item.document_id ? [item.document_id] : [],
      ),
    ),
);
const qualityView = computed(() => state.view === "quality");
const versions = (documentId: string) => ({
  name: "versions",
  params: { documentId },
});
const tasks = (document_id: string) => ({
  name: "tasks",
  query: { document_id },
});
const disposition = {
  created: "已入库",
  duplicate: "库内已有",
  rejected: "拒收",
};
function result(item: API["BatchItem"]) {
  const task = item.document_id && state.results[item.document_id];
  const status = !task
    ? "未创建任务"
    : task.error
      ? "任务未确认，请查看任务列表 · " + task.error
      : "已创建任务";
  return disposition[item.disposition] + " · " + (item.error || status);
}
function complete(batch: API["Batch"], results: TaskResults) {
  state.batch = batch;
  state.results = results;
  const item = batch.items[0];
  if (batch.items.length === 1 && item?.document_id) {
    const text = result(item);
    ElMessage({
      message: text,
      type: state.results[item.document_id]?.error ? "warning" : "success",
      duration: 5000,
      showClose: true,
    });
    const task = results[item.document_id];
    if (task && !task.error)
      router.push({
        name: "tasks",
        query: { batch_id: batch.id, document_id: item.document_id },
      });
    else router.push(versions(item.document_id));
  } else switchView(ids.value.size ? "batch" : "all");
}
function dismiss() {
  state.batch = null;
  state.results = {};
  if (state.view === "batch") switchView("all");
}
let active: AbortController | undefined;
async function load(restore = false) {
  active?.abort();
  active = new AbortController();
  const { signal } = active;
  busy.value = true;
  error.value = "";
  const limit = state.size,
    offset = (state.page - 1) * limit;
  const args = { q: state.q, offset, limit };
  try {
    if (qualityView.value) {
      const data = await reports(
        { ...args, review: state.review || undefined },
        signal,
      );
      if (signal.aborted) return;
      summaries.value = data.items;
      total.value = data.total;
    } else if (state.view === "batch") {
      // The asset search contract has no batch filter. Fetch only visible IDs.
      const rows = await Promise.all(
        [...ids.value]
          .slice(offset, offset + limit)
          .map((id) => asset(id, signal)),
      );
      if (signal.aborted) return;
      docs.value = rows;
      total.value = ids.value.size;
    } else {
      const data = await assets(args, signal);
      if (signal.aborted) return;
      docs.value = data.items;
      total.value = data.total;
    }
    if (state.page > 1 && offset >= total.value) {
      state.page = Math.max(1, Math.ceil(total.value / limit));
      return load(restore);
    }
  } catch (e) {
    if (!signal.aborted) error.value = message(e);
  } finally {
    if (!signal.aborted) {
      busy.value = false;
      if (restore) {
        await nextTick();
        if (!signal.aborted) window.scrollTo(0, state.y);
      }
    }
  }
}
function search() {
  state.page = 1;
  state.q = query.value.trim();
  load();
}
function reset() {
  query.value = state.review = "";
  search();
}
function switchView(view: View) {
  state.view = view;
  reset();
}
onMounted(() => load(true));
onBeforeUnmount(() => {
  active?.abort();
  state.y = window.scrollY;
});
</script>
<template>
  <div class="overview">
    <section v-if="state.batch" class="panel receipt">
      <div class="heading">
        <strong
          >上传结果 · {{ ids.size }} 份不同文档 /
          {{ state.batch.items.length }} 个文件</strong
        >
        <router-link
          :to="{ name: 'tasks', query: { batch_id: state.batch.id } }"
          >本批任务</router-link
        >
        <el-button text @click="dismiss">收起并取消高亮</el-button>
      </div>
      <div class="items">
        <div
          class="item"
          v-for="item in state.batch.items"
          :key="item.position"
        >
          <router-link
            v-if="item.document_id"
            :to="versions(item.document_id)"
            >{{ item.name }}</router-link><span v-else>{{ item.name }}</span>
          <span
            :class="{
              block:
                item.error ||
                (item.document_id && state.results[item.document_id]?.error),
            }"
            >{{ result(item) }}</span
          >
        </div>
      </div>
    </section>
    <section class="panel">
      <div class="heading">
        <h3>文档库</h3>
        <el-radio-group
          :model-value="state.view"
          @change="switchView($event as View)"
        >
          <el-radio-button value="all">全部文档</el-radio-button>
          <el-radio-button value="quality">质检视图</el-radio-button>
          <el-radio-button v-if="ids.size" value="batch"
            >本次上传</el-radio-button
          >
        </el-radio-group>
        <el-button
          v-if="writable"
          class="right"
          type="primary"
          :icon="Upload"
          @click="open = true"
          >上传 PDF</el-button
        >
        <span v-else class="right hint">只读模式，上传已关闭</span>
      </div>
      <div class="bar">
        <template v-if="state.view !== 'batch'">
          <el-input
            style="width: 280px"
            v-model="query"
            placeholder="搜索 PDF 文件名"
            :prefix-icon="Search"
            clearable
            @clear="search"
            @keyup.enter="search"
          />
          <el-select
            v-if="qualityView"
            style="width: 160px"
            v-model="state.review"
            clearable
            value-on-clear=""
            placeholder="人工审核状态"
            @change="search"
          >
            <el-option
              v-for="(label, key) in reviews"
              :key="key"
              :value="key"
              :label="label"
            />
          </el-select>
          <el-button type="primary" @click="search">查询</el-button>
          <el-button @click="reset">重置</el-button>
        </template>
        <el-button :icon="Refresh" @click="load()">刷新</el-button>
        <span class="hint" v-if="qualityView"
          >仅显示已有审核记录的文档。人工审核不改变机器门禁。</span
        >
        <span v-else-if="state.view === 'batch'" class="hint"
          >仅显示本批入库和复用的文档，按内容合并。</span
        >
      </div>
      <el-alert
        v-if="error"
        type="error"
        :title="'加载失败 · ' + error"
        :closable="false"
      />
      <template v-else>
        <el-table
          v-if="qualityView"
          v-loading="busy"
          :data="summaries"
          row-key="id"
          empty-text="暂无匹配的审核记录"
          :row-class-name="
            ({ row }: { row: Summary }) => (ids.has(row.id) ? 'recent' : '')
          "
        >
          <el-table-column
            label="文档名称"
            min-width="215"
            show-overflow-tooltip
            ><template #default="{ row }"
              ><router-link :to="versions(row.id)">{{
                row.name
              }}</router-link></template
            ></el-table-column
          >
          <el-table-column label="机器质检" width="138"
            ><template #default="{ row }"
              ><span
                :class="{
                  block: row.quality === 'FAILED',
                  review: row.quality === 'WARNING',
                }"
                >{{
                  fresh(row) ? quality[(row as Summary).quality] : "已过期"
                }}</span
              >
              <el-tag
                v-if="hasWaiver(row)"
                type="warning"
                size="small"
                style="margin-left: 4px"
                :title="`${row.waiver?.actor}：${row.waiver?.reason}`"
                >人工豁免</el-tag
              ></template
            ></el-table-column
          >
          <el-table-column label="异常数" width="80"
            ><template #default="{ row }">{{
              fresh(row) ? row.issue_count : "—"
            }}</template></el-table-column
          >
          <el-table-column
            v-for="(label, key) in purposes"
            :key="key"
            :label="'M7 ' + label"
            width="86"
            ><template #default="{ row }">
              <span v-if="fresh(row)" :class="row.gate[key].decision">{{
                gates[(row as Summary).gate[key].decision]
              }}</span><span v-else>待重算</span>
            </template></el-table-column
          >
          <el-table-column label="人工审核" width="98"
            ><template #default="{ row }">{{
              reviews[(row as Summary).review]
            }}</template></el-table-column
          >
          <el-table-column label="操作" fixed="right" width="142"
            ><template #default="{ row }">
              <router-link :to="tasks(row.id)">任务</router-link>　<router-link
                :to="'/review/' + row.id"
                >{{ writable ? "进入审核" : "查看审核" }}</router-link
              >
            </template></el-table-column
          >
        </el-table>
        <el-table
          v-else
          v-loading="busy"
          :data="docs"
          row-key="document_id"
          :empty-text="state.q ? '暂无匹配文档' : '暂无文档'"
          :row-class-name="
            ({ row }: { row: API['Asset'] }) =>
              ids.has(row.document_id) ? 'recent' : ''
          "
        >
          <el-table-column
            label="文档名称"
            min-width="235"
            show-overflow-tooltip
            ><template #default="{ row }"
              ><router-link :to="versions(row.document_id)">{{
                row.name
              }}</router-link></template
            ></el-table-column
          >
          <el-table-column label="来源" width="84"
            ><template #default="{ row }">{{
              row.origin === "trial" ? "试验导入" : "上传"
            }}</template></el-table-column
          >
          <el-table-column label="页数" prop="pages" width="70" />
          <el-table-column label="大小" width="102"
            ><template #default="{ row }">{{
              sizeLabel(row.byte_size)
            }}</template></el-table-column
          >
          <el-table-column label="入库时间" width="180"
            ><template #default="{ row }">{{
              new Date(row.created_at).toLocaleString("zh-CN", {
                hour12: false,
              })
            }}</template></el-table-column
          >
          <el-table-column label="当前结果" width="105"
            ><template #default="{ row }"
              ><el-tag :type="row.active_result_sha256 ? 'success' : 'info'">{{
                row.active_result_sha256 ? "已激活" : "未激活"
              }}</el-tag></template
            ></el-table-column
          >
          <el-table-column label="操作" fixed="right" width="222"
            ><template #default="{ row }">
              <a
                target="_blank"
                rel="noopener"
                :href="apiRoot + '/assets/' + row.document_id + '/pdf'"
                >原件</a
              >　<router-link :to="versions(row.document_id)">版本</router-link
              >　<router-link :to="tasks(row.document_id)">任务</router-link
              >　<router-link
                :to="{ path: '/ontology', query: { doc: row.document_id } }"
                >本体</router-link
              >
            </template></el-table-column
          >
        </el-table>
        <el-pagination
          v-if="!busy && total"
          background
          :total="total"
          :current-page="state.page"
          :page-size="state.size"
          :page-sizes="[5, 10, 20, 50]"
          layout="total, sizes, prev, pager, next"
          @size-change="
            state.size = $event;
            state.page = 1;
            load();
          "
          @current-change="
            state.page = $event;
            load();
          "
        />
      </template>
    </section>
    <UploadDrawer v-if="writable" v-model="open" @complete="complete" />
  </div>
</template>
<style scoped>
.heading,
.item {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.heading h3 {
  margin: 0;
}
.right {
  margin-left: auto;
}
.receipt {
  margin-bottom: 12px;
}
.items {
  max-height: 160px;
  overflow: auto;
}
.item {
  justify-content: space-between;
  padding: 7px 10px;
  background: #f6f9ff;
  margin-bottom: 3px;
  overflow-wrap: anywhere;
}
:deep(.recent) {
  --el-table-tr-bg-color: #eaf3ff;
}
:deep(.recent td:first-child) {
  box-shadow: inset 3px 0 #2864ff;
}
</style>
