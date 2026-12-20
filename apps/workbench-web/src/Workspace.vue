<script setup lang="ts">
import { ref, watch } from "vue";
import { useRoute } from "vue-router";
import { read, type API, type Focus } from "./contract";
import Viewer from "./Viewer.vue";
import Editor from "./Editor.vue";
const path = "/" + useRoute().params.id;
const doc = ref<API["Summary"]>(),
  page = ref<API["Page"]>(),
  issues = ref<API["Issue"][]>([]);
const focus = ref<Focus>({ page: 1, blockId: null });
const error = ref(false);
function select(f: Focus) {
  focus.value = f;
}
watch(
  () => focus.value.page,
  async (n, _, cleanup) => {
    let active = true;
    cleanup(() => (active = false));
    error.value = false;
    page.value = undefined;
    try {
      const [d, p, i] = await Promise.all([
        doc.value ?? read<API["Summary"]>(path),
        read<API["Page"]>(path + "/pages/" + n),
        doc.value ? issues.value : read<API["Issue"][]>(path + "/issues"),
      ]);
      if (active) {
        doc.value = d;
        page.value = p;
        issues.value = i;
      }
    } catch {
      if (active) error.value = true;
    }
  },
  { immediate: true },
);
</script>
<template>
  <el-alert v-if="error" type="error" title="文档加载失败，请返回队列重试" />
  <template v-if="doc"
    ><section class="bar">
      <router-link to="/review">‹ 返回队列</router-link
      ><strong>{{ doc.name }}</strong>
      <el-pagination
        layout="prev, pager, next"
        :page-size="1"
        :total="doc.pages"
        :current-page="focus.page"
        @current-change="select({ page: $event, blockId: null })"
      />
    </section>
    <div class="split" v-if="page">
      <Viewer
        :doc="doc"
        :page="page"
        :selected="focus.blockId"
        @select="select"
      /><Editor
        :doc="doc"
        :page="page"
        :issues="issues"
        :selected="focus.blockId"
        readonly
        @select="select"
      />
    </div>
  </template>
</template>
