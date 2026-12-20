<script setup lang="ts">
import { watch, ref } from "vue";
import { type EditorProps, type EditorEvents } from "./contract";
const props = defineProps<EditorProps>();
const emit = defineEmits<EditorEvents>();
const list = ref<HTMLElement>();
watch(
  () => props.selected,
  () =>
    list.value?.querySelector(".chosen")?.scrollIntoView({ block: "nearest" }),
  { flush: "post" },
);
</script>
<template>
  <section ref="list">
    <h3>质检问题 · {{ issues.length }}</h3>
    <el-collapse
      ><el-collapse-item title="查看全篇问题与证据"
        ><div v-for="i in issues" :key="i.id">
          {{ i.message }}
          <template v-for="(l, k) in i.locations" :key="k"
            ><el-button
              v-if="l.page_idx != null"
              link
              type="primary"
              @click="
                emit('select', { page: l.page_idx + 1, blockId: l.block_id })
              "
              >第 {{ l.page_idx + 1 }} 页</el-button
            ></template
          >
        </div></el-collapse-item
      ></el-collapse
    >
    <h3>解析块 · {{ page.blocks.length }}</h3>
    <button
      v-for="b in page.blocks"
      :key="b.id"
      class="entry"
      :class="{ chosen: b.id === selected }"
      @click="emit('select', { page: page.physical_page, blockId: b.id })"
    >
      <small
        >{{ b.source === "mineru" ? "MinerU" : "Docling" }}　{{ b.type }}</small
      >{{ b.content || "（无文本）" }}
    </button>
  </section>
</template>
