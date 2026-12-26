<script setup lang="ts">
import {
  Files,
  FolderOpened,
  List,
  Collection,
  Share,
  Grid,
  Fold,
  Expand,
  Connection,
  DocumentChecked,
} from "@element-plus/icons-vue";
import { computed, ref, watchEffect } from "vue";
import { useRoute } from "vue-router";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import { writable } from "./workbench";
const route = useRoute();
const links = [
  ["/library", "文档库", "文档库", FolderOpened],
  ["/tasks", "解析任务", "解析任务", List],
  ["/review", "解析审核", "质检总览", Files],
  ["/rag", "RAG 检索", "检索管理", Collection],
  ["/ontology", "本体构建", "本体管理", Share],
] as const;
const active = computed(
  () => links.find((l) => route.path.startsWith(l[0])) ?? links[0],
);
const title = computed(() =>
  route.name === "versions"
    ? "结果版本"
    : route.params.id
      ? "原文对照"
      : active.value[2],
);
const folded = ref(false);
watchEffect(() => (document.title = title.value + " · 知识工程"));
</script>
<template>
  <el-config-provider :locale="zhCn">
    <div class="shell" :class="{ folded }">
      <aside class="rail">
        <strong
          ><el-icon><Connection /></el-icon>知识工程</strong
        >
        <router-link
          class="side"
          :class="{ current: !route.params.id }"
          :to="active[0]"
          ><el-icon><Grid /></el-icon>{{ active[2] }}</router-link
        >
        <div v-if="route.params.id" class="side current">
          <el-icon><DocumentChecked /></el-icon>原文对照
        </div>
      </aside>
      <main class="desk">
        <header class="modules">
          <button
            :aria-label="folded ? '展开菜单' : '收起菜单'"
            @click="folded = !folded"
          >
            <el-icon><component :is="folded ? Expand : Fold" /></el-icon>
          </button>
          <router-link
            v-for="l in links"
            :key="l[0]"
            :to="l[0]"
            :class="{ on: l === active }"
            ><el-icon><component :is="l[3]" /></el-icon>{{ l[1] }}</router-link
          >
          <small>{{ writable ? "本地审核" : "本地只读" }}</small>
        </header>
        <nav class="tabs">
          <router-link :to="active[0]">首页</router-link
          ><span>●　{{ title }}</span>
        </nav>
        <article><router-view :key="route.path" /></article>
      </main>
    </div>
  </el-config-provider>
</template>
