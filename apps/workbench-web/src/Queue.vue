<script setup lang="ts">
import { defineStore } from "pinia";
import { computed, ref, shallowRef, onMounted, onBeforeUnmount } from "vue";
import {
  Document,
  Reading,
  Collection,
  ChatLineRound,
  Search,
  Refresh,
} from "@element-plus/icons-vue";
import { read, reviews, gates, type API } from "./contract";
import { fresh, purposes, quality, writable } from "./workbench";
import { hasWaiver } from "./ontology/model";
const store = defineStore("queue", {
  state: () => ({ q: "", review: "", page: 1, size: 10 }),
})();
const query = ref(store.q);
type Summary = API["Summary"];
const docs = shallowRef<Summary[]>([]);
const busy = ref(false),
  error = ref(false);
let sequence = 0;
onBeforeUnmount(() => sequence++);
// No aggregate endpoint in v1. Publish a complete set or no totals at all.
async function refresh(reset = true) {
  if (reset) {
    store.page = 1;
    store.q = query.value.trim();
  }
  const current = ++sequence;
  busy.value = true;
  error.value = false;
  docs.value = [];
  const args = new URLSearchParams({ q: store.q, limit: "100" });
  if (store.review) args.set("review", store.review);
  const rows: Summary[] = [];
  try {
    let total: number | undefined;
    do {
      args.set("offset", String(rows.length));
      const batch = await read<API["Queue"]>("?" + args);
      if (current !== sequence) return;
      total ??= batch.total;
      if (total !== batch.total || (!batch.items.length && rows.length < total))
        throw Error();
      rows.push(...batch.items);
    } while (rows.length < total);
    if (rows.length !== total || new Set(rows.map((d) => d.id)).size !== total)
      throw Error();
    docs.value = rows;
    store.page = Math.min(store.page, Math.ceil(total / store.size) || 1);
  } catch {
    if (current === sequence) error.value = true;
  } finally {
    if (current === sequence) busy.value = false;
  }
}
onMounted(() => refresh(false));
function resetFilters() {
  query.value = store.review = "";
  refresh();
}
const visible = computed(() =>
  docs.value.slice((store.page - 1) * store.size, store.page * store.size),
);
const valid = computed(() => docs.value.filter(fresh));
const metrics = computed(() =>
  (Object.keys(purposes) as (keyof API["Gate"])[]).map((key) => {
    const counts = { pass: 0, review: 0, block: 0 };
    for (const d of valid.value) counts[d.gate[key].decision]++;
    return { key, counts };
  }),
);
const icons = { terms: Reading, rag: Collection, cq: ChatLineRound };
</script>
<template>
  <div class="overview" v-loading="busy">
    <div v-if="!error && !busy" class="metrics">
      <section class="panel">
        <el-icon><Document /></el-icon>筛选文档<b>{{ docs.length }}</b>
        <footer>
          待审核 {{ docs.filter((d) => d.review === "pending").length }}　异常
          {{ valid.reduce((n, d) => n + d.issue_count, 0) }} 条　过期
          {{ docs.length - valid.length }}
        </footer>
      </section>
      <section class="panel" v-for="{ key, counts } in metrics" :key="key">
        <el-icon><component :is="icons[key]" /></el-icon>M7
        {{ purposes[key] }} 放行<b>{{ counts.pass }}</b>
        <footer>
          <span class="review">待复核 {{ counts.review }}</span
          >　<span class="block">阻断 {{ counts.block }}</span>
        </footer>
      </section>
    </div>
    <section class="panel">
      <h3>文档队列</h3>
      <div class="bar">
        <el-input
          style="width: 280px"
          v-model="query"
          :prefix-icon="Search"
          clearable
          placeholder="搜索 PDF 文件名"
          @keyup.enter="refresh()"
          @clear="refresh()"
        />
        <el-select
          style="width: 160px"
          v-model="store.review"
          clearable
          value-on-clear=""
          placeholder="人工审核状态"
          @change="refresh()"
          ><el-option v-for="(v, k) in reviews" :key="k" :value="k" :label="v"
        /></el-select>
        <el-button type="primary" :icon="Search" @click="refresh()"
          >查询</el-button
        ><el-button :icon="Refresh" @click="resetFilters">重置</el-button>
      </div>
      <el-alert
        v-if="error"
        :closable="false"
        title="队列加载失败，请检查本地服务后重新查询"
        type="error"
      />
      <template v-else>
        <p class="hint">
          指标覆盖全部匹配文档。异常和用途统计仅计有效报告，人工审核不改变 M7
          机器结论。
        </p>
        <el-table :data="visible" empty-text="暂无匹配文档" stripe>
          <el-table-column
            prop="name"
            label="文档名称"
            min-width="210"
            show-overflow-tooltip
          />
          <el-table-column prop="pages" label="页数" width="62" />
          <el-table-column label="人工审核" width="100"
            ><template #default="{ row }"
              ><el-tag :type="row.review === 'approved' ? 'success' : 'info'">{{
                reviews[(row as Summary).review]
              }}</el-tag></template
            ></el-table-column
          >
          <el-table-column label="机器质检" width="136"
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
          <el-table-column label="异常数" width="76"
            ><template #default="{ row }">{{
              fresh(row) ? row.issue_count : "—"
            }}</template></el-table-column
          >
          <el-table-column
            v-for="(name, k) in purposes"
            :key="k"
            :label="'M7 ' + name"
            width="88"
            ><template #default="{ row }"
              ><span v-if="fresh(row)" :class="row.gate[k].decision">{{
                gates[(row as Summary).gate[k].decision]
              }}</span
              ><span v-else>待重算</span></template
            ></el-table-column
          >
          <el-table-column label="操作" width="100" fixed="right"
            ><template #default="{ row }"
              ><router-link
                :to="'/review/' + row.id"
                :aria-label="'进入审核 ' + row.name"
                >{{ writable ? "进入审核" : "查看" }}</router-link
              ></template
            ></el-table-column
          >
        </el-table>
        <el-pagination
          v-if="!busy"
          v-model:current-page="store.page"
          v-model:page-size="store.size"
          :page-sizes="[5, 10, 20, 50]"
          layout="total, sizes, prev, pager, next"
          background
          :total="docs.length"
          @size-change="store.page = 1"
        />
      </template>
    </section>
  </div>
</template>
