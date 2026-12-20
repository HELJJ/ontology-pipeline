<script setup lang="ts">
import { defineStore } from "pinia";
import { ref, onMounted } from "vue";
import { read, reviews, gates, type API } from "./contract";
import { Document, Warning, Reading, Clock } from "@element-plus/icons-vue";
const store = defineStore("queue", { state: () => ({ q: "", review: "" }) })();
const docs = ref<API["Summary"][]>([]);
const error = ref(false),
  busy = ref(false);
let request = 0;
async function refresh() {
  const current = ++request;
  busy.value = true;
  error.value = false;
  try {
    const args = new URLSearchParams({ q: store.q, limit: "100" });
    if (store.review) args.set("review", store.review);
    const data = await read<API["Queue"]>("?" + args);
    if (current === request) docs.value = data.items;
  } catch {
    if (current === request) {
      error.value = true;
      docs.value = [];
    }
  } finally {
    if (current === request) busy.value = false;
  }
}
onMounted(refresh);
const metrics = [
  ["文档总数", Document, "#376dff", (d: API["Summary"]) => 1],
  ["原文页数", Reading, "#1cbcbc", (d: API["Summary"]) => d.pages],
  ["质检问题", Warning, "#fa9839", (d: API["Summary"]) => d.issue_count],
  [
    "待审核",
    Clock,
    "#7966e9",
    (d: API["Summary"]) => Number(d.review === "pending"),
  ],
] as const;
const purposes = { terms: "术语", rag: "RAG", cq: "CQ" };
</script>
<template>
  <div class="metrics">
    <section v-for="[title, icon, color, sum] in metrics" :key="title">
      <el-icon :style="{ background: color }"><component :is="icon" /></el-icon
      >{{ title }}<b>{{ docs.reduce((n, d) => n + sum(d), 0) }}</b>
    </section>
  </div>
  <section v-loading="busy">
    <h3>文档队列</h3>
    <div class="bar">
      <el-input
        style="width: 300px"
        v-model="store.q"
        placeholder="搜索 PDF 文件名"
        clearable
        @keyup.enter="refresh"
        @clear="refresh"
      /><el-select
        style="width: 150px"
        v-model="store.review"
        clearable
        placeholder="人工审核状态"
        @change="refresh"
        ><el-option
          v-for="(v, k) in reviews"
          :key="k"
          :value="k"
          :label="v" /></el-select
      ><el-button type="primary" @click="refresh">查询</el-button>
    </div>
    <el-alert
      v-if="error"
      title="队列加载失败，请检查本地 API 后重试"
      type="error"
    />
    <el-table :data="docs" empty-text="暂无匹配文档" stripe>
      <el-table-column prop="name" label="文档名称" min-width="250" />
      <el-table-column prop="pages" label="页数" width="60" />
      <el-table-column label="质检问题" width="105"
        ><template #default="{ row }"
          ><el-tag
            :type="
              row.quality === 'FAILED'
                ? 'danger'
                : row.quality === 'PASS'
                  ? 'success'
                  : 'warning'
            "
            >{{
              row.quality === "FAILED"
                ? "失败"
                : row.quality === "PASS"
                  ? "通过"
                  : "警告"
            }}
            · {{ row.issue_count }}</el-tag
          ></template
        ></el-table-column
      >
      <el-table-column label="人工审核" width="95"
        ><template #default="{ row }">{{
          reviews[row.review as API["Summary"]["review"]]
        }}</template></el-table-column
      >
      <el-table-column
        v-for="(name, k) in purposes"
        :key="k"
        :label="'M7 ' + name"
        width="85"
        ><template #default="{ row }"
          ><span :class="row.gate[k].decision">{{
            gates[(row as API["Summary"]).gate[k].decision]
          }}</span></template
        ></el-table-column
      >
      <el-table-column label="操作" width="75" fixed="right"
        ><template #default="{ row }"
          ><router-link :to="'/review/' + row.id">查看</router-link></template
        ></el-table-column
      >
    </el-table>
  </section>
</template>
