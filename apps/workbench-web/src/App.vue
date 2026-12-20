<script setup lang="ts">
import { Files, Collection, Share, Grid } from "@element-plus/icons-vue";
import { computed } from "vue";
import { useRoute } from "vue-router";
const route = useRoute();
const links = [
  ["/review", "解析审核", "文档队列"],
  ["/rag", "RAG 检索", "检索管理"],
  ["/ontology", "本体构建", "本体管理"],
];
const active = computed(
  () => links.find((l) => route.path.startsWith(l[0])) ?? links[0],
);
</script>
<template>
  <aside>
    <strong><span>◈</span> 知识工程</strong><small>工作台</small
    ><router-link class="side" :to="active[0]"
      ><el-icon><Grid /></el-icon>{{ active[2] }}</router-link
    >
  </aside>
  <main>
    <header>
      <router-link
        v-for="(l, i) in links"
        :key="i"
        :to="l[0]"
        :class="{ on: l === active }"
        ><el-icon><component :is="[Files, Collection, Share][i]" /></el-icon
        >{{ l[1] }}</router-link
      ><small>本地只读　/　W0</small>
    </header>
    <nav>
      <router-link :to="active[0]">{{ active[2] }}</router-link
      ><span v-if="route.params.id">　/　原文对照</span>
    </nav>
    <article><router-view :key="route.path" /></article>
  </main>
</template>
